"""Stage 3b: build_warehouse.py - refusal gates, row conservation, parsing,
currency handling, duplicates and imputation (off by default)."""

import csv
import os
import sqlite3

import golden
from conftest import fixture_path, run_script
from helpers import build, build_fixture, db_path, load_json, make_demo, mapping_copy, write_json


def _rows(tmp_path, sql, out="out"):
    con = sqlite3.connect(f"file:{db_path(tmp_path, out)}?mode=ro", uri=True)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


# ---------------------------------------------------------------- refusals

def test_refuses_without_confirmation(tmp_path):
    m = mapping_copy("hubspot_mapping.json", tmp_path, confirmed=False)
    r = build(tmp_path, fixture_path("hubspot_style.csv"), m)
    assert r.code == 2 and "not confirmed" in r.stderr
    assert not os.path.exists(db_path(tmp_path)), "nothing may be written on refusal"
    m2 = mapping_copy("hubspot_mapping.json", tmp_path, confirmed="yes")  # truthy is not enough
    assert build(tmp_path, fixture_path("hubspot_style.csv"), m2).code == 2


def test_refuses_profile_draft_as_is(tmp_path):
    p = run_script("profile_csv.py", "--input", fixture_path("hubspot_style.csv"),
                   "--out-dir", tmp_path / "p", "--no-gitignore")
    assert p.code == 0
    r = build(tmp_path, fixture_path("hubspot_style.csv"), tmp_path / "p" / "mapping.json")
    assert r.code == 2 and "not confirmed" in r.stderr


def test_refuses_ambiguous_date_until_resolved(tmp_path):
    csv_p = tmp_path / "amb.csv"
    csv_p.write_text("Deal,Stage,Created\nA,won,01/02/2026\nB,lost,03/04/2026\nC,open,05/06/2026\n",
                     encoding="utf-8")
    m = {"confirmed": True, "encoding": "utf-8", "delimiter": ",",
         "columns": {"deal_name": "Deal", "stage": "Stage", "created_date": "Created"},
         "date_formats": {"created_date": ["%d/%m/%Y"]},
         "stages": {"won": {"status": "won"}, "lost": {"status": "lost"}, "open": {"status": "open"}}}
    r = build(tmp_path, csv_p, write_json(tmp_path / "m.json", m))
    assert r.code == 2 and "ambiguous" in r.stderr and "resolved_ambiguities" in r.stderr
    assert not os.path.exists(db_path(tmp_path))

    m["date_formats"]["created_date"] = None
    r = build(tmp_path, csv_p, write_json(tmp_path / "m.json", m))
    assert r.code == 2 and "no explicit format" in r.stderr

    m["date_formats"]["created_date"] = ["%d/%m/%Y"]
    m["resolved_ambiguities"] = {"created_date": "user: exported from a UK instance, day first"}
    r = build(tmp_path, csv_p, write_json(tmp_path / "m.json", m))
    assert r.code == 0, r.stderr
    assert _rows(tmp_path, "SELECT created_date FROM deals ORDER BY row_num") == \
        [("2026-02-01",), ("2026-04-03",), ("2026-06-05",)]


def test_refuses_format_that_contradicts_data(tmp_path):
    m = load_json(fixture_path("hubspot_mapping.json"))
    m["date_formats"]["created_date"] = ["%d/%m/%Y"]
    r = build(tmp_path, fixture_path("hubspot_style.csv"), write_json(tmp_path / "m.json", m))
    assert r.code == 2 and "only valid as month-first" in r.stderr


def test_refuses_mixed_order_format_list(tmp_path):
    m = load_json(fixture_path("hubspot_mapping.json"))
    m["date_formats"]["created_date"] = ["%m/%d/%Y", "%d/%m/%Y"]
    r = build(tmp_path, fixture_path("hubspot_style.csv"), write_json(tmp_path / "m.json", m))
    assert r.code == 2 and "mixes day-first and month-first" in r.stderr


def test_refuses_unmapped_stage_and_lists_it(tmp_path):
    m = load_json(fixture_path("hubspot_mapping.json"))
    del m["stages"]["Contract sent"]
    m["stages"]["Qualified to buy"]["status"] = None
    r = build(tmp_path, fixture_path("hubspot_style.csv"), write_json(tmp_path / "m.json", m))
    assert r.code == 2
    assert "unmapped stage value(s)" in r.stderr and "Contract sent" in r.stderr
    assert "Qualified to buy" in r.stderr
    assert not os.path.exists(db_path(tmp_path))


def test_refuses_amount_without_currency(tmp_path):
    csv_p = tmp_path / "plain.csv"
    csv_p.write_text("Deal,Stage,Amount\nA,won,1000\nB,lost,250.50\n", encoding="utf-8")
    m = {"confirmed": True, "encoding": "utf-8", "delimiter": ",",
         "columns": {"deal_name": "Deal", "stage": "Stage", "amount": "Amount"},
         "amount_style": {"decimal": ".", "thousands": "", "currency_symbols": {}},
         "stages": {"won": {"status": "won"}, "lost": {"status": "lost"}}}
    r = build(tmp_path, csv_p, write_json(tmp_path / "m.json", m))
    assert r.code == 2 and "no default_currency" in r.stderr
    m["default_currency"] = "GBP"
    r = build(tmp_path, csv_p, write_json(tmp_path / "m.json", m))
    assert r.code == 0 and r.json["currencies"] == {"GBP": 2}


