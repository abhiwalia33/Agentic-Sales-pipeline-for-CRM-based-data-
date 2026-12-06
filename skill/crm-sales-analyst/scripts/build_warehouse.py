#!/usr/bin/env python3
"""build_warehouse.py - load a CRM export into a local SQLite warehouse,
using a mapping the user has CONFIRMED.

It refuses to run (exit 2, reason on stderr, nothing written) when:
  - mapping.json does not have "confirmed": true
  - a mapped date column has no explicit format list, or a list mixes a
    day-first and a month-first format
  - a date column is ambiguous in the data and the mapping has no
    resolved_ambiguities entry for it
  - the chosen format contradicts the data (e.g. %d/%m/%Y while some
    values are only valid as month-first)
  - any stage value is unmapped (they are listed; never defaulted)
  - amounts lack a determinable currency and no default_currency is set
  - --impute is requested on multi-currency data, or fx rates are incomplete

Row accounting: rows_in = rows_loaded + rows_rejected, always. Each rejected
row is written to rejected_rows.csv with its reason(s). PII and notes
columns are withheld in that file.

Duplicates are flagged (is_duplicate_candidate = 1) by default and removed
only with --dedupe; removed rows count as rejected ('duplicate_removed').
Imputation is OFF by default. --impute fills missing amounts with the median
amount of the same source (falling back to the overall median), sets
amount_imputed = 1 on those rows, and lists the count in the report.

Outputs in --out (default ./.crm_skill): warehouse.db, quality_report.json,
rejected_rows.csv. The quality report is also printed on stdout.

Usage:
  python build_warehouse.py --input export.csv --mapping .crm_skill/mapping.json
                            [--out .crm_skill] [--dedupe] [--impute] [--as-of YYYY-MM-DD]
"""

# Adapted from src/clean_data.py: the overall ETL shape (parse dates, map
# stages, impute by per-source median, dedupe, load to SQLite). Its silent
# behaviours were removed on purpose: no fuzzy dateutil fallback, no
# substring stage guessing, no imputation or dedupe unless asked.

import argparse
import csv
import hashlib
import json
import os
import sqlite3
import statistics
import sys
from collections import Counter, defaultdict
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common as C  # noqa: E402

SCRIPT = "build_warehouse.py"

SCHEMA = """
CREATE TABLE deals (
    row_num INTEGER PRIMARY KEY,      -- 1-based data record index in the source CSV
    source_line INTEGER,              -- physical line where the record starts
    deal_id TEXT, deal_name TEXT, company TEXT, owner TEXT,
    stage TEXT,                       -- mapped stage label (mapping key)
    stage_raw TEXT,                   -- trimmed source value
    status TEXT CHECK (status IN ('open','won','lost')),
    stage_order INTEGER,
    amount REAL, currency TEXT, amount_base REAL,
    amount_imputed INTEGER NOT NULL DEFAULT 0,
    created_date TEXT, close_date TEXT, last_activity_date TEXT,   -- ISO YYYY-MM-DD
    source TEXT,
    is_duplicate_candidate INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
"""


def load_mapping(path):
    try:
        with open(path, encoding="utf-8") as f:
            m = json.load(f)
    except OSError as e:
        raise C.UserError(f"cannot read mapping {path}: {e.strerror}")
    except json.JSONDecodeError as e:
        raise C.UserError(f"mapping {path} is not valid JSON: {e}")
    if m.get("confirmed") is not True:
        raise C.UserError(
            "REFUSED: mapping.json is not confirmed (\"confirmed\" must be true). Show the user the "
            "mapping and every open question from profile_csv.py, record their answers, then set it.")
    return m


