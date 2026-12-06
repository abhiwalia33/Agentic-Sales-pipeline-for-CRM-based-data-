#!/usr/bin/env python3
"""verify.py - recompute figures from the RAW CSV with pandas and compare.

Two independent paths reach the same numbers:
  SQL path:    _common.py parsing -> build_warehouse.py -> SQLite -> kpis.py
  pandas path: this file. It reads the CSV with pandas, parses dates with
               pd.to_datetime and amounts with its own vectorised string
               rules, applies the stage mapping, duplicate and imputation
               settings, and computes every metric with pandas group-bys.
               It imports nothing from _common.py or build_warehouse.py.
               The only inputs it shares with the SQL path are the
               confirmed mapping (the user's answers) and the build
               settings stored in the warehouse meta table (as-of date,
               dedupe, impute, stalled thresholds).

Each figure gets one of:
  VERIFIED    both paths agree (within tolerance)
  MISMATCH    they disagree; both values are shown
  UNVERIFIED  the verifier could not compute it (unknown metric, missing
              currency, verifier error). UNVERIFIED IS NOT A PASS.

Comparisons use the unrounded `raw` values (tolerance 1e-6 absolute).
A --claim compares a reported number against the pandas figure, with a
tolerance of half a unit of the claim's last decimal place (57.1 -> ±0.05)
unless the claim gives "tolerance". Breakdown tables are also compared as
whole tables by value: order-insensitive, column-name-insensitive, numbers
rounded to 6 places.

What this catches: bugs in SQL, loading, parsing and aggregation.
What it CANNOT catch: a wrong mapping. Both paths read the same confirmed
mapping, so if "Closed lost" was mapped to won, both agree on the wrong
answer. The mapping confirmation step and --spot-check (raw cells next to
parsed values, so a human can eyeball the parsing) cover that.

Modes:
  --kpi all                 compare every KPI from kpis.py (needs --db)
  --kpis-json FILE          compare a saved kpis.py output (e.g. what was reported)
  --claim '{"metric": "win_rate_pct", "value": 57.1}'  (also a JSON list;
        optional "currency", "group" for by_owner/by_source/by_month/stage_counts
        metrics such as "by_owner.win_rate_pct", and "tolerance")
  --spot-check N            N raw rows next to their parsed values (needs --db);
                            PII and notes columns masked

Exit codes: 0 all VERIFIED; 1 any MISMATCH; 3 some UNVERIFIED (no
mismatch); 2 usage or input error.

Usage:
  python verify.py --input export.csv --mapping .crm_skill/mapping.json --db .crm_skill/warehouse.db --kpi all
"""

# Adapted from src/verification_agent.py: _row_value_tuples() / compare_results()
# (compare results by VALUE, order- and column-name-insensitive; an error on
# either side is never a pass). Added: numeric rounding before comparison,
# per-figure statuses, and an independent pandas recomputation instead of a
# second LLM-written query.

import argparse
import json
import math
import os
import re
import sqlite3
import sys

import pandas as pd

SCRIPT = "verify.py"
TOL = 1e-6
HEADLINE = {"deals_total", "deals_open", "deals_won", "deals_lost", "deals_missing_amount",
            "win_rate_pct", "avg_sales_cycle_days", "stalled_deals", "rows_loaded"}
CURRENCY_METRICS = {"open_pipeline_value", "won_value", "open_pipeline_value_base", "won_value_base"}
BREAKDOWN_FIELDS = {"by_owner": {"deals", "won", "lost", "win_rate_pct", "won_value"},
                    "by_source": {"deals", "won", "lost", "conversion_pct", "win_rate_pct"},
                    "by_month": {"deals_created", "won"},
                    "stage_counts": {"deals"},
                    "stage_conversion": {"stage_conversion_pct"}}


class VerifyError(Exception):
    pass


def _err(msg):
    print(f"{SCRIPT}: error: {msg}", file=sys.stderr)
    sys.exit(2)


# ---------------------------------------------------------------- settings

