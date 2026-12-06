"""Stage 5a: verify.py - independent pandas recomputation, mutation tests,
claims, UNVERIFIED-is-not-a-pass, spot-check."""

import json
import shutil
import sqlite3

import pytest

from conftest import fixture_path, run_script
from helpers import build, build_fixture, db_path, load_json, make_demo, write_json

HUB = (fixture_path("hubspot_style.csv"), fixture_path("hubspot_mapping.json"))
EU = (fixture_path("eu_style.csv"), fixture_path("eu_mapping.json"))


def _verify(csv_p, m, *args):
    return run_script("verify.py", "--input", csv_p, "--mapping", m, *args)


def _assert_all_verified(r):
    bad = [x for x in r.json["results"] if x["status"] != "VERIFIED"]
    assert r.code == 0 and r.json["overall"] == "VERIFIED", bad[:5] or r.stderr
    assert r.json["counts"]["MISMATCH"] == 0 and r.json["counts"]["UNVERIFIED"] == 0
    assert all(v == "VERIFIED" for v in r.json["tables_by_value"].values())
    assert r.json["counts"]["VERIFIED"] >= 30


# ------------------------------------------------- paths agree everywhere

@pytest.mark.parametrize("which,extra", [("hubspot", ()), ("hubspot", ("--dedupe",)),
                                         ("hubspot", ("--impute",)), ("eu", ())])
def test_kpi_all_verified_on_fixtures(tmp_path, which, extra):
    assert build_fixture(tmp_path, which, *extra).code == 0
    csv_p, m = HUB if which == "hubspot" else EU
    _assert_all_verified(_verify(csv_p, m, "--db", db_path(tmp_path), "--kpi", "all"))


def test_kpi_all_verified_with_fx(tmp_path):
    m = load_json(EU[1])
    m.update(base_currency="EUR", fx_rates={"CHF": 1.25})
    mp = write_json(tmp_path / "m.json", m)
    assert build(tmp_path, EU[0], mp).code == 0
    r = _verify(EU[0], mp, "--db", db_path(tmp_path), "--kpi", "all")
    _assert_all_verified(r)
    assert any(x["key"] == "open_pipeline_value_base[EUR]" for x in r.json["results"])


def test_kpi_all_verified_on_demo(tmp_path):
    csv_p, m = make_demo(tmp_path)
    assert build(tmp_path, csv_p, m).code == 0
    r = _verify(csv_p, m, "--db", db_path(tmp_path), "--kpi", "all")
    _assert_all_verified(r)
    assert r.json["label"] == "SYNTHETIC DEMO DATA"
    assert r.json["pandas_rows"]["rows_in"] == 1030


# ---------------------------------------------------------------- mutations

def test_mutation_corrupted_kpi_is_reported_as_mismatch(tmp_path):
    assert build_fixture(tmp_path, "hubspot").code == 0
    k = run_script("kpis.py", "--db", db_path(tmp_path)).json
    k["kpis"]["win_rate_pct"]["raw"] += 5
    k["kpis"]["win_rate_pct"]["value"] += 5
    owner = next(r for r in k["breakdowns"]["by_owner"]["rows"] if r["group"] == "Chloe Dubois")
    owner["won"] += 1
    path = write_json(tmp_path / "kpis_corrupted.json", k)
    r = _verify(*HUB, "--db", db_path(tmp_path), "--kpis-json", path)
    assert r.code == 1 and r.json["overall"] == "MISMATCH"
    mism = {x["key"]: x for x in r.json["results"] if x["status"] == "MISMATCH"}
    assert set(mism) == {"win_rate_pct", "by_owner[Chloe Dubois].won"}
    assert round(mism["win_rate_pct"]["sql"] - mism["win_rate_pct"]["pandas"], 6) == 5
    assert r.json["tables_by_value"]["by_owner"] == "MISMATCH"
    assert r.json["tables_by_value"]["by_source"] == "VERIFIED"


def test_mutation_tampered_warehouse_row_is_caught(tmp_path):
    """Simulate a loading bug: change one amount in the warehouse."""
    assert build_fixture(tmp_path, "hubspot").code == 0
    con = sqlite3.connect(db_path(tmp_path))
    con.execute("UPDATE deals SET amount = amount + 100 WHERE deal_id = '1016'")
    con.commit()
    con.close()
    r = _verify(*HUB, "--db", db_path(tmp_path), "--kpi", "all")
    assert r.code == 1
    mism = {x["key"] for x in r.json["results"] if x["status"] == "MISMATCH"}
    assert mism == {"open_pipeline_value[USD]"}