def preflight(m, header, cols, args):
    """All refusal checks. Returns derived settings. Raises UserError on refusal."""
    problems = []
    columns = {r: c for r, c in (m.get("columns") or {}).items() if c}
    unknown_roles = set(columns) - set(C.ROLES)
    if unknown_roles:
        problems.append(f"unknown role(s) in columns: {sorted(unknown_roles)}")
    missing = [c for c in columns.values() if c not in header]
    if missing:
        problems.append(f"mapped column(s) not found in the CSV header: {missing}")
    if "stage" not in columns:
        problems.append("no column is mapped to 'stage' (required)")
    if problems:
        raise C.UserError("REFUSED: " + "; ".join(problems))

    # --- dates ---
    fmts = m.get("date_formats") or {}
    resolved = m.get("resolved_ambiguities") or {}
    for role in C.DATE_ROLES:
        if role not in columns:
            continue
        f = fmts.get(role)
        if isinstance(f, str):
            f = [f]
        if not f:
            problems.append(f"date column '{columns[role]}' ({role}) has no explicit format in date_formats; "
                            "ask the user which format it uses")
            continue
        orders = {C.format_order(x) for x in f} - {None}
        if len(orders) > 1:
            problems.append(f"date_formats for {role} mixes day-first and month-first formats {f}")
            continue
        a = C.analyze_dates(cols[columns[role]])
        if a["ambiguous"] and role not in resolved:
            problems.append(f"date column '{columns[role]}' ({role}) is ambiguous in the data "
                            f"({a['ambiguity_reason']}); record the user's answer in "
                            f"resolved_ambiguities.{role}")
            continue
        order = orders.pop() if orders else None
        if order == "DM" and a["only_mm_dd"]:
            problems.append(f"date_formats for {role} is day-first, but {a['only_mm_dd']} value(s) in "
                            f"'{columns[role]}' are only valid as month-first")
        if order == "MD" and a["only_dd_mm"]:
            problems.append(f"date_formats for {role} is month-first, but {a['only_dd_mm']} value(s) in "
                            f"'{columns[role]}' are only valid as day-first")
        fmts[role] = f

    # --- stages ---
    stages = m.get("stages") or {}
    stage_lookup, bad_status = {}, []
    for label, spec in stages.items():
        status = (spec or {}).get("status")
        if status not in C.STATUSES:
            bad_status.append(label)
            continue
        order = (spec or {}).get("order")
        if order is not None and not isinstance(order, int):
            problems.append(f"stage '{label}': order must be an integer or null")
        stage_lookup[label.strip().casefold()] = (label, status, order)
    seen = Counter(v.strip() for v in cols[columns["stage"]] if v.strip())
    unmapped = sorted({v for v in seen if v.casefold() not in stage_lookup})
    if unmapped:
        problems.append(f"unmapped stage value(s) - ask the user whether each is open, won or lost: {unmapped}")
    if bad_status:
        problems.append(f"stage(s) with missing/invalid status (must be open|won|lost): {sorted(bad_status)}")

    # --- currency / amounts ---
    style = m.get("amount_style") or {}
    base = m.get("base_currency")
    rates = m.get("fx_rates") or {}
    default_cur = m.get("default_currency")
    currencies = Counter()
    if "amount" in columns:
        if style.get("decimal") not in (".", ","):
            problems.append("amount_style.decimal must be '.' or ','")
        elif style.get("thousands") not in (",", ".", " ", "", "'"):
            problems.append("amount_style.thousands must be one of ',', '.', ' ', \"'\", ''")
        elif style.get("thousands") == style.get("decimal"):
            problems.append("amount_style.thousands and decimal must differ")
        else:
            syms = style.get("currency_symbols") or {}
            no_cur = 0
            cur_col = columns.get("currency")
            for i, raw in enumerate(cols[columns["amount"]]):
                try:
                    val, cur = C.parse_amount(raw, style["decimal"], style["thousands"], syms)
                except ValueError:
                    continue  # becomes a rejected row, counted later
                if val is None:
                    continue
                if cur_col and cols[cur_col][i].strip():
                    cur = cols[cur_col][i].strip().upper()
                cur = cur or default_cur
                if not cur:
                    no_cur += 1
                else:
                    currencies[cur] += 1
            if no_cur:
                problems.append(f"{no_cur} amount(s) have no currency symbol/code and no default_currency is "
                                "set; ask the user which currency they are in")
    if base:
        missing_rates = sorted(c for c in currencies if c != base and not rates.get(c))
        if missing_rates:
            problems.append(f"base_currency {base} set but fx_rates missing for {missing_rates}")
    if args.impute and len(currencies) > 1:
        problems.append("--impute refused: more than one currency present, a median across currencies "
                        "is meaningless")

    if problems:
        raise C.UserError("REFUSED:\n  - " + "\n  - ".join(problems))

    as_of = args.as_of or m.get("as_of_date") or date.today().isoformat()
    try:
        date.fromisoformat(as_of)
    except ValueError:
        raise C.UserError(f"as_of_date must be YYYY-MM-DD, got {as_of!r}")
    return {"columns": columns, "fmts": fmts, "stage_lookup": stage_lookup, "style": style,
            "currencies": currencies, "base": base, "rates": rates, "default_cur": default_cur,
            "as_of": as_of}


