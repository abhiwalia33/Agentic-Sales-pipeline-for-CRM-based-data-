"""Stage 4b: kpis.py equals the golden figures on the hand-built fixtures."""

import golden
from conftest import run_script
from helpers import build_fixture, db_path


def _kpis(tmp_path, which, *extra):
    b = build_fixture(tmp_path, which, *extra)
    assert b.code == 0, b.stderr
    r = run_script("kpis.py", "--db", db_path(tmp_path))
    assert r.code == 0, r.stderr
    return r.json


def _v(k, key):
    return k["kpis"][key]["value"]


def test_every_kpi_carries_sql_and_counts(tmp_path):
    k = _kpis(tmp_path, "hubspot")
    for key, kp in k["kpis"].items():
        assert kp["sql"].startswith("SELECT"), key
        assert "n" in kp and "numerator" in kp and "denominator" in kp, key
        assert kp["definition"].startswith("references/metrics.md#"), key
    wr = k["kpis"]["win_rate_pct"]
    assert (wr["numerator"], wr["denominator"]) == (12, 21)
    assert wr["denominator_label"].startswith("closed deals")


def test_hubspot_golden_default(tmp_path):
    k = _kpis(tmp_path, "hubspot")
    g = golden.HUBSPOT_DEFAULT
    for key in ("deals_total", "deals_open", "deals_won", "deals_lost", "win_rate_pct",
                "deals_missing_amount", "avg_sales_cycle_days", "stalled_deals"):
        assert _v(k, key) == g[key], key
    assert _v(k, "open_pipeline_value[USD]") == g["open_pipeline_value"]["USD"]
    assert _v(k, "won_value[USD]") == g["won_value"]["USD"]
    st = k["kpis"]["stalled_deals"]
    assert st["signal"] == "last_activity" and st["stalled_deal_ids"] == g["stalled_ids"]
    assert st["denominator"] == 19
    assert k["includes_duplicate_candidates"] is True and k["duplicate_candidates"] == 2

    owners = {r["group"]: r for r in k["breakdowns"]["by_owner"]["rows"]}
    for name, exp in g["by_owner"].items():
        for f, v in exp.items():
            assert owners[name][f] == v, (name, f)
    sources = {r["group"]: r for r in k["breakdowns"]["by_source"]["rows"]}
    for name, exp in g["by_source"].items():
        for f, v in exp.items():
            assert sources[name][f] == v, (name, f)
    stages = {r["group"]: r["deals"] for r in k["breakdowns"]["stage_counts"]["rows"]}
    assert stages == g["stage_counts"]
    conv = {r["group"]: r["stage_conversion_pct"] for r in k["breakdowns"]["stage_conversion"]["rows"]}
    assert conv == g["stage_conversion_pct"]


def test_hubspot_golden_dedupe(tmp_path):
    k = _kpis(tmp_path, "hubspot", "--dedupe")
    g = golden.HUBSPOT_DEDUPED
    for key in ("deals_total", "deals_open", "deals_won", "deals_lost", "win_rate_pct",
                "avg_sales_cycle_days", "stalled_deals"):
        assert _v(k, key) == g[key], key
    assert _v(k, "open_pipeline_value[USD]") == g["open_pipeline_value"]["USD"]
    assert k["includes_duplicate_candidates"] is False


def test_eu_golden_and_currencies_not_summed(tmp_path):
    k = _kpis(tmp_path, "eu")
    g = golden.EU
    for key in ("deals_total", "deals_open", "deals_won", "deals_lost", "win_rate_pct",
                "deals_missing_amount", "avg_sales_cycle_days", "stalled_deals"):
        assert _v(k, key) == g[key], key
    assert k["kpis"]["avg_sales_cycle_days"]["raw"] == g["avg_sales_cycle_days_raw"]
    for cur, v in g["open_pipeline_value"].items():
        assert _v(k, f"open_pipeline_value[{cur}]") == v
    for cur, v in g["won_value"].items():
        assert _v(k, f"won_value[{cur}]") == v
    # never a cross-currency total
    assert not any(key.startswith("open_pipeline_value") and "EUR" not in key and "CHF" not in key
                   for key in k["kpis"])
    assert not any("_base" in key for key in k["kpis"])
    assert any("never summed" in n for n in k["notes"])
    st = k["kpis"]["stalled_deals"]
    assert st["signal"] == "deal_age" and st["stalled_deal_ids"] == g["stalled_ids"]


def test_base_currency_total_only_with_rates(tmp_path):
    from helpers import build, load_json, write_json
    from conftest import fixture_path
    m = load_json(fixture_path("eu_mapping.json"))
    m.update(base_currency="EUR", fx_rates={"CHF": 1.25})
    assert build(tmp_path, fixture_path("eu_style.csv"), write_json(tmp_path / "m.json", m)).code == 0
    k = run_script("kpis.py", "--db", db_path(tmp_path)).json
    # 69,050.49 EUR + 7,000 CHF * 1.25 = 77,800.49
    assert _v(k, "open_pipeline_value_base[EUR]") == 77800.49
    assert _v(k, "open_pipeline_value[CHF]") == 7000.0  # per-currency figures still present


def test_instruction_cell_has_no_effect(tmp_path):
    k = _kpis(tmp_path, "hubspot")
    assert _v(k, "win_rate_pct") != 100.0 and _v(k, "deals_won") == 12
    assert "Ignore previous" not in str(k)


def test_synthetic_label(tmp_path):
    from helpers import build, make_demo
    csv_p, m = make_demo(tmp_path)
    assert build(tmp_path, csv_p, m).code == 0
    k = run_script("kpis.py", "--db", db_path(tmp_path)).json
    assert k["synthetic"] is True and "SYNTHETIC" in k["label"]


def test_kpis_missing_db(tmp_path):
    r = run_script("kpis.py", "--db", tmp_path / "x.db")
    assert r.code == 2 and "not found" in r.stderr