def read_settings(db_path, mapping, args):
    s = {"as_of_date": mapping.get("as_of_date"), "dedupe": bool(args.dedupe),
         "impute": bool(args.impute), "stalled_days": int(mapping.get("stalled_days") or 30),
         "stalled_age_days": int(mapping.get("stalled_age_days") or 90),
         "base_currency": mapping.get("base_currency") or None}
    if db_path:
        if not os.path.isfile(db_path):
            raise VerifyError(f"database not found: {db_path}")
        p = os.path.abspath(db_path).replace("\\", "/").replace("%", "%25").replace(" ", "%20")
        p = p.replace("?", "%3f").replace("#", "%23")
        con = sqlite3.connect(f"file://{'' if p.startswith('/') else '/'}{p}?mode=ro", uri=True)
        try:
            meta = dict(con.execute("SELECT key, value FROM meta").fetchall())
        finally:
            con.close()
        s.update(as_of_date=meta["as_of_date"], dedupe=meta["dedupe"] == "true",
                 impute=meta["impute"] == "true", stalled_days=int(meta["stalled_days"]),
                 stalled_age_days=int(meta["stalled_age_days"]),
                 base_currency=meta.get("base_currency") or None)
    if not s["as_of_date"]:
        raise VerifyError("no as_of_date: pass --db (uses the build's as-of date) or set it in the mapping")
    return s


# ------------------------------------------------------------ pandas path

def load_frame(csv_path, mapping):
    """Read the CSV with pandas, no shared code with the SQL path."""
    enc = mapping.get("encoding") or "utf-8"
    sep = mapping.get("delimiter") or ","
    head = pd.read_csv(csv_path, sep=sep, encoding=enc, nrows=0, engine="python")
    header = [str(h).strip() for h in head.columns]
    width = len(header)
    body = pd.read_csv(csv_path, sep=sep, encoding=enc, header=None, skiprows=1, dtype=str,
                       names=list(range(width + 256)), keep_default_na=False, na_values=[],
                       engine="python", on_bad_lines="skip", skip_blank_lines=True)
    # pandas reports a fully blank line as a row of '' + NaN; drop those like the CSV module does
    nfields = body.notna().sum(axis=1)
    blank_line = (nfields == 1) & (body[0].fillna("").str.strip() == "") & (width > 1)
    body = body[~blank_line].reset_index(drop=True)
    nfields = nfields[~blank_line].reset_index(drop=True)
    df = body.iloc[:, :width].copy()
    df.columns = header
    df = df.fillna("")
    df["_width_ok"] = (nfields == width).values
    df["_row_num"] = range(1, len(df) + 1)
    return df, header


def _amounts(series, style, symbols, default_cur, cur_series):
    s = series.fillna("").str.strip()
    blank = s.eq("")
    neg = s.str.match(r"^\(.*\)$")
    s = s.str.replace(r"^\((.*)\)$", r"\1", regex=True)
    code = s.str.extract(r"(?<![A-Za-z])([A-Z]{3})(?![A-Za-z])", expand=False)
    s = s.str.replace(r"(?<![A-Za-z])[A-Z]{3}(?![A-Za-z])", "", regex=True)
    cur = code.copy()
    for sym, iso in sorted(symbols.items(), key=lambda kv: -len(kv[0])):
        has = s.str.contains(sym, regex=False)
        cur = cur.where(~(has & cur.isna()), iso)
        s = s.str.replace(sym, "", regex=False)
    spaces = "[    ]"
    s = s.str.replace(f"^{spaces}+|{spaces}+$", "", regex=True)
    minus = s.str.startswith("-") | s.str.endswith("-")
    s = s.str.strip("-").str.replace(f"^{spaces}+|{spaces}+$", "", regex=True)
    dec, th = style["decimal"], style["thousands"]
    if th == " ":
        s = s.str.replace(spaces, " ", regex=True)
    ok = s.str.fullmatch(
        (r"(?:\d{1,3}(?:" + re.escape(th) + r"\d{3})+|\d+)" if th else r"\d+") + r"(?:" + re.escape(dec) + r"\d+)?")
    num = s.str.replace(th, "", regex=False) if th else s
    num = pd.to_numeric(num.str.replace(dec, ".", regex=False), errors="coerce")
    num = num.where(~(neg ^ minus), -num)
    bad = ~blank & (~ok.fillna(False) | num.isna() | (neg & minus))
    if cur_series is not None:
        cs = cur_series.fillna("").str.strip().str.upper()
        cur = cs.where(cs.ne(""), cur)
    cur = cur.fillna(default_cur) if default_cur else cur
    num = num.where(~blank & ~bad)
    return num, cur.where(num.notna()), bad