def build(args):
    m = load_mapping(args.mapping)
    if not os.path.isfile(args.input):
        raise C.UserError(f"input file not found: {args.input}")
    enc = m.get("encoding") or C.detect_encoding(args.input)
    delim = m.get("delimiter") or C.detect_delimiter(args.input, enc)[0]
    header, records = C.read_rows(args.input, enc, delim)
    cols = {h: [] for h in header}
    for _, _, cells in records:
        for i, h in enumerate(header):
            cols[h].append(cells[i] if i < len(cells) else "")
    s = preflight(m, header, cols, args)
    columns, idx = s["columns"], {h: i for i, h in enumerate(header)}

    loaded, rejected = [], []
    null_counts, parse_failures = Counter(), Counter()
    syms = (s["style"] or {}).get("currency_symbols") or {}
    for row_num, line, cells in records:
        if len(cells) != len(header):
            rejected.append((row_num, line, cells, [f"field_count_mismatch (expected {len(header)}, got {len(cells)})"]))
            continue
        get = lambda role: cells[idx[columns[role]]].strip() if role in columns else ""  # noqa: E731
        reasons, rec = [], {"row_num": row_num, "source_line": line}
        for role in ("deal_id", "deal_name", "company", "owner", "source"):
            v = get(role)
            rec[role] = v or None
            if role in columns and not v:
                null_counts[role] += 1
        st = get("stage")
        if not st:
            reasons.append("missing_stage")
        else:
            label, status, order = s["stage_lookup"][st.casefold()]
            rec.update(stage=label, stage_raw=st, status=status, stage_order=order)
        for role in C.DATE_ROLES:
            rec[role] = None
            if role not in columns:
                continue
            v = get(role)
            if not v:
                null_counts[role] += 1
                continue
            try:
                rec[role] = C.parse_date(v, s["fmts"][role])
            except ValueError:
                parse_failures[role] += 1
                reasons.append(f"unparseable_{role}")
        rec.update(amount=None, currency=None, amount_base=None, amount_imputed=0)
        if "amount" in columns:
            raw = get("amount")
            try:
                val, cur = C.parse_amount(raw, s["style"]["decimal"], s["style"]["thousands"], syms)
                if val is None:
                    null_counts["amount"] += 1
                else:
                    if "currency" in columns and get("currency"):
                        cur = get("currency").upper()
                    cur = cur or s["default_cur"]
                    rec.update(amount=val, currency=cur)
                    if s["base"]:
                        rec["amount_base"] = val if cur == s["base"] else val * float(s["rates"][cur])
            except ValueError as e:
                parse_failures["amount"] += 1
                reasons.append(f"unparseable_amount ({e})")
        if reasons:
            rejected.append((row_num, line, cells, reasons))
        else:
            loaded.append(rec)

    # --- duplicates (flag by default, remove only with --dedupe) ---
    dup_roles = [r for r in (m.get("duplicate_key") or []) if r in columns] or \
        (["deal_id"] if "deal_id" in columns else [r for r in columns if r != "notes"])
    seen_keys, dup_count, kept = set(), 0, []
    for rec in loaded:
        key = tuple((cols[columns[r]][rec["row_num"] - 1].strip().casefold()) for r in dup_roles)
        rec["is_duplicate_candidate"] = int(key in seen_keys)
        seen_keys.add(key)
        if rec["is_duplicate_candidate"]:
            dup_count += 1
            if args.dedupe:
                cells = records[rec["row_num"] - 1][2]
                rejected.append((rec["row_num"], rec["source_line"], cells, ["duplicate_removed"]))
                continue
        kept.append(rec)
    loaded = kept

    # --- imputation (opt-in only) ---
    imputed = 0
    if args.impute and "amount" in columns:
        by_src = defaultdict(list)
        for r in loaded:
            if r["amount"] is not None:
                by_src[r["source"]].append(r["amount"])
        all_vals = [v for vs in by_src.values() for v in vs]
        only_cur = next(iter(s["currencies"]), None) if s["currencies"] else s["default_cur"]
        if all_vals:
            overall = statistics.median(all_vals)
            for r in loaded:
                if r["amount"] is None:
                    vals = by_src.get(r["source"])
                    r["amount"] = round(statistics.median(vals) if vals else overall, 2)
                    r["currency"] = only_cur
                    r["amount_imputed"] = 1
                    if s["base"]:
                        r["amount_base"] = r["amount"] if only_cur == s["base"] else \
                            r["amount"] * float(s["rates"][only_cur])
                    imputed += 1

    rejected.sort(key=lambda x: x[0])
    rows_in = len(records)
    assert rows_in == len(loaded) + len(rejected), "row conservation violated"

    # --- write outputs (to temp names first, then replace) ---
    os.makedirs(args.out, exist_ok=True)
    gi = C.ensure_gitignore(args.out) if not args.no_gitignore else {"skipped": True}
    db_path = os.path.join(args.out, "warehouse.db")
    tmp_db = db_path + ".tmp"
    if os.path.exists(tmp_db):
        os.remove(tmp_db)
    con = sqlite3.connect(tmp_db)
    try:
        con.executescript(SCHEMA)
        fields = ["row_num", "source_line", "deal_id", "deal_name", "company", "owner", "stage",
                  "stage_raw", "status", "stage_order", "amount", "currency", "amount_base",
                  "amount_imputed", "created_date", "close_date", "last_activity_date", "source",
                  "is_duplicate_candidate"]
        con.executemany(f"INSERT INTO deals ({','.join(fields)}) VALUES ({','.join('?' * len(fields))})",
                        [tuple(r.get(f) for f in fields) for r in loaded])
        with open(args.input, "rb") as f:
            sha = hashlib.sha256(f.read()).hexdigest()
        currencies_loaded = Counter(r["currency"] for r in loaded if r["currency"])
        meta = {
            "as_of_date": s["as_of"],
            "stalled_days": str(int(m.get("stalled_days") or 30)),
            "stalled_age_days": str(int(m.get("stalled_age_days") or 90)),
            "stalled_signal": "last_activity" if "last_activity_date" in columns else "deal_age",
            "dedupe": str(bool(args.dedupe)).lower(),
            "impute": str(bool(args.impute)).lower(),
            "base_currency": s["base"] or "",
            "currencies": json.dumps(sorted(currencies_loaded)),
            "synthetic": str(bool(m.get("synthetic"))).lower(),
            "source_file": os.path.basename(args.input),
            "source_sha256": sha,
            "rows_in": str(rows_in), "rows_loaded": str(len(loaded)), "rows_rejected": str(len(rejected)),
            "duplicate_candidates": str(dup_count),
        }
        con.executemany("INSERT INTO meta VALUES (?, ?)", sorted(meta.items()))
        con.commit()
    finally:
        con.close()
    os.replace(tmp_db, db_path)

    withheld = set(m.get("pii_columns") or [])
    if columns.get("notes"):
        withheld.add(columns["notes"])
    rej_path = os.path.join(args.out, "rejected_rows.csv")
    with open(rej_path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["row_num", "source_line", "reasons"] + header)
        for row_num, line, cells, reasons in rejected:
            out = [("[withheld]" if (i < len(header) and header[i] in withheld and c.strip()) else c)
                   for i, c in enumerate(cells)]
            w.writerow([row_num, line, "; ".join(reasons)] + out)

    reasons_count = Counter()
    for *_, reasons in rejected:
        for r in reasons:
            reasons_count[r.split(" (")[0]] += 1
    warnings = []
    if dup_count and not args.dedupe:
        warnings.append(f"{dup_count} duplicate candidate(s) are INCLUDED in all KPIs (flagged, not removed). "
                        "Re-run with --dedupe to exclude them.")
    if len(currencies_loaded) > 1 and not s["base"]:
        warnings.append(f"multiple currencies {sorted(currencies_loaded)}: value KPIs are per currency, never summed")
    if null_counts.get("amount") and not args.impute:
        warnings.append(f"{null_counts['amount']} deal(s) have no amount; they are excluded from value sums "
                        "(imputation is off)")
    report = {
        "rows_in": rows_in,
        "rows_loaded": len(loaded),
        "rows_rejected": len(rejected),
        "conservation_ok": rows_in == len(loaded) + len(rejected),
        "rejected_by_reason": dict(reasons_count),
        "null_counts": dict(null_counts),
        "parse_failures": dict(parse_failures),
        "duplicate_candidates": dup_count,
        "duplicate_key": dup_roles,
        "duplicates_removed": dup_count if args.dedupe else 0,
        "dedupe": bool(args.dedupe),
        "impute": bool(args.impute),
        "imputed": {"amount": imputed},
        "unmapped_values": {},
        "currencies": dict(currencies_loaded),
        "base_currency": s["base"],
        "as_of_date": s["as_of"],
        "stalled_signal": meta["stalled_signal"],
        "synthetic": bool(m.get("synthetic")),
        "warnings": warnings,
        "outputs": {"warehouse": os.path.abspath(db_path), "rejected_rows": os.path.abspath(rej_path),
                    "quality_report": os.path.abspath(os.path.join(args.out, "quality_report.json"))},
        "gitignore": gi,
    }
    with open(os.path.join(args.out, "quality_report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)
    return report


def main(argv=None):
    C.setup_stdio()
    p = argparse.ArgumentParser(description="Build a local SQLite warehouse from a CRM export and a CONFIRMED mapping.")
    p.add_argument("--input", required=True, help="path to the CSV export")
    p.add_argument("--mapping", required=True, help="path to the confirmed mapping.json")
    p.add_argument("--out", default=".crm_skill", help="output directory (default ./.crm_skill)")
    p.add_argument("--dedupe", action="store_true", help="remove duplicate candidates (default: flag only)")
    p.add_argument("--impute", action="store_true", help="impute missing amounts (default: off)")
    p.add_argument("--as-of", help="override as_of_date (YYYY-MM-DD) for stalled-deal rules")
    p.add_argument("--no-gitignore", action="store_true", help="do not add the output dir to .gitignore")
    a = p.parse_args(argv)
    try:
        C.emit(build(a))
    except C.UserError as e:
        C.fail(SCRIPT, str(e))
    return 0


if __name__ == "__main__":
    sys.exit(main())
