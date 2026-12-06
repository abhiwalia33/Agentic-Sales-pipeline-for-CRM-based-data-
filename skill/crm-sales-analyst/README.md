# crm-sales-analyst

An agent skill (`SKILL.md` standard) that lets a coding agent such as Claude
Code, Codex or Cursor analyse a **CRM deals export** (HubSpot-style or any
CSV) with local Python scripts. The host model asks the questions and writes
the answers. The scripts parse the data, load it, do the arithmetic and check
every number. There is no API key, no network access, and nothing leaves
the machine.

## What it does

| Step | Script | Guarantee |
|---|---|---|
| Profile | `profile_csv.py` | Detects encoding and delimiter; proposes column roles; flags ambiguous dates (DD/MM vs MM/DD) and amount styles (`$1,234.56`, `1.234,56 €`, `1 234,56 €`, `(neg)`); lists stage values. PII and notes columns are never printed. |
| Confirm | you + the agent | The draft `mapping.json` starts `"confirmed": false`. Stage meanings, date formats and currency are always questions for the user, never guesses. |
| Build | `build_warehouse.py` | Refuses unconfirmed or ambiguous mappings and unmapped stages. `rows_in = rows_loaded + rows_rejected`, with reasons. Duplicates are flagged, and removed only with `--dedupe`. Imputation is off unless `--impute`. Currencies are never summed together unless you give rates. |
| Ask | `kpis.py`, `query.py` | Win rate, pipeline value, sales cycle, stalled deals, stage conversion, and owner/source/month breakdowns. Each figure comes with its SQL, numerator, denominator and N. Ad-hoc SQL runs read-only (`mode=ro` + `query_only` + an authorizer). |
| Verify | `verify.py` | Recomputes every figure from the raw CSV in pandas (it shares no parsing code with the SQL path) and labels each one VERIFIED, MISMATCH or UNVERIFIED. `--spot-check` shows raw cells next to parsed values. |

Metric definitions are in [`references/metrics.md`](references/metrics.md),
and the mapping format is in [`references/mapping_schema.md`](references/mapping_schema.md).

## Install

Requirements: Python 3.10+ and `pandas` (`pip install pandas`). Nothing else.

Copy the `crm-sales-analyst/` folder into your agent's skills directory, for
example `~/.claude/skills/crm-sales-analyst/` (personal) or
`<project>/.claude/skills/crm-sales-analyst/` (one project). Other hosts
that support `SKILL.md` skills use their own skills folder.

## Example session (abridged)

```
you:   Analyse deals_export.csv. How healthy is the pipeline?
agent: (runs profile_csv.py)
       Before I load it, a few questions:
       1. "Create Date" values like 03/04/2026: day-first or month-first?
          (The file has no value that settles it.)
       2. Stages: is "Contract sent" open? Is "Closed won" won and
          "Closed lost" lost? What order do the open stages go in?
       3. Amounts use "$". USD?
you:   Month-first. Yes to all, in that order. USD.
agent: (writes the answers, sets confirmed: true, runs build_warehouse.py)
       Loaded 1,204 of 1,210 rows. 6 rejected (4 unparseable close dates,
       2 blank stages; see rejected_rows.csv). 11 duplicate candidates are
       included unless you want --dedupe.
agent: (runs kpis.py, then verify.py --kpi all)
       Win rate 41.3% = 212 won / 513 closed deals. VERIFIED
       Open pipeline $2,481,950.00 across 498 open deals with an amount. VERIFIED
       Stalled: 87 of 691 open deals (no activity for 30+ days before 2026-11-30). VERIFIED
```

These numbers illustrate the format only. They are not from a real run.

## Try it on synthetic data

```bash
python scripts/demo_data.py --out demo_SYNTHETIC.csv --seed 42 --as-of 2026-06-30
python scripts/profile_csv.py --input demo_SYNTHETIC.csv
```

The demo export is **synthetic**. Every row says so (`Data Origin =
SYNTHETIC`), and `kpis.py` labels the results.

## Tests

```bash
pip install pandas pytest
python -m pytest tests -q
```

The fixtures are hand-built (see [`tests/fixtures/README.md`](tests/fixtures/README.md)
for the expected figures and how they were computed independently).

## Limits

- Tested only on hand-built fixtures and seeded synthetic data. It has **not**
  been tested on a real HubSpot, Salesforce or Pipedrive export.
- One row per deal. There are no joins to separate activity or contact tables.
  "Stalled" uses a last-activity column if there is one, otherwise deal age.
- Duplicate detection is exact on the chosen key, after trimming and
  case-folding. Near-duplicates with re-spelled names are not caught.
- The verifier catches query, parsing and loading bugs. It cannot catch a
  **wrong mapping**: if a stage is mapped to the wrong status, both paths
  agree on the wrong answer. Confirmation and `--spot-check` exist for that.
- Imputed medians use round-half-even (the Python/pandas default). KPI
  display values use round-half-up. Verification compares unrounded values.