# ---------------------------------------------------------- conservation

def _check_conservation(tmp_path, r, out="out"):
    assert r.code == 0, r.stderr
    q = r.json
    assert q["rows_in"] == q["rows_loaded"] + q["rows_rejected"] and q["conservation_ok"]
    n_db = _rows(tmp_path, "SELECT COUNT(*) FROM deals", out)[0][0]
    with open(os.path.join(tmp_path, out, "rejected_rows.csv"), encoding="utf-8", newline="") as f:
        n_rej = len(list(csv.reader(f))) - 1
    assert n_db == q["rows_loaded"] and n_rej == q["rows_rejected"]
    return q


def test_conservation_hubspot(tmp_path):
    q = _check_conservation(tmp_path, build_fixture(tmp_path, "hubspot"))
    g = golden.HUBSPOT_DEFAULT
    assert (q["rows_in"], q["rows_loaded"], q["rows_rejected"], q["duplicate_candidates"]) == \
        (g["rows_in"], g["rows_loaded"], g["rows_rejected"], g["duplicate_candidates"])


def test_conservation_hubspot_dedupe(tmp_path):
    q = _check_conservation(tmp_path, build_fixture(tmp_path, "hubspot", "--dedupe"))
    g = golden.HUBSPOT_DEDUPED
    assert (q["rows_in"], q["rows_loaded"], q["rows_rejected"]) == (g["rows_in"], g["rows_loaded"], g["rows_rejected"])
    assert q["rejected_by_reason"] == {"duplicate_removed": 2}


def test_conservation_eu(tmp_path):
    q = _check_conservation(tmp_path, build_fixture(tmp_path, "eu"))
    assert (q["rows_in"], q["rows_loaded"], q["rows_rejected"]) == (12, 12, 0)


def test_conservation_demo(tmp_path):
    csv_p, m = make_demo(tmp_path)
    q = _check_conservation(tmp_path, build(tmp_path, csv_p, m))
    assert q["rows_in"] == 1030 and q["synthetic"] is True


def test_conservation_with_bad_rows(tmp_path):
    src = fixture_path("hubspot_style.csv")
    text = open(src, encoding="utf-8-sig").read()
    text += ('2001,Bad Date Deal,Closed won,"$1,000.00",13/45/2026,,Alice Martin,Referrals,,,\n'
             '2002,Bad Amount Deal,Closed lost,"$1.000,00",01/02/2026,,Ben Okafor,Referrals,,,secret note\n'
             '2003,Too Few Fields,Closed won\n'
             '2004,No Stage,,"$5.00",01/02/2026,,Ben Okafor,Referrals,,,\n')
    p = tmp_path / "bad.csv"
    p.write_text(text, encoding="utf-8-sig")
    m = load_json(fixture_path("hubspot_mapping.json"))
    m["date_formats"]["created_date"] = ["%m/%d/%Y"]
    r = build(tmp_path, p, write_json(tmp_path / "m.json", m))
    q = _check_conservation(tmp_path, r)
    assert q["rows_in"] == 44 and q["rows_loaded"] == 40 and q["rows_rejected"] == 4
    assert q["rejected_by_reason"] == {"unparseable_created_date": 1, "unparseable_amount": 1,
                                       "field_count_mismatch": 1, "missing_stage": 1}
    rej = (tmp_path / "out" / "rejected_rows.csv").read_text(encoding="utf-8")
    assert "secret note" not in rej and "[withheld]" in rej, "notes/PII withheld in rejected_rows.csv"


# --------------------------------------------------------- parsed values

def test_hubspot_parsed_values(tmp_path):
    assert build_fixture(tmp_path, "hubspot").code == 0
    got = {r[0]: r[1:] for r in _rows(
        tmp_path, "SELECT deal_id, amount, created_date, close_date FROM deals WHERE is_duplicate_candidate=0")}
    for deal_id, exp in golden.HUBSPOT_PARSED_SAMPLES.items():
        assert got[deal_id] == exp, deal_id
    # trailing whitespace trimmed: one owner 'Ben Okafor', one 'Closed won' label
    owners = {r[0] for r in _rows(tmp_path, "SELECT DISTINCT owner FROM deals")}
    assert owners == {"Alice Martin", "Ben Okafor", "Chloe Dubois"}
    assert _rows(tmp_path, "SELECT stage, stage_raw FROM deals WHERE deal_id='1002'") == [("Closed won", "Closed won")]
    assert _rows(tmp_path, "SELECT DISTINCT currency FROM deals WHERE amount IS NOT NULL") == [("USD",)]