def recompute(csv_path, mapping, settings):
    """Every metric, recomputed with pandas. Returns (flat dict key->raw, info)."""
    df, header = load_frame(csv_path, mapping)
    cols = {r: c for r, c in (mapping.get("columns") or {}).items() if c}
    missing = [c for c in cols.values() if c not in header]
    if missing:
        raise VerifyError(f"mapped column(s) not in CSV: {missing}")
    rows_in = len(df)
    reject = ~df["_width_ok"]

    stages = {str(k).strip().casefold(): (k, v.get("status"), v.get("order"))
              for k, v in (mapping.get("stages") or {}).items()}
    st_raw = df[cols["stage"]].str.strip()
    reject |= st_raw.eq("")
    key = st_raw.str.casefold()
    df["status"] = key.map(lambda x: stages.get(x, (None, None, None))[1])
    df["stage_label"] = key.map(lambda x: stages.get(x, (None, None, None))[0])
    df["stage_order"] = key.map(lambda x: stages.get(x, (None, None, None))[2])
    unmapped = ~st_raw.eq("") & df["status"].isna()
    if unmapped.any():
        raise VerifyError(f"{int(unmapped.sum())} row(s) have stage values missing from the mapping")

    for role in ("created_date", "close_date", "last_activity_date"):
        if role not in cols:
            df[role] = pd.NaT
            continue
        raw = df[cols[role]].str.strip()
        fmts = (mapping.get("date_formats") or {}).get(role) or []
        fmts = [fmts] if isinstance(fmts, str) else fmts
        parsed = pd.Series(pd.NaT, index=df.index, dtype="datetime64[ns]")
        for f in fmts:
            parsed = parsed.fillna(pd.to_datetime(raw, format=f, errors="coerce"))
        reject |= raw.ne("") & parsed.isna()
        df[role] = parsed.dt.normalize()

    df["amount"], df["currency"] = float("nan"), None
    if "amount" in cols:
        style = mapping.get("amount_style") or {}
        amt, cur, bad = _amounts(df[cols["amount"]], style, style.get("currency_symbols") or {},
                                 mapping.get("default_currency"),
                                 df[cols["currency"]] if "currency" in cols else None)
        df["amount"], df["currency"] = amt, cur
        reject |= bad

    for role in ("owner", "source", "deal_id"):
        df[role] = df[cols[role]].str.strip() if role in cols else ""

    loaded = df[~reject].copy()
    dup_roles = [r for r in (mapping.get("duplicate_key") or []) if r in cols] or \
        (["deal_id"] if "deal_id" in cols else [r for r in cols if r != "notes"])
    dkey = loaded[[cols[r] for r in dup_roles]].apply(lambda c: c.str.strip().str.casefold())
    loaded["dup"] = dkey.duplicated(keep="first").values
    if settings["dedupe"]:
        loaded = loaded[~loaded["dup"]].copy()

    if settings["impute"] and "amount" in cols:
        miss = loaded["amount"].isna()
        if miss.any() and loaded["amount"].notna().any():
            grp = loaded["source"].replace("", "\x00")
            med = loaded.groupby(grp)["amount"].transform("median")
            fill = med.fillna(loaded["amount"].median()).round(2)
            only_cur = loaded["currency"].dropna().unique()
            loaded.loc[miss, "amount"] = fill[miss]
            loaded.loc[miss, "currency"] = only_cur[0] if len(only_cur) else mapping.get("default_currency")

    base = settings["base_currency"]
    if base:
        rates = {k: float(v) for k, v in (mapping.get("fx_rates") or {}).items()}
        rates[base] = 1.0
        loaded["amount_base"] = loaded["amount"] * loaded["currency"].map(rates)

    flat = {}
    n = len(loaded)
    status = loaded["status"]
    won, lost, opn = int((status == "won").sum()), int((status == "lost").sum()), int((status == "open").sum())
    flat.update(rows_loaded=n, deals_total=n, deals_open=opn, deals_won=won, deals_lost=lost,
                deals_missing_amount=int(loaded["amount"].isna().sum()))
    flat["win_rate_pct"] = 100.0 * won / (won + lost) if (won + lost) else None
    for name, st in (("open_pipeline_value", "open"), ("won_value", "won")):
        sub = loaded[(status == st) & loaded["amount"].notna()]
        for cur, total in sub.groupby("currency")["amount"].sum().items():
            flat[f"{name}[{cur}]"] = float(total)
        if base:
            flat[f"{name}_base[{base}]"] = float(sub["amount_base"].sum())
    w = loaded[(status == "won") & loaded["created_date"].notna() & loaded["close_date"].notna()]
    flat["avg_sales_cycle_days"] = float((w["close_date"] - w["created_date"]).dt.days.mean()) if len(w) else None
    as_of = pd.Timestamp(settings["as_of_date"])
    op = loaded[status == "open"]
    if "last_activity_date" in cols:
        stalled = op["last_activity_date"].isna() | ((as_of - op["last_activity_date"]).dt.days >= settings["stalled_days"])
    else:
        stalled = op["created_date"].notna() & ((as_of - op["created_date"]).dt.days >= settings["stalled_age_days"])
    flat["stalled_deals"] = int(stalled.sum())

    def g(series, blank):
        return series.replace("", blank)

    owner = g(loaded["owner"], "(blank)") if "owner" in cols else pd.Series("(blank)", index=loaded.index)
    source = g(loaded["source"], "(blank)") if "source" in cols else pd.Series("(blank)", index=loaded.index)
    for prefix, grp in (("by_owner", owner), ("by_source", source)):
        for name, sub in loaded.groupby(grp):
            ww, ll, nn = int((sub["status"] == "won").sum()), int((sub["status"] == "lost").sum()), len(sub)
            flat[f"{prefix}[{name}].deals"] = nn
            flat[f"{prefix}[{name}].won"] = ww
            flat[f"{prefix}[{name}].lost"] = ll
            flat[f"{prefix}[{name}].win_rate_pct"] = 100.0 * ww / (ww + ll) if (ww + ll) else None
            if prefix == "by_owner":
                wv = sub[(sub["status"] == "won") & sub["amount"].notna()]
                for cur, total in wv.groupby("currency")["amount"].sum().items():
                    flat[f"by_owner[{name}].won_value[{cur}]"] = float(total)
            else:
                flat[f"by_source[{name}].conversion_pct"] = 100.0 * ww / nn
    month = loaded["created_date"].dt.strftime("%Y-%m").fillna("(no date)")
    for name, sub in loaded.groupby(month):
        flat[f"by_month[{name}].deals_created"] = len(sub)
        flat[f"by_month[{name}].won"] = int((sub["status"] == "won").sum())
    for name, cnt in loaded.groupby("stage_label").size().items():
        flat[f"stage_counts[{name}].deals"] = int(cnt)
    ordered = loaded[(status == "open") & loaded["stage_order"].notna()]
    base_n = len(ordered) + won
    for k in sorted(ordered["stage_order"].astype(int).unique()):
        reached = int((ordered["stage_order"].astype(int) >= k).sum()) + won
        flat[f"stage_conversion[{k}].stage_conversion_pct"] = 100.0 * reached / base_n
    info = {"rows_in": rows_in, "rows_loaded": n, "rows_rejected": rows_in - n, "settings": settings}
    return flat, info, df


