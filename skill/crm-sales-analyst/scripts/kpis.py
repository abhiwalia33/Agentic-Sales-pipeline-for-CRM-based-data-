#!/usr/bin/env python3
"""kpis.py - standard sales-pipeline KPIs from the warehouse, in SQL.

Every KPI carries the SQL that produced it, its numerator, denominator and
N, the rounded `value` and the unrounded `raw`. Definitions live once in
references/metrics.md. Value KPIs are per currency (keys like
`open_pipeline_value[USD]`) and are summed across currencies only as
`*_base`, when the user supplied a base currency and rates.

All queries run on the read-only connection from query.py.

Usage:
  python kpis.py --db .crm_skill/warehouse.db
"""

# Adapted from src/analysis_queries.sql (pipeline value, win rate =
# won/closed, conversion by source = won/all from that source, average
# sales cycle on won deals, stalled deals, rep performance) and from
# src/pipeline_agent.py get_summary_stats() (open pipeline value, win
# rate, deals won, stalled count). Changes: per-currency sums, a
# configurable as-of date instead of 'now', a deal-age fallback when there
# is no activity data, and numerator/denominator/N on every figure.

import argparse
import json
import os
import sys
from decimal import ROUND_HALF_UP, Decimal

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common as C  # noqa: E402
from query import connect_readonly  # noqa: E402

SCRIPT = "kpis.py"
DEF = "references/metrics.md"


def rnd(x, nd):
    if x is None:
        return None
    return float(Decimal(repr(float(x))).quantize(Decimal(1).scaleb(-nd), ROUND_HALF_UP))


def pct(num, den):
    return None if not den else 100.0 * num / den


class K:
    def __init__(self, con):
        self.con = con
        self.kpis = {}

    def q(self, sql):
        return self.con.execute(sql).fetchall()

    def add(self, key, raw, nd, sql, numerator=None, denominator=None, n=None, unit=None, **extra):
        self.kpis[key] = {"value": rnd(raw, nd), "raw": raw, "numerator": numerator,
                          "denominator": denominator, "n": n, "unit": unit, "sql": " ".join(sql.split()),
                          "definition": f"{DEF}#{key.split('[')[0]}", **extra}


