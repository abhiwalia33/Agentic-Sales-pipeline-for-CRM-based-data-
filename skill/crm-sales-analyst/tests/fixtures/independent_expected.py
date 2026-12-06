"""Independent arithmetic cross-check for the hand-built fixtures.

The rows below were transcribed BY HAND from the fixture CSVs into already-
parsed Python values (status from the stage meaning, amounts as numbers,
dates as ISO). This file does no CSV parsing and imports nothing from the
skill. It exists only to double-check the hand-computed expected figures in
README.md and tests/golden.py. Standard library only.

Run:  python independent_expected.py
"""

import json
from collections import defaultdict
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

D = date.fromisoformat

# (id, status, stage, order, amount, currency, created, closed, owner, source, last_activity)
HUBSPOT = [
    ("1001", "won",  "Closed won", None, 12000.00, "USD", "2026-01-05", "2026-02-20", "Alice Martin", "Organic Search", "2026-02-20"),
    ("1002", "won",  "Closed won", None, 8500.50,  "USD", "2026-01-14", "2026-03-03", "Ben Okafor",   "Referrals",      "2026-03-02"),
    ("1003", "lost", "Closed lost", None, 4000.00, "USD", "2026-02-02", "2026-03-15", "Alice Martin", "Paid Search",    "2026-03-10"),
    ("1004", "won",  "Closed won", None, 22000.00, "USD", "2026-02-10", "2026-04-28", "Chloe Dubois", "Paid Search",    "2026-04-27"),
    ("1005", "open", "Qualified to buy", 2, 15250.00, "USD", "2026-09-03", None, "Ben Okafor", "Direct Traffic", "2026-09-10"),
    ("1006", "lost", "Closed lost", None, 11000.00, "USD", "2026-02-24", "2026-04-10", "Ben Okafor", "Direct Traffic", "2026-04-09"),
    ("1007", "won",  "Closed won", None, 5400.00,  "USD", "2026-03-03", "2026-03-31", "Alice Martin", "Referrals",      "2026-03-30"),
    ("1008", "open", "Appointment scheduled", 1, 3000.00, "USD", "2026-10-20", None, "Chloe Dubois", "Organic Search", "2026-11-25"),
    ("1009", "won",  "Closed won", None, 9999.99,  "USD", "2026-03-18", "2026-05-06", "Ben Okafor",   "Organic Search", "2026-05-05"),
    ("1010", "lost", "Closed lost", None, 2500.00, "USD", "2026-03-20", "2026-04-02", "Chloe Dubois", "Organic Search", "2026-04-01"),
    ("1011", "open", "Presentation scheduled", 3, 27500.00, "USD", "2026-08-04", None, "Alice Martin", "Referrals", "2026-11-02"),
    ("1012", "won",  "Closed won", None, 31000.00, "USD", "2026-04-01", "2026-06-15", "Chloe Dubois", "Direct Traffic", "2026-06-14"),
    ("1013", "lost", "Closed lost", None, 45000.00, "USD", "2026-04-08", "2026-07-01", "Alice Martin", "Referrals",     "2026-06-30"),
    ("1014", "won",  "Closed won", None, 7250.25,  "USD", "2026-04-22", "2026-05-30", "Alice Martin", "Organic Search", "2026-05-29"),
    ("1015", "open", "Decision maker bought-in", 4, 19000.00, "USD", "2026-09-15", None, "Chloe Dubois", "Organic Search", "2026-10-31"),
    ("1016", "open", "Contract sent", 5, 42000.00, "USD", "2026-07-13", None, "Ben Okafor", "Paid Search", "2026-11-20"),
    ("1017", "won",  "Closed won", None, 18000.00, "USD", "2026-05-09", "2026-07-21", "Ben Okafor",   "Paid Search",    "2026-07-20"),
    ("1018", "lost", "Closed lost", None, None,    None,  "2026-05-12", "2026-06-11", "Ben Okafor",   "Paid Search",    "2026-06-10"),
    ("1019", "open", "Appointment scheduled", 1, None, None, "2026-11-02", None, "Alice Martin", "Organic Search", None),
    ("1020", "won",  "Closed won", None, None,     None,  "2026-06-02", "2026-07-02", "Chloe Dubois", "Referrals",      "2026-07-01"),
    ("1021", "lost", "Closed lost", None, 8800.00, "USD", "2026-06-09", "2026-08-20", "Chloe Dubois", "Organic Search", "2026-08-19"),
    ("1022", "open", "Qualified to buy", 2, 6600.00, "USD", "2026-10-01", None, "Chloe Dubois", "Referrals", "2026-11-29"),
    ("1023", "won",  "Closed won", None, 4100.00,  "USD", "2026-06-25", "2026-08-12", "Alice Martin", None,             "2026-08-11"),
    ("1024", "open", "Presentation scheduled", 3, 12750.00, "USD", "2026-06-16", None, "Ben Okafor", "Organic Search", "2026-08-01"),
    ("1025", "lost", "Closed lost", None, 3300.00, "USD", "2026-07-01", "2026-07-28", "Alice Martin", "Direct Traffic", "2026-07-27"),
    ("1026", "won",  "Closed won", None, 13500.00, "USD", "2026-07-07", "2026-09-30", "Ben Okafor",   "Organic Search", "2026-09-29"),
    ("1027", "open", "Contract sent", 5, 55000.00, "USD", "2026-05-26", None, "Alice Martin", "Direct Traffic", "2026-11-12"),
    ("1028", "open", "Appointment scheduled", 1, 2200.00, "USD", "2026-11-10", None, "Chloe Dubois", None, "2026-11-10"),
    ("1029", "won",  "Closed won", None, 6000.00,  "USD", "2026-08-11", "2026-10-05", "Alice Martin", "Paid Search",    "2026-10-04"),
    ("1030", "lost", "Closed lost", None, 16000.00, "USD", "2026-08-19", "2026-10-14", "Ben Okafor",  "Referrals",      "2026-10-13"),
    ("1031", "open", "Qualified to buy", 2, 9100.00, "USD", "2026-10-13", None, "Ben Okafor", "Paid Search", "2026-10-13"),
    ("1032", "open", "Decision maker bought-in", 4, 14400.00, "USD", "2026-08-27", None, "Alice Martin", "Referrals", "2026-11-16"),
    ("1033", "open", "Appointment scheduled", 1, 1800.00, "USD", "2026-11-18", None, "Ben Okafor", "Organic Search", "2026-11-19"),
    ("1034", "open", "Presentation scheduled", 3, 23000.00, "USD", "2026-09-09", None, "Chloe Dubois", "Paid Search", "2026-09-30"),
    ("1035", "open", "Qualified to buy", 2, 7700.00, "USD", "2026-10-26", None, "Alice Martin", "Direct Traffic", "2026-11-24"),
    ("1036", "open", "Contract sent", 5, 38000.00, "USD", "2026-07-30", None, "Chloe Dubois", "Referrals", "2026-10-01"),
    ("1037", "open", "Appointment scheduled", 1, 4500.00, "USD", "2026-11-03", None, "Ben Okafor", "Organic Search", None),
    ("1038", "open", "Decision maker bought-in", 4, 21000.00, "USD", "2026-08-06", None, "Alice Martin", "Organic Search", "2026-11-27"),
]
# The two exact duplicate rows at the end of the CSV (copies of 1010 and 1033).
HUBSPOT_DUPES = [r for r in HUBSPOT if r[0] in ("1010", "1033")]

