# Metric definitions

Every metric is defined once, here. `kpis.py` implements each one in SQL over
the `deals` table, and `verify.py` re-implements each one in pandas from
the raw CSV. Every KPI that `kpis.py` emits carries its `sql`, `numerator`,
`denominator` and `n`.

Terms:
- **Loaded deals**: rows in the `deals` table. With the default build this
  *includes* duplicate candidates (flagged `is_duplicate_candidate = 1`);
  with `--dedupe` they are removed. `kpis.py` reports the duplicate count
  next to the results, so the reader knows which applies.
- **Status** comes only from the confirmed stage mapping: `open`, `won`, `lost`.
- **Closed** = `won` + `lost`.
- **As-of date**: `as_of_date` from the mapping, or the build date. Stored in
  the warehouse `meta` table.
- **Value KPIs** are always reported **per currency**. They are summed into
  one figure only when `base_currency` and `fx_rates` were supplied, and then
  also reported as `*_base`.
- **Rounding**: rates to 2 decimals, days to 1 decimal, money to 2 decimals,
  half away from zero. The unrounded figure is kept in `raw`, and
  verification compares `raw` values.

## Headline KPIs

| Key | Definition | Numerator | Denominator | N |
|---|---|---|---|---|
| `deals_total` | Count of loaded deals | count | – | all loaded |
| `deals_open` / `deals_won` / `deals_lost` | Count by status | count | – | all loaded |
| `win_rate_pct` | 100 × won / (won + lost) | won | won + lost (closed deals) | closed deals |
| `open_pipeline_value[CUR]` | SUM(amount) of open deals with a non-null amount, per currency | sum | – | open deals with an amount in that currency |
| `won_value[CUR]` | SUM(amount) of won deals with a non-null amount, per currency | sum | – | won deals with an amount in that currency |
| `avg_sales_cycle_days` | AVG(close_date − created_date) in days, **won deals only**, both dates present | sum of days | won deals with both dates | same |
| `stalled_deals` | Count of open deals matching the stalled rule below | stalled count | open deals | open deals |
| `deals_missing_amount` | Loaded deals whose amount is NULL (not imputed) | count | all loaded | all loaded |

Win rate uses **closed deals** as the denominator, never all deals. Open
deals have no outcome yet.

## Stalled-deal rule (the signal is stated in the output)

- If `last_activity_date` is mapped (signal `last_activity`): an open deal is
  stalled when it has **no** last-activity date, or
  `as_of − last_activity_date ≥ stalled_days` (default 30).
- Otherwise (signal `deal_age`): an open deal is stalled when
  `as_of − created_date ≥ stalled_age_days` (default 90). Open deals without
  a created date are not counted, and are reported as `stalled_unknown`.

## Breakdowns

Blank group values are grouped as `(blank)`, and deals without a created
date as `(no date)`.

| Key | Per group |
|---|---|
| `by_owner` | `deals`, `won`, `lost`, `win_rate_pct` (= won / (won+lost)), `won_value[CUR]` |
| `by_source` | `deals`, `won`, `conversion_pct` (= won / all deals from that source), `win_rate_pct` (= won / closed from that source) |
| `by_month` | month of `created_date` (`YYYY-MM`): `deals_created`, `won` (of those created that month) |
| `stage_counts` | per mapped stage label: `deals`, `open_value[CUR]` for open stages |

A group with no closed deals has `win_rate_pct = null` and is not shown as 0.

## Stage conversion (snapshot funnel)

A CRM export is a snapshot: it shows where each deal **is**, not every
stage it passed through. A lost deal's last stage is usually not recorded.
So, for each open stage with an `order` k:

    reached_k = open deals with order >= k  +  won deals
    stage_conversion_pct[k] = 100 × reached_k / (open deals with an order + won deals)

Lost deals are excluded from the funnel because we cannot know how far they
got. This is an approximation. Say so when you report it.

## What "duplicate candidate" means

Rows whose `duplicate_key` values (trimmed, case-folded) equal an earlier
row's. The first occurrence is kept as the original. Detection is exact on
the key. Near-duplicates ("Acme Inc." vs "ACME Incorporated") are **not**
caught unless the key avoids free-text fields.