# --------------------------------------------------------------- SQL side

def flatten_kpis(k):
    """Turn kpis.py output into the same flat keys (raw values preferred)."""
    flat = {}
    for key, kp in (k.get("kpis") or {}).items():
        flat[key] = kp.get("raw", kp.get("value"))
    b = k.get("breakdowns") or {}
    for r in (b.get("by_owner") or {}).get("rows", []):
        p = f"by_owner[{r['group']}]"
        flat[f"{p}.deals"], flat[f"{p}.won"], flat[f"{p}.lost"] = r["deals"], r["won"], r["lost"]
        flat[f"{p}.win_rate_pct"] = r.get("win_rate_raw", r.get("win_rate_pct"))
        for cur, v in (r.get("won_value_raw") or r.get("won_value") or {}).items():
            flat[f"{p}.won_value[{cur}]"] = v
    for r in (b.get("by_source") or {}).get("rows", []):
        p = f"by_source[{r['group']}]"
        flat[f"{p}.deals"], flat[f"{p}.won"], flat[f"{p}.lost"] = r["deals"], r["won"], r["lost"]
        flat[f"{p}.conversion_pct"] = r.get("conversion_raw", r.get("conversion_pct"))
        flat[f"{p}.win_rate_pct"] = r.get("win_rate_raw", r.get("win_rate_pct"))
    for r in (b.get("by_month") or {}).get("rows", []):
        flat[f"by_month[{r['group']}].deals_created"] = r["deals_created"]
        flat[f"by_month[{r['group']}].won"] = r["won"]
    for r in (b.get("stage_counts") or {}).get("rows", []):
        flat[f"stage_counts[{r['group']}].deals"] = r["deals"]
    for r in (b.get("stage_conversion") or {}).get("rows", []):
        flat[f"stage_conversion[{r['group']}].stage_conversion_pct"] = \
            r.get("stage_conversion_raw", r.get("stage_conversion_pct"))
    return flat