EU = [
    ("E01", "won",  "Gagné", None, 1234.56, "EUR", "2026-01-15", "2026-02-20", "Léa Martin",   "Salon",      None),
    ("E02", "won",  "Gagné", None, 12500.00, "EUR", "2026-02-03", "2026-03-30", "Hugo Bernard", "Partenaire", None),
    ("E03", "lost", "Perdu", None, 8000.00, "EUR", "2026-02-10", "2026-04-15", "Léa Martin",   "Web",        None),
    ("E04", "won",  "Gagné", None, 2500.00, "CHF", "2026-03-05", "2026-04-25", "Hugo Bernard", "Partenaire", None),
    ("E05", "open", "Proposition", 2, 15750.50, "EUR", "2026-09-01", None, "Léa Martin", "Web", None),
    ("E06", "open", "Négociation", 3, 40000.00, "EUR", "2026-10-20", None, "Hugo Bernard", "Salon", None),
    ("E07", "open", "Qualification", 1, 3300.00, "EUR", "2026-11-12", None, "Léa Martin", "Web", None),
    ("E08", "lost", "Perdu", None, 6200.00, "EUR", "2026-04-07", "2026-05-19", "Hugo Bernard", "Web",        None),
    ("E09", "open", "Proposition", 2, 9999.99, "EUR", "2026-06-22", None, "Léa Martin", "Partenaire", None),
    ("E10", "open", "Qualification", 1, None, None, "2026-10-28", None, "Hugo Bernard", "Salon", None),
    ("E11", "open", "Négociation", 3, 7000.00, "CHF", "2026-07-14", None, "Léa Martin", "Partenaire", None),
    ("E12", "won",  "Gagné", None, 980.00, "EUR", "2026-08-18", "2026-09-30", "Hugo Bernard", "Web",        None),
]

