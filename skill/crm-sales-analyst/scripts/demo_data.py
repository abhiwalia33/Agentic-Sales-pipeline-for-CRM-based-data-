#!/usr/bin/env python3
"""demo_data.py - write a seeded, SYNTHETIC "messy CRM export" CSV.

One row per deal, HubSpot-ish headers, deliberately messy:
  - mixed date formats in one column (ISO, DD/MM/YYYY, DD-MM-YYYY)
  - inconsistent stage labels ("won", "Closed Won", "CLOSED WON", ...)
  - ~5% blank amounts
  - ~3% re-entered duplicates (new Deal ID, re-spelled company name,
    same owner / amount / dates / stage)
  - a Last Activity Date that is recent for active open deals, 40-120
    days old for stalled ones, blank for ~8% of open deals

Every row carries `Data Origin = SYNTHETIC`, the default file name says
SYNTHETIC, and the JSON on stdout has "synthetic": true. Output is fully
determined by --seed and --as-of. Unlike src/generate_data.py, which uses
date.today(), this script never reads the clock.

Usage:
  python demo_data.py --out demo_crm_export_SYNTHETIC.csv [--seed 42]
                      [--as-of 2026-06-30] [--n 1000]
"""

# Adapted from src/generate_data.py (reference data, value distributions,
# stage/date messiness, duplicate and activity-recency logic). Changes:
# a single deals CSV instead of three tables, a local random.Random(seed)
# instead of the global seed, and a pinned --as-of date instead of today.

import argparse
import csv
import json
import os
import random
import sys
from datetime import date, timedelta

# --- Adapted from src/generate_data.py: reference data -----------------------
FIRST_NAMES = ["Alex", "Jordan", "Taylor", "Morgan", "Casey", "Riley", "Jamie",
               "Avery", "Priya", "Wei", "Sofia", "Liam", "Noah", "Emma", "Olivia",
               "Diego", "Fatima", "Hana", "Lucas", "Maya"]
LAST_NAMES = ["Smith", "Johnson", "Patel", "Kim", "Garcia", "Chen", "Müller",
              "Rossi", "Nguyen", "Silva", "Kowalski", "Okafor", "Andersson",
              "Ivanov", "Tanaka"]
COMPANY_WORDS = ["Acme", "Globex", "Initech", "Umbrella", "Stark", "Wayne", "Wonka",
                 "Hooli", "Soylent", "Massive Dynamic", "Cyberdyne", "Vandelay",
                 "Pied Piper", "Aperture", "Black Mesa", "Gringotts", "Oscorp",
                 "LexCorp", "Tyrell", "Weyland", "Northwind", "Contoso", "Fabrikam",
                 "Zenith", "Quantum", "Pinnacle", "Vertex", "Horizon", "Summit",
                 "Meridian", "Atlas", "Beacon", "Cascade", "Delta Point", "Ember",
                 "Frontier", "Granite", "Ironclad", "Junction", "Keystone"]
COMPANY_SUFFIXES = ["Inc", "LLC", "Corp", "Co", "Group", "Holdings", "Industries",
                    "Solutions", "Ltd", "Partners"]
LEAD_SOURCES = ["Website", "Referral", "Cold Call", "Trade Show", "Partner",
                "Social Media", "Webinar"]
LEAD_SOURCE_WEIGHTS = [0.28, 0.15, 0.17, 0.10, 0.12, 0.10, 0.08]
SOURCE_VALUE_PARAMS = {
    "Website": (2000, 18000, 60000), "Referral": (5000, 42000, 130000),
    "Cold Call": (1000, 11000, 35000), "Trade Show": (3000, 26000, 85000),
    "Partner": (4000, 36000, 110000), "Social Media": (1000, 9000, 28000),
    "Webinar": (2000, 17000, 50000),
}
OPEN_STAGES = ["New", "Contacted", "Qualified", "Proposal", "Negotiation"]
OPEN_STAGE_WEIGHTS = [0.32, 0.26, 0.20, 0.13, 0.09]
STAGE_LABEL_VARIANTS = {
    "New": ["New", "new", "NEW"],
    "Contacted": ["Contacted", "contacted", "CONTACTED"],
    "Qualified": ["Qualified", "qualified", "QUALIFIED"],
    "Proposal": ["Proposal", "proposal", "Proposal Sent"],
    "Negotiation": ["Negotiation", "negotiation", "Negotiating"],
    "Won": ["Won", "won", "Closed Won", "CLOSED WON"],
    "Lost": ["Lost", "lost", "Closed Lost"],
}
DATE_FORMATS = ["%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"]
SUFFIX_PUNCT_VARIANT = {"Inc": "Inc.", "Corp": "Corp.", "Co": "Co.", "Ltd": "Ltd."}
SUFFIX_WORD_VARIANT = {"Inc": "Incorporated", "Corp": "Corporation",
                       "Co": "Company", "Ltd": "Limited"}

HEADERS = ["Deal ID", "Company", "Deal Owner", "Deal Stage", "Amount",
           "Lead Source", "Create Date", "Close Date", "Last Activity Date",
           "Data Origin"]


def _fail(msg, code=2):
    print(f"demo_data.py: error: {msg}", file=sys.stderr)
    sys.exit(code)