def _known(key):
    base = key.split("[")[0]
    if base in HEADLINE or base in CURRENCY_METRICS:
        return True
    m = re.match(r"^(by_\w+|stage_counts|stage_conversion)\[.*\]\.(\w+)", key)
    return bool(m and m.group(2) in BREAKDOWN_FIELDS.get(m.group(1), set()))


def _num_equal(a, b, tol):
    if a is None or b is None or (isinstance(a, float) and math.isnan(a)) or (isinstance(b, float) and math.isnan(b)):
        return (a is None or (isinstance(a, float) and math.isnan(a))) and \
               (b is None or (isinstance(b, float) and math.isnan(b)))
    return abs(float(a) - float(b)) <= tol + 1e-9 * max(abs(float(a)), abs(float(b)))


# Adapted from src/verification_agent.py: _row_value_tuples(), now with rounding.
def _row_value_tuples(rows, ndigits=6):
    def norm(v):
        if isinstance(v, bool) or v is None:
            return str(v)
        if isinstance(v, (int, float)):
            return f"{round(float(v), ndigits):.{ndigits}f}"
        return str(v)
    return sorted(tuple(sorted(norm(v) for v in row)) for row in rows)


def compare_flat(sql_flat, pd_flat):
    results = []
    for key in sorted(set(sql_flat) | set(pd_flat)):
        sv, pv = sql_flat.get(key, "<absent>"), pd_flat.get(key, "<absent>")
        if not _known(key):
            results.append({"key": key, "status": "UNVERIFIED", "reported": sv,
                            "reason": "verifier does not know this metric"})
        elif sv == "<absent>" or pv == "<absent>":
            results.append({"key": key, "status": "MISMATCH", "sql": None if sv == "<absent>" else sv,
                            "pandas": None if pv == "<absent>" else pv,
                            "reason": "present in only one path"})
        elif _num_equal(sv, pv, TOL):
            results.append({"key": key, "status": "VERIFIED", "value": sv})
        else:
            results.append({"key": key, "status": "MISMATCH", "sql": sv, "pandas": pv})
    return results


def compare_tables(sql_flat, pd_flat):
    out = {}
    for prefix in BREAKDOWN_FIELDS:
        def rows(flat):
            grouped = {}
            for k, v in flat.items():
                m = re.match(rf"^{prefix}\[(.*)\]\.(.+)$", k)
                if m:
                    grouped.setdefault(m.group(1), []).append(v)
            return [[g, *vals] for g, vals in grouped.items()]
        a, b = _row_value_tuples(rows(sql_flat)), _row_value_tuples(rows(pd_flat))
        if a or b:
            out[prefix] = "VERIFIED" if a == b else "MISMATCH"
    return out