AS_OF = D("2026-11-30")


def r(x, nd):
    return None if x is None else float(Decimal(repr(x)).quantize(Decimal(1).scaleb(-nd), ROUND_HALF_UP))


def figures(rows, signal, stalled_days=30, stalled_age_days=90):
    out = {}
    st = defaultdict(int)
    for row in rows:
        st[row[1]] += 1
    won, lost, opn = st["won"], st["lost"], st["open"]
    out["deals_total"] = len(rows)
    out["deals_open"], out["deals_won"], out["deals_lost"] = opn, won, lost
    out["win_rate_pct"] = r(100 * won / (won + lost), 2)
    out["deals_missing_amount"] = sum(1 for x in rows if x[4] is None)

    def by_cur(status):
        acc = defaultdict(float)
        for x in rows:
            if x[1] == status and x[4] is not None:
                acc[x[5]] += x[4]
        return {k: r(v, 2) for k, v in sorted(acc.items())}

    out["open_pipeline_value"] = by_cur("open")
    out["won_value"] = by_cur("won")
    cycles = [(D(x[7]) - D(x[6])).days for x in rows if x[1] == "won" and x[6] and x[7]]
    out["avg_sales_cycle_days_raw"] = sum(cycles) / len(cycles)
    out["avg_sales_cycle_days"] = r(sum(cycles) / len(cycles), 1)
    out["cycle_days_per_won_deal"] = cycles

    stalled = []
    for x in rows:
        if x[1] != "open":
            continue
        if signal == "last_activity":
            if x[10] is None or (AS_OF - D(x[10])).days >= stalled_days:
                stalled.append(x[0])
        else:
            if (AS_OF - D(x[6])).days >= stalled_age_days:
                stalled.append(x[0])
    out["stalled_deals"] = len(stalled)
    out["stalled_ids"] = stalled

    def group(idx, blank="(blank)"):
        g = defaultdict(list)
        for x in rows:
            g[x[idx] if x[idx] else blank].append(x)
        res = {}
        for k, xs in sorted(g.items()):
            w = sum(1 for x in xs if x[1] == "won")
            l = sum(1 for x in xs if x[1] == "lost")
            wv = defaultdict(float)
            for x in xs:
                if x[1] == "won" and x[4] is not None:
                    wv[x[5]] += x[4]
            res[k] = {"deals": len(xs), "won": w, "lost": l,
                      "win_rate_pct": r(100 * w / (w + l), 2) if (w + l) else None,
                      "conversion_pct": r(100 * w / len(xs), 2),
                      "won_value": {c: r(v, 2) for c, v in sorted(wv.items())}}
        return res

    out["by_owner"] = group(8)
    out["by_source"] = group(9)
    months = defaultdict(lambda: [0, 0])
    for x in rows:
        m = x[6][:7]
        months[m][0] += 1
        months[m][1] += x[1] == "won"
    out["by_month"] = {m: {"deals_created": v[0], "won": v[1]} for m, v in sorted(months.items())}
    stages = defaultdict(int)
    for x in rows:
        stages[x[2]] += 1
    out["stage_counts"] = dict(sorted(stages.items()))

    ordered = [x for x in rows if x[1] == "open" and x[3] is not None]
    base = len(ordered) + won
    out["stage_conversion_pct"] = {
        k: r(100 * (sum(1 for x in ordered if x[3] >= k) + won) / base, 2)
        for k in sorted({x[3] for x in ordered})
    }
    return out


def main():
    result = {
        "hubspot_default_with_duplicates": figures(HUBSPOT + HUBSPOT_DUPES, "last_activity"),
        "hubspot_deduped": figures(HUBSPOT, "last_activity"),
        "eu": figures(EU, "deal_age"),
    }
    print(json.dumps(result, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