# Adapted from src/generate_data.py: messy_date()
def messy_date(rng, d):
    return d.strftime(rng.choice(DATE_FORMATS))


# Adapted from src/generate_data.py: vary_company_name()
def vary_company_name(rng, name):
    words = name.split(" ")
    last = words[-1]
    variations = [
        lambda: name.replace(" ", "  ", 1),
        lambda: name + " ",
        lambda: name.upper(),
        lambda: name.lower(),
    ]
    if last in SUFFIX_PUNCT_VARIANT:
        variations.append(lambda: " ".join(words[:-1] + [SUFFIX_PUNCT_VARIANT[last]]))
    if last in SUFFIX_WORD_VARIANT:
        variations.append(lambda: " ".join(words[:-1] + [SUFFIX_WORD_VARIANT[last]]))
    result = rng.choice(variations)()
    return result if result != name else name + "."


def generate(seed, as_of, n_base, n_reps=15, dup_rate=0.03, missing_rate=0.05):
    rng = random.Random(seed)
    reps = [f"{rng.choice(FIRST_NAMES)} {rng.choice(LAST_NAMES)}" for _ in range(n_reps)]

    # Adapted from src/generate_data.py: make_leads()
    deals = []
    for i in range(1, n_base + 1):
        source = rng.choices(LEAD_SOURCES, weights=LEAD_SOURCE_WEIGHTS)[0]
        created = as_of - timedelta(days=rng.randint(10, 400))
        roll = rng.random()
        if roll < 0.45:
            canonical = rng.choices(OPEN_STAGES, weights=OPEN_STAGE_WEIGHTS)[0]
            close = None
        elif roll < 0.72:
            canonical = "Won"
            close = min(created + timedelta(days=rng.randint(10, 150)), as_of)
        else:
            canonical = "Lost"
            close = min(created + timedelta(days=rng.randint(5, 120)), as_of)
        low, mode, high = SOURCE_VALUE_PARAMS[source]
        value = round(rng.triangular(low, mode, high), -2)
        missing = rng.random() < missing_rate

        # Adapted from src/generate_data.py: make_activities(), reduced to
        # the one thing a deals export carries - the last activity date.
        if canonical in ("Won", "Lost"):
            last_act = max(created, close - timedelta(days=rng.randint(0, 5)))
        else:
            r = rng.random()
            if r < 0.08:
                last_act = None
            elif r < 0.23:
                last_act = max(created, as_of - timedelta(days=rng.randint(40, 120)))
            else:
                last_act = max(created, as_of - timedelta(days=rng.randint(0, 25)))

        deals.append({
            "Deal ID": f"D{i:05d}",
            "Company": f"{rng.choice(COMPANY_WORDS)} {rng.choice(COMPANY_SUFFIXES)}",
            "Deal Owner": rng.choice(reps),
            "Deal Stage": rng.choice(STAGE_LABEL_VARIANTS[canonical]),
            "Amount": "" if missing else f"{value:.2f}",
            "Lead Source": source,
            "Create Date": messy_date(rng, created),
            "Close Date": messy_date(rng, close) if close else "",
            "Last Activity Date": messy_date(rng, last_act) if last_act else "",
            "Data Origin": "SYNTHETIC",
        })

    # Duplicates sampled only from originals (as in the source generator).
    n_dupes = round(dup_rate * n_base)
    next_id = n_base + 1
    for orig in rng.sample(list(deals), n_dupes):
        dup = dict(orig)
        dup["Deal ID"] = f"D{next_id:05d}"
        next_id += 1
        dup["Company"] = vary_company_name(rng, orig["Company"])
        dup["Last Activity Date"] = ""  # re-entered record has no activity trail
        deals.append(dup)
    return deals, n_dupes


def main(argv=None):
    p = argparse.ArgumentParser(description="Write a seeded SYNTHETIC messy CRM deals export (CSV).")
    p.add_argument("--out", default="demo_crm_export_SYNTHETIC.csv", help="output CSV path")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--as-of", default="2026-06-30", help="ISO date treated as 'today' (default 2026-06-30)")
    p.add_argument("--n", type=int, default=1000, help="number of original deals (default 1000)")
    a = p.parse_args(argv)
    try:
        as_of = date.fromisoformat(a.as_of)
    except ValueError:
        _fail(f"--as-of must be an ISO date (YYYY-MM-DD), got {a.as_of!r}")
    if a.n < 1:
        _fail("--n must be >= 1")

    deals, n_dupes = generate(a.seed, as_of, a.n)
    out_dir = os.path.dirname(os.path.abspath(a.out))
    os.makedirs(out_dir, exist_ok=True)
    with open(a.out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=HEADERS)
        w.writeheader()
        w.writerows(deals)

    print(json.dumps({
        "synthetic": True,
        "warning": "SYNTHETIC DEMO DATA - not a real CRM export. Label every result derived from it as synthetic.",
        "out": os.path.abspath(a.out),
        "seed": a.seed,
        "as_of": as_of.isoformat(),
        "rows": len(deals),
        "original_deals": a.n,
        "duplicates_injected": n_dupes,
        "columns": HEADERS,
    }, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