def summarize(results):
    counts = {s: sum(r["status"] == s for r in results) for s in ("VERIFIED", "MISMATCH", "UNVERIFIED")}
    overall = "MISMATCH" if counts["MISMATCH"] else "UNVERIFIED" if counts["UNVERIFIED"] else "VERIFIED"
    return counts, overall


# ------------------------------------------------------------------ claims

def _claim_key(c, pd_flat):
    metric = c.get("metric")
    if not metric:
        raise VerifyError("claim needs a 'metric'")
    if "[" in metric:
        return metric, None
    if metric.startswith(("by_", "stage_counts", "stage_conversion")) and "." in metric:
        prefix, field = metric.split(".", 1)
        if "group" not in c:
            return None, f"claim for {metric} needs a 'group'"
        key = f"{prefix}[{c['group']}].{field}"
        if field == "won_value":
            cur = c.get("currency") or _single_currency(pd_flat, f"{prefix}[{c['group']}].won_value[")
            if not cur:
                return None, "specify 'currency' (several currencies present)"
            key += f"[{cur}]"
        return key, None
    if metric in CURRENCY_METRICS:
        cur = c.get("currency") or _single_currency(pd_flat, metric + "[")
        if not cur:
            return None, "specify 'currency' (several or no currencies present)"
        return f"{metric}[{cur}]", None
    return metric, None


def _single_currency(flat, prefix):
    curs = {k[len(prefix):].rstrip("]") for k in flat if k.startswith(prefix)}
    return curs.pop() if len(curs) == 1 else None


def _claim_tol(c):
    if "tolerance" in c:
        return float(c["tolerance"])
    v = c.get("value")
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return 0.0
    text = repr(v)
    decimals = len(text.split(".")[1]) if "." in text and "e" not in text else 0
    return 0.5 * 10 ** (-decimals)


def check_claims(claims, pd_flat):
    results = []
    for c in claims:
        key, problem = _claim_key(c, pd_flat)
        if problem:
            results.append({"claim": c, "status": "UNVERIFIED", "reason": problem})
            continue
        if not _known(key):
            results.append({"claim": c, "key": key, "status": "UNVERIFIED",
                            "reason": "not a metric the verifier can recompute (ad-hoc numbers stay UNVERIFIED)"})
            continue
        if key not in pd_flat:
            results.append({"claim": c, "key": key, "status": "UNVERIFIED",
                            "reason": "the pandas path produced no value for this key (unknown group/currency?)"})
            continue
        tol = _claim_tol(c)
        pv = pd_flat[key]
        ok = _num_equal(c.get("value"), pv, tol)
        results.append({"claim": c, "key": key, "status": "VERIFIED" if ok else "MISMATCH",
                        "claimed": c.get("value"), "recomputed": pv, "tolerance": tol})
    return results


# --------------------------------------------------------------- spot check