def compute(db_path):
    con = connect_readonly(db_path)
    try:
        meta = dict(con.execute("SELECT key, value FROM meta").fetchall())
        k = K(con)
        as_of = meta["as_of_date"]
        base = meta.get("base_currency") or None

        sql = ("SELECT COUNT(*), SUM(status='open'), SUM(status='won'), SUM(status='lost'), "
               "SUM(amount IS NULL) FROM deals")
        total, opn, won, lost, missing = (x or 0 for x in k.q(sql)[0])
        k.add("deals_total", total, 0, "SELECT COUNT(*) FROM deals", n=total, unit="deals")
        for key, v, st in (("deals_open", opn, "open"), ("deals_won", won, "won"), ("deals_lost", lost, "lost")):
            k.add(key, v, 0, f"SELECT COUNT(*) FROM deals WHERE status='{st}'", numerator=v,
                  denominator=total, n=total, unit="deals")
        k.add("deals_missing_amount", missing, 0, "SELECT COUNT(*) FROM deals WHERE amount IS NULL",
              numerator=missing, denominator=total, n=total, unit="deals")

        sql = ("SELECT SUM(status='won') AS won, SUM(status IN ('won','lost')) AS closed FROM deals")
        w, closed = (x or 0 for x in k.q(sql)[0])
        k.add("win_rate_pct", pct(w, closed), 2, sql, numerator=w, denominator=closed, n=closed, unit="%",
              denominator_label="closed deals (won + lost)")

        for key, st in (("open_pipeline_value", "open"), ("won_value", "won")):
            sql = (f"SELECT currency, SUM(amount), COUNT(*) FROM deals WHERE status='{st}' "
                   f"AND amount IS NOT NULL GROUP BY currency ORDER BY currency")
            n_status = k.q(f"SELECT COUNT(*) FROM deals WHERE status='{st}'")[0][0]
            for cur, s, n in k.q(sql):
                k.add(f"{key}[{cur}]", s, 2, sql, numerator=s, n=n, unit=cur, currency=cur,
                      deals_in_status=n_status)
            if base:
                bsql = (f"SELECT SUM(amount_base), COUNT(*) FROM deals WHERE status='{st}' "
                        f"AND amount_base IS NOT NULL")
                s, n = k.q(bsql)[0]
                k.add(f"{key}_base[{base}]", s, 2, bsql, numerator=s, n=n, unit=base, currency=base,
                      note="converted with user-supplied fx_rates")

        sql = ("SELECT SUM(julianday(close_date) - julianday(created_date)), COUNT(*) FROM deals "
               "WHERE status='won' AND close_date IS NOT NULL AND created_date IS NOT NULL")
        s, n = k.q(sql)[0]
        k.add("avg_sales_cycle_days", (s / n) if n else None, 1, sql, numerator=s, denominator=n, n=n,
              unit="days", denominator_label="won deals with both dates")

        signal = meta["stalled_signal"]
        if signal == "last_activity":
            days = int(meta["stalled_days"])
            cond = (f"status='open' AND (last_activity_date IS NULL OR "
                    f"julianday('{as_of}') - julianday(last_activity_date) >= {days})")
            rule = f"open and no last activity, or last activity >= {days} days before {as_of}"
            unknown = 0
        else:
            days = int(meta["stalled_age_days"])
            cond = (f"status='open' AND created_date IS NOT NULL AND "
                    f"julianday('{as_of}') - julianday(created_date) >= {days}")
            rule = f"open and created >= {days} days before {as_of} (no activity data: deal-age signal)"
            unknown = k.q("SELECT COUNT(*) FROM deals WHERE status='open' AND created_date IS NULL")[0][0]
        sql = f"SELECT COUNT(*) FROM deals WHERE {cond}"
        n_st = k.q(sql)[0][0]
        ids = [r[0] for r in k.q(f"SELECT COALESCE(deal_id, 'row ' || row_num) FROM deals WHERE {cond} "
                                 f"ORDER BY row_num LIMIT 100")]
        k.add("stalled_deals", n_st, 0, sql, numerator=n_st, denominator=opn, n=opn, unit="deals",
              signal=signal, rule=rule, stalled_unknown=unknown, stalled_deal_ids=ids)

        breakdowns = {}
        sql = ("SELECT COALESCE(owner,'(blank)') AS grp, COUNT(*), SUM(status='won'), SUM(status='lost') "
               "FROM deals GROUP BY grp ORDER BY grp")
        vsql = ("SELECT COALESCE(owner,'(blank)') AS grp, currency, SUM(amount) FROM deals "
                "WHERE status='won' AND amount IS NOT NULL GROUP BY grp, currency")
        wv = {}
        for g, cur, s in k.q(vsql):
            wv.setdefault(g, {})[cur] = s
        breakdowns["by_owner"] = {"sql": [sql, vsql], "rows": [
            {"group": g, "deals": n, "won": w_, "lost": l_,
             "win_rate_pct": rnd(pct(w_, w_ + l_), 2), "win_rate_raw": pct(w_, w_ + l_),
             "win_rate_denominator": w_ + l_,
             "won_value": {c: rnd(v, 2) for c, v in sorted(wv.get(g, {}).items())},
             "won_value_raw": dict(sorted(wv.get(g, {}).items()))}
            for g, n, w_, l_ in k.q(sql)]}

        sql = ("SELECT COALESCE(source,'(blank)') AS grp, COUNT(*), SUM(status='won'), SUM(status='lost') "
               "FROM deals GROUP BY grp ORDER BY grp")
        breakdowns["by_source"] = {"sql": [sql], "rows": [
            {"group": g, "deals": n, "won": w_, "lost": l_,
             "conversion_pct": rnd(pct(w_, n), 2), "conversion_raw": pct(w_, n), "conversion_denominator": n,
             "win_rate_pct": rnd(pct(w_, w_ + l_), 2), "win_rate_raw": pct(w_, w_ + l_),
             "win_rate_denominator": w_ + l_}
            for g, n, w_, l_ in k.q(sql)]}

        sql = ("SELECT COALESCE(substr(created_date,1,7),'(no date)') AS grp, COUNT(*), SUM(status='won') "
               "FROM deals GROUP BY grp ORDER BY grp")
        breakdowns["by_month"] = {"sql": [sql], "rows": [
            {"group": g, "deals_created": n, "won": w_} for g, n, w_ in k.q(sql)]}

        sql = ("SELECT stage, status, stage_order, COUNT(*) FROM deals GROUP BY stage, status, stage_order "
               "ORDER BY status, stage_order, stage")
        breakdowns["stage_counts"] = {"sql": [sql], "rows": [
            {"group": s_, "status": st, "order": o, "deals": n} for s_, st, o, n in k.q(sql)]}

        sql = ("SELECT stage_order, COUNT(*) FROM deals WHERE status='open' AND stage_order IS NOT NULL "
               "GROUP BY stage_order ORDER BY stage_order")
        per_order = k.q(sql)
        base_n = sum(n for _, n in per_order) + w
        rows = []
        for order, _ in per_order:
            reached = sum(n for o, n in per_order if o >= order) + w
            rows.append({"group": order, "reached": reached, "base": base_n,
                         "stage_conversion_pct": rnd(pct(reached, base_n), 2),
                         "stage_conversion_raw": pct(reached, base_n)})
        breakdowns["stage_conversion"] = {
            "sql": [sql, "SELECT SUM(status='won') FROM deals"], "rows": rows,
            "caveat": "snapshot funnel: lost deals excluded (their last stage is unknown); see " + DEF}

        currencies = json.loads(meta.get("currencies") or "[]")
        dup = int(meta.get("duplicate_candidates", 0))
        synthetic = meta.get("synthetic") == "true"
        notes = []
        if dup and meta.get("dedupe") != "true":
            notes.append(f"Figures INCLUDE {dup} duplicate candidate(s); rebuild with --dedupe to exclude them.")
        if len(currencies) > 1 and not base:
            notes.append(f"Multiple currencies {currencies}: value KPIs are per currency and never summed.")
        if missing:
            notes.append(f"{missing} deal(s) have no amount; value sums exclude them.")
        out = {
            "synthetic": synthetic,
            **({"label": "SYNTHETIC DEMO DATA - not real results"} if synthetic else {}),
            "as_of_date": as_of,
            "source_file": meta.get("source_file"),
            "dedupe": meta.get("dedupe") == "true",
            "duplicate_candidates": dup,
            "includes_duplicate_candidates": bool(dup) and meta.get("dedupe") != "true",
            "impute": meta.get("impute") == "true",
            "currencies": currencies,
            "base_currency": base,
            "kpis": k.kpis,
            "breakdowns": breakdowns,
            "notes": notes,
            "verification": "Run verify.py --kpi all and label each figure VERIFIED / MISMATCH / UNVERIFIED.",
        }
        return out
    finally:
        con.close()


def main(argv=None):
    C.setup_stdio()
    p = argparse.ArgumentParser(description="Compute standard pipeline KPIs (with SQL, numerator, denominator, N).")
    p.add_argument("--db", default=".crm_skill/warehouse.db", help="path to warehouse.db")
    a = p.parse_args(argv)
    try:
        C.emit(compute(a.db))
    except C.UserError as e:
        C.fail(SCRIPT, str(e))
    except KeyError as e:
        C.fail(SCRIPT, f"warehouse is missing meta key {e}; rebuild it with build_warehouse.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
