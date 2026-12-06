"""Golden (expected) figures for the hand-built fixtures.

Headline figures were computed by hand (working in tests/fixtures/README.md)
and cross-checked with tests/fixtures/independent_expected.py, a stdlib
script over hand-transcribed row values that shares no code with the skill.
test_fixtures.py asserts that script still reproduces these constants.
"""

HUBSPOT_AS_OF = "2026-11-30"

HUBSPOT_DEFAULT = {  # default build: the 2 duplicate candidates are kept (flagged)
    "rows_in": 40, "rows_loaded": 40, "rows_rejected": 0, "duplicate_candidates": 2,
    "deals_total": 40, "deals_open": 19, "deals_won": 12, "deals_lost": 9,
    "win_rate_pct": 57.14, "deals_missing_amount": 3,
    "open_pipeline_value": {"USD": 304600.00},
    "won_value": {"USD": 137750.74},
    "avg_sales_cycle_days": 54.3,
    "stalled_deals": 8,
    "stalled_ids": ["1005", "1015", "1019", "1024", "1031", "1034", "1036", "1037"],
    "by_owner": {
        "Alice Martin": {"deals": 14, "won": 5, "lost": 3, "win_rate_pct": 62.5, "won_value": {"USD": 34750.25}},
        "Ben Okafor": {"deals": 14, "won": 4, "lost": 3, "win_rate_pct": 57.14, "won_value": {"USD": 50000.49}},
        "Chloe Dubois": {"deals": 12, "won": 3, "lost": 3, "win_rate_pct": 50.0, "won_value": {"USD": 53000.00}},
    },
    "by_source": {
        "(blank)": {"deals": 2, "won": 1, "conversion_pct": 50.0, "win_rate_pct": 100.0},
        "Direct Traffic": {"deals": 6, "won": 1, "conversion_pct": 16.67, "win_rate_pct": 33.33},
        "Organic Search": {"deals": 15, "won": 4, "conversion_pct": 26.67, "win_rate_pct": 57.14},
        "Paid Search": {"deals": 8, "won": 3, "conversion_pct": 37.5, "win_rate_pct": 60.0},
        "Referrals": {"deals": 9, "won": 3, "conversion_pct": 33.33, "win_rate_pct": 60.0},
    },
    "stage_counts": {"Appointment scheduled": 6, "Closed lost": 9, "Closed won": 12,
                     "Contract sent": 3, "Decision maker bought-in": 3,
                     "Presentation scheduled": 3, "Qualified to buy": 4},
    "stage_conversion_pct": {1: 100.0, 2: 80.65, 3: 67.74, 4: 58.06, 5: 48.39},
}

HUBSPOT_DEDUPED = {  # build with --dedupe: the 2 duplicates are rejected as 'duplicate_removed'
    "rows_in": 40, "rows_loaded": 38, "rows_rejected": 2,
    "deals_total": 38, "deals_open": 18, "deals_won": 12, "deals_lost": 8,
    "win_rate_pct": 60.0,
    "open_pipeline_value": {"USD": 302800.00},
    "won_value": {"USD": 137750.74},
    "avg_sales_cycle_days": 54.3,
    "stalled_deals": 8,
}

EU_AS_OF = "2026-11-30"

EU = {
    "rows_in": 12, "rows_loaded": 12, "rows_rejected": 0, "duplicate_candidates": 0,
    "deals_total": 12, "deals_open": 6, "deals_won": 4, "deals_lost": 2,
    "win_rate_pct": 66.67, "deals_missing_amount": 1,
    "open_pipeline_value": {"CHF": 7000.00, "EUR": 69050.49},
    "won_value": {"CHF": 2500.00, "EUR": 14714.56},
    "avg_sales_cycle_days": 46.3,   # raw 46.25 -> half away from zero
    "avg_sales_cycle_days_raw": 46.25,
    "stalled_deals": 3,              # deal_age signal (no activity column), >= 90 days
    "stalled_ids": ["E05", "E09", "E11"],
}

# Parsed values for specific cells, read by hand from the CSV text.
HUBSPOT_PARSED_SAMPLES = {
    # Record ID: (amount, created ISO, close ISO)
    "1001": (12000.00, "2026-01-05", "2026-02-20"),   # 01/05 ambiguous in isolation -> Jan 5 (MM/DD)
    "1002": (8500.50, "2026-01-14", "2026-03-03"),
    "1009": (9999.99, "2026-03-18", "2026-05-06"),
    "1014": (7250.25, "2026-04-22", "2026-05-30"),
    "1018": (None, "2026-05-12", "2026-06-11"),      # blank amount stays NULL
}
EU_PARSED_SAMPLES = {
    "E01": (1234.56, "EUR", "2026-01-15"),
    "E02": (12500.00, "EUR", "2026-02-03"),          # 03/02 -> 3 Feb (DD/MM)
    "E04": (2500.00, "CHF", "2026-03-05"),
    "E12": (980.00, "EUR", "2026-08-18"),
    "E10": (None, None, "2026-10-28"),
}