def spot_check(df, mapping, db_path, n):
    cols = {r: c for r, c in (mapping.get("columns") or {}).items() if c}
    masked = set(mapping.get("pii_columns") or [])
    if cols.get("notes"):
        masked.add(cols["notes"])
    p = os.path.abspath(db_path).replace("\\", "/").replace("%", "%25").replace(" ", "%20")
    p = p.replace("?", "%3f").replace("#", "%23")
    con = sqlite3.connect(f"file://{'' if p.startswith('/') else '/'}{p}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        rows = [dict(r) for r in con.execute(
            "SELECT row_num, stage, status, stage_order, amount, currency, amount_imputed, created_date, "
            "close_date, last_activity_date, is_duplicate_candidate FROM deals ORDER BY row_num")]
    finally:
        con.close()
    if not rows:
        return []
    step = max(1, len(rows) // n)
    picks = rows[::step][:n]
    out = []
    by_num = df.set_index("_row_num")
    for r in picks:
        raw = by_num.loc[r["row_num"]]
        out.append({
            "row_num": r["row_num"],
            "raw": {role: ("[masked]" if col in masked else str(raw[col])[:60])
                    for role, col in cols.items() if role != "notes"},
            "parsed": {k: v for k, v in r.items() if k != "row_num"},
        })
    return out


# --------------------------------------------------------------------- main

def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    p = argparse.ArgumentParser(description="Independently recompute figures from the raw CSV (pandas) and compare.")
    p.add_argument("--input", required=True, help="raw CSV export")
    p.add_argument("--mapping", required=True, help="the confirmed mapping.json")
    p.add_argument("--db", help="warehouse.db (build settings and the SQL side)")
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--kpi", choices=["all"], help="verify every KPI kpis.py produces (needs --db)")
    mode.add_argument("--kpis-json", help="verify a saved kpis.py JSON output")
    mode.add_argument("--claim", help="JSON object or list of claims")
    mode.add_argument("--spot-check", type=int, metavar="N", help="show N raw rows next to parsed values (needs --db)")
    p.add_argument("--dedupe", action="store_true", help="without --db: assume the build used --dedupe")
    p.add_argument("--impute", action="store_true", help="without --db: assume the build used --impute")
    a = p.parse_args(argv)

    try:
        with open(a.mapping, encoding="utf-8") as f:
            mapping = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        _err(f"cannot read mapping: {e}")
    if mapping.get("confirmed") is not True:
        _err("mapping is not confirmed; nothing to verify against")
    if not os.path.isfile(a.input):
        _err(f"input file not found: {a.input}")
    if (a.kpi or a.spot_check) and not a.db:
        _err("--kpi all and --spot-check need --db")

    try:
        settings = read_settings(a.db, mapping, a)
    except (VerifyError, KeyError, sqlite3.DatabaseError) as e:
        _err(str(e))

    try:
        pd_flat, info, df = recompute(a.input, mapping, settings)
        verifier_error = None
    except Exception as e:  # any verifier failure => UNVERIFIED, never a pass
        pd_flat, info, df, verifier_error = {}, {}, None, f"{type(e).__name__}: {e}"

    out = {"verifier": "pandas recomputation from the raw CSV (independent of the SQL path)",
           "limitation": "Cannot detect a wrong mapping: both paths use the same confirmed mapping.",
           "settings": settings, "pandas_rows": info}

    if a.spot_check:
        if verifier_error:
            _err(f"cannot read the CSV for a spot check: {verifier_error}")
        out["spot_check"] = spot_check(df, mapping, a.db, a.spot_check)
        out["note"] = "Compare each raw cell with its parsed value. PII and notes are masked."
        print(json.dumps(out, indent=2, ensure_ascii=False, default=str))
        return 0

    if a.claim:
        try:
            claims = json.loads(a.claim)
        except json.JSONDecodeError as e:
            _err(f"--claim is not valid JSON: {e}")
        claims = claims if isinstance(claims, list) else [claims]
        if verifier_error:
            results = [{"claim": c, "status": "UNVERIFIED", "reason": verifier_error} for c in claims]
        else:
            try:
                results = check_claims(claims, pd_flat)
            except VerifyError as e:
                _err(str(e))
    else:
        if a.kpi:
            sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
            from kpis import compute  # the SQL path under test
            sql_out = compute(a.db)
        else:
            try:
                with open(a.kpis_json, encoding="utf-8") as f:
                    sql_out = json.load(f)
            except (OSError, json.JSONDecodeError) as e:
                _err(f"cannot read --kpis-json: {e}")
        sql_flat = flatten_kpis(sql_out)
        sql_flat["rows_loaded"] = sql_flat.get("deals_total")
        if verifier_error:
            results = [{"key": k, "status": "UNVERIFIED", "reason": verifier_error} for k in sorted(sql_flat)]
        else:
            results = compare_flat(sql_flat, pd_flat)
            out["tables_by_value"] = compare_tables(sql_flat, pd_flat)
        if sql_out.get("synthetic"):
            out["label"] = "SYNTHETIC DEMO DATA"

    counts, overall = summarize(results)
    out.update(overall=overall, counts=counts, results=results)
    if verifier_error:
        out["verifier_error"] = verifier_error
    print(json.dumps(out, indent=2, ensure_ascii=False, default=str))
    return {"VERIFIED": 0, "MISMATCH": 1, "UNVERIFIED": 3}[overall]


if __name__ == "__main__":
    sys.exit(main())