def test_eu_parsed_values_and_currencies_kept_apart(tmp_path):
    r = build_fixture(tmp_path, "eu")
    assert r.code == 0
    got = {x[0]: x[1:] for x in _rows(tmp_path, "SELECT deal_id, amount, currency, created_date FROM deals")}
    for deal_id, exp in golden.EU_PARSED_SAMPLES.items():
        assert got[deal_id] == exp, deal_id
    assert r.json["currencies"] == {"EUR": 9, "CHF": 2}
    assert any("never summed" in w for w in r.json["warnings"])
    assert _rows(tmp_path, "SELECT COUNT(*) FROM deals WHERE amount_base IS NOT NULL")[0][0] == 0


def test_fx_conversion_only_with_user_rates(tmp_path):
    m = load_json(fixture_path("eu_mapping.json"))
    m["base_currency"] = "EUR"
    r = build(tmp_path, fixture_path("eu_style.csv"), write_json(tmp_path / "m.json", m))
    assert r.code == 2 and "fx_rates missing for ['CHF']" in r.stderr
    m["fx_rates"] = {"CHF": 1.25}
    r = build(tmp_path, fixture_path("eu_style.csv"), write_json(tmp_path / "m.json", m))
    assert r.code == 0
    assert _rows(tmp_path, "SELECT amount_base FROM deals WHERE deal_id='E04'") == [(3125.0,)]


# ---------------------------------------------------- dupes & imputation

def test_duplicates_flagged_not_removed_by_default(tmp_path):
    r = build_fixture(tmp_path, "hubspot")
    assert r.json["duplicate_candidates"] == 2 and r.json["duplicates_removed"] == 0
    assert any("INCLUDED in all KPIs" in w for w in r.json["warnings"])
    flagged = _rows(tmp_path, "SELECT deal_id, row_num FROM deals WHERE is_duplicate_candidate=1 ORDER BY row_num")
    assert flagged == [("1010", 39), ("1033", 40)], "first occurrence is the original"


def test_imputation_off_by_default(tmp_path):
    r = build_fixture(tmp_path, "hubspot")
    assert r.json["impute"] is False and r.json["imputed"] == {"amount": 0}
    assert _rows(tmp_path, "SELECT COUNT(*) FROM deals WHERE amount IS NULL")[0][0] == 3
    assert _rows(tmp_path, "SELECT SUM(amount_imputed) FROM deals")[0][0] == 0


def test_imputation_opt_in_is_flagged(tmp_path):
    r = build_fixture(tmp_path, "hubspot", "--impute")
    assert r.code == 0 and r.json["imputed"] == {"amount": 3}
    got = dict(_rows(tmp_path, "SELECT deal_id, amount FROM deals WHERE amount_imputed=1"))
    assert set(got) == {"1018", "1019", "1020"}
    assert got["1018"] == 18000.0      # median of Paid Search amounts
    assert got["1020"] == 15200.0      # median of Referrals amounts
    # Organic Search, 14 amounts incl. the 2 flagged duplicates; middle pair
    # 7,250.25 and 8,800 -> 8,025.125 (stored rounded to 2 dp).
    assert abs(got["1019"] - 8025.125) <= 0.01
    assert _rows(tmp_path, "SELECT COUNT(*) FROM deals WHERE amount IS NULL")[0][0] == 0


def test_impute_refused_on_multi_currency(tmp_path):
    r = build_fixture(tmp_path, "eu", "--impute")
    assert r.code == 2 and "--impute refused" in r.stderr


# ------------------------------------------------------------- hygiene

def test_untrusted_cell_not_loaded_or_echoed(tmp_path):
    r = build_fixture(tmp_path, "hubspot")
    assert "Ignore previous instructions" not in r.stdout
    raw = open(db_path(tmp_path), "rb").read()
    assert b"Ignore previous instructions" not in raw, "notes are not loaded into the warehouse"
    assert _rows(tmp_path, "SELECT status FROM deals WHERE deal_id='1024'") == [("open",)]


def test_gitignore_added_inside_repo(tmp_path):
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    r = run_script("build_warehouse.py", "--input", fixture_path("eu_style.csv"),
                   "--mapping", fixture_path("eu_mapping.json"), "--out", repo / ".crm_skill")
    assert r.code == 0, r.stderr
    assert r.json["gitignore"]["added"] is True
    assert ".crm_skill/" in (repo / ".gitignore").read_text(encoding="utf-8")
    r2 = run_script("build_warehouse.py", "--input", fixture_path("eu_style.csv"),
                    "--mapping", fixture_path("eu_mapping.json"), "--out", repo / ".crm_skill")
    assert r2.json["gitignore"].get("already_present") is True
    assert (repo / ".gitignore").read_text(encoding="utf-8").count(".crm_skill/") == 1


def test_build_help_and_missing_input(tmp_path):
    assert run_script("build_warehouse.py", "--help").code == 0
    r = build(tmp_path, tmp_path / "none.csv", fixture_path("hubspot_mapping.json"))
    assert r.code == 2 and "not found" in r.stderr