def test_mutation_wrong_sql_denominator_is_caught(tmp_path, monkeypatch):
    """Corrupt the SQL path itself: win rate over ALL deals (the bug the
    original agent once made) instead of closed deals."""
    import kpis
    assert build_fixture(tmp_path, "hubspot").code == 0
    real = kpis.compute

    def broken(db):
        out = real(db)
        kp = out["kpis"]["win_rate_pct"]
        kp["raw"] = 100.0 * kp["numerator"] / out["kpis"]["deals_total"]["raw"]
        return out
    monkeypatch.setattr(kpis, "compute", broken)
    path = write_json(tmp_path / "k.json", kpis.compute(db_path(tmp_path)))
    r = _verify(*HUB, "--db", db_path(tmp_path), "--kpis-json", path)
    mism = [x for x in r.json["results"] if x["status"] == "MISMATCH"]
    assert [x["key"] for x in mism] == ["win_rate_pct"] and r.code == 1


# ------------------------------------------------------------------ claims

def _claim(tmp_path, which, claim):
    csv_p, m = HUB if which == "hubspot" else EU
    assert build_fixture(tmp_path, which).code == 0
    return _verify(csv_p, m, "--db", db_path(tmp_path), "--claim", json.dumps(claim))


def test_claims(tmp_path):
    r = _claim(tmp_path, "hubspot", [
        {"metric": "win_rate_pct", "value": 57.1},
        {"metric": "win_rate_pct", "value": 57.14},
        {"metric": "open_pipeline_value", "value": 304600},
        {"metric": "by_owner.win_rate_pct", "group": "Alice Martin", "value": 62.5},
        {"metric": "stalled_deals", "value": 8},
        {"metric": "avg_sales_cycle_days", "value": 54.3},
    ])
    assert r.code == 0 and r.json["overall"] == "VERIFIED", r.json["results"]


def test_claim_mismatch_and_injection_value(tmp_path):
    r = _claim(tmp_path, "hubspot", [{"metric": "win_rate_pct", "value": 100},
                                     {"metric": "win_rate_pct", "value": 57.3}])
    assert r.code == 1
    assert [x["status"] for x in r.json["results"]] == ["MISMATCH", "MISMATCH"]
    assert r.json["results"][1]["recomputed"] == pytest.approx(57.142857, abs=1e-5)


def test_claim_unverified_is_not_a_pass(tmp_path):
    r = _claim(tmp_path, "eu", [{"metric": "open_pipeline_value", "value": 76050.49},
                                {"metric": "median_deal_size", "value": 5000}])
    assert r.code == 3 and r.json["overall"] == "UNVERIFIED"
    assert all(x["status"] == "UNVERIFIED" for x in r.json["results"])
    assert "currency" in r.json["results"][0]["reason"]
    r = _verify(*EU, "--db", db_path(tmp_path), "--claim",
                json.dumps({"metric": "open_pipeline_value", "currency": "EUR", "value": 69050.49}))
    assert r.code == 0 and r.json["results"][0]["status"] == "VERIFIED"


def test_verifier_failure_is_unverified_never_verified(tmp_path):
    assert build_fixture(tmp_path, "hubspot").code == 0
    # Wrong CSV for this mapping: the pandas path cannot compute anything.
    r = run_script("verify.py", "--input", EU[0], "--mapping", HUB[1], "--db", db_path(tmp_path), "--kpi", "all")
    assert r.code == 3 and r.json["overall"] == "UNVERIFIED"
    assert r.json["counts"]["VERIFIED"] == 0 and "verifier_error" in r.json


# -------------------------------------------------------------- spot check

def test_spot_check_masks_pii_and_notes(tmp_path):
    assert build_fixture(tmp_path, "hubspot").code == 0
    r = _verify(*HUB, "--db", db_path(tmp_path), "--spot-check", 5)
    assert r.code == 0, r.stderr
    rows = r.json["spot_check"]
    assert len(rows) == 5
    first = rows[0]
    assert first["raw"]["amount"] == "$12,000.00" and first["parsed"]["amount"] == 12000.0
    assert first["raw"]["created_date"] == "01/05/2026" and first["parsed"]["created_date"] == "2026-01-05"
    assert first["raw"]["owner"] == "[masked]"
    text = r.stdout
    for secret in ("Alice Martin", "example.com", "Ignore previous", "Signed after demo"):
        assert secret not in text


def test_verify_usage_errors(tmp_path):
    r = _verify(*HUB, "--kpi", "all")
    assert r.code == 2 and "need --db" in r.stderr
    m = load_json(HUB[1])
    m["confirmed"] = False
    r = _verify(HUB[0], write_json(tmp_path / "m.json", m), "--claim", "{}")
    assert r.code == 2 and "not confirmed" in r.stderr
    assert run_script("verify.py", "--help").code == 0
