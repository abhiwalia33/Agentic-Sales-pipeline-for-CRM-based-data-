# mapping.json format

`profile_csv.py` writes a **draft** `mapping.json` with `"confirmed": false`.
The host agent shows it to the user, asks every open question, edits the
file with the answers, and only then sets `"confirmed": true`.
`build_warehouse.py` refuses to run on an unconfirmed mapping.

## Full example

```json
{
  "confirmed": true,
  "source_file": "hubspot_style.csv",
  "encoding": "utf-8-sig",
  "delimiter": ",",
  "synthetic": false,

  "columns": {
    "deal_id": "Record ID",
    "deal_name": "Deal Name",
    "company": null,
    "owner": "Deal owner",
    "stage": "Deal Stage",
    "amount": "Amount",
    "currency": null,
    "created_date": "Create Date",
    "close_date": "Close Date",
    "last_activity_date": "Last Activity Date",
    "source": "Original Source",
    "notes": "Notes"
  },
  "ignored_columns": ["Contact Email"],
  "pii_columns": ["Deal owner", "Contact Email"],

  "date_formats": {
    "created_date": ["%m/%d/%Y"],
    "close_date": ["%m/%d/%Y"],
    "last_activity_date": ["%m/%d/%Y"]
  },
  "resolved_ambiguities": {},

  "amount_style": {
    "decimal": ".",
    "thousands": ",",
    "currency_symbols": {"$": "USD"}
  },
  "default_currency": null,
  "base_currency": null,
  "fx_rates": {},

  "stages": {
    "Appointment scheduled":    {"status": "open", "order": 1},
    "Qualified to buy":         {"status": "open", "order": 2},
    "Presentation scheduled":   {"status": "open", "order": 3},
    "Decision maker bought-in": {"status": "open", "order": 4},
    "Contract sent":            {"status": "open", "order": 5},
    "Closed won":               {"status": "won"},
    "Closed lost":              {"status": "lost"}
  },

  "duplicate_key": ["deal_id"],
  "as_of_date": "2026-11-30",
  "stalled_days": 30,
  "stalled_age_days": 90
}
```

## Fields

| Field | Required | Meaning |
|---|---|---|
| `confirmed` | yes | Must be `true` before a build. Set it only after the user has answered every question. |
| `source_file` | no | Informational. |
| `encoding` | yes | One of `utf-8-sig`, `utf-8`, `latin-1`. The profiler detects it. |
| `delimiter` | yes | `,`, `;` or `\t`. The profiler detects it. |
| `synthetic` | no | `true` for demo data. `kpis.py` then marks every result as synthetic. |
| `columns` | yes | Role → source column header (exact text), or `null` if not present. Roles: `deal_id`, `deal_name`, `company`, `owner`, `stage`, `amount`, `currency`, `created_date`, `close_date`, `last_activity_date`, `source`, `notes`. Only `stage` is mandatory. Any header not mapped to a role is ignored. |
| `ignored_columns` | no | Informational list of headers deliberately not used. |
| `pii_columns` | no | Headers whose values are never printed (profile samples, spot-check). The notes column is always treated this way. |
| `date_formats` | yes for every mapped date role | A list of Python `strptime` formats tried **in order**, e.g. `["%Y-%m-%d", "%d/%m/%Y"]`. No "auto". A list may not mix a day-first and a month-first format: the build refuses that. |
| `resolved_ambiguities` | when the profile flagged a date column `ambiguous` | Role → a short note of the user's answer, e.g. `{"created_date": "user confirmed export is US MM/DD"}`. The build refuses an ambiguous column without an entry here. |
| `amount_style.decimal` | if `amount` mapped | `.` or `,`. |
| `amount_style.thousands` | if `amount` mapped | `,`, `.`, ` ` (space; NBSP and narrow NBSP are also accepted as spaces) or `""`. Must differ from `decimal`. |
| `amount_style.currency_symbols` | no | Symbol → ISO code, e.g. `{"$": "USD", "€": "EUR"}`. Three-letter uppercase codes in the cell (e.g. `CHF`) are always recognised as themselves. |
| `default_currency` | when some amounts carry no symbol/code and no `currency` column is mapped | ISO code applied to those amounts. The build refuses rather than guess. |
| `base_currency`, `fx_rates` | no | Only when the user supplies rates. `fx_rates` maps code → value of 1 unit in base currency, e.g. `{"CHF": 1.07}` with `base_currency: "EUR"`. Without them, value KPIs stay per currency and are never summed across currencies. |
| `stages` | yes | Every distinct non-blank stage value (trimmed, compared case-insensitively) → `{"status": "open" | "won" | "lost", "order": int?}`. `order` is the pipeline position for open stages and drives stage conversion. Unmapped values make the build refuse and list them. |
| `duplicate_key` | no | List of roles whose trimmed, case-folded values identify a duplicate. Default: `["deal_id"]` if mapped, else every mapped role except `notes`. |
| `as_of_date` | no | ISO date used as "today" for stalled-deal rules. Default: the build date (recorded in the warehouse). Set it for reproducible results. |
| `stalled_days` | no | Default 30. Used when `last_activity_date` is mapped. |
| `stalled_age_days` | no | Default 90. Used when there is no activity column (deal-age signal). |

## Rules the build enforces

- `confirmed` must be `true`.
- Every mapped date role has an explicit format list; no list mixes `%d…%m` with `%m…%d`.
- A column the data shows as ambiguous needs a `resolved_ambiguities` entry.
- A format that contradicts the data (e.g. `%d/%m/%Y` while some values are
  only valid as month-first) is refused, with counts.
- Every stage value is mapped.
- Amounts without a determinable currency need `default_currency`.
- `--impute` is refused when more than one currency is present.
