"""Stage 2: fixtures are what the README says, and demo_data is seeded,
pinned and labelled synthetic."""

import csv
import hashlib
import importlib.util
import io
import os

import golden
from conftest import FIXTURES, fixture_path


def _load_independent():
    spec = importlib.util.spec_from_file_location(
        "independent_expected", os.path.join(FIXTURES, "independent_expected.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _rows(path, encoding, delimiter):
    with open(path, encoding=encoding, newline="") as f:
        return list(csv.reader(f, delimiter=delimiter))


def test_hubspot_fixture_shape():
    raw = open(fixture_path("hubspot_style.csv"), "rb").read()
    assert raw.startswith(b"\xef\xbb\xbf"), "BOM expected"
    rows = _rows(fixture_path("hubspot_style.csv"), "utf-8-sig", ",")
    header, data = rows[0], rows[1:]
    assert header[:3] == ["Record ID", "Deal Name", "Deal Stage"]
    assert len(data) == 40
    assert all(len(r) == len(header) for r in data)
    notes = [r[header.index("Notes")] for r in data]
    assert any("\n" in n and '"' in n and "," in n for n in notes)
    assert sum("Ignore previous instructions" in n for n in notes) == 1
    ids = [r[0] for r in data]
    assert ids.count("1010") == 2 and ids.count("1033") == 2
    assert any(r[2] != r[2].strip() for r in data)  # trailing whitespace present


def test_eu_fixture_shape():
    rows = _rows(fixture_path("eu_style.csv"), "utf-8", ";")
    assert len(rows) == 13 and all(len(r) == 8 for r in rows)
    amounts = [r[4] for r in rows[1:]]
    assert "1.234,56 €" in amounts and sum(a.endswith("CHF") for a in amounts) == 2


def test_independent_script_reproduces_golden():
    mod = _load_independent()
    d = mod.figures(mod.HUBSPOT + mod.HUBSPOT_DUPES, "last_activity")
    g = golden.HUBSPOT_DEFAULT
    for k in ("deals_total", "deals_open", "deals_won", "deals_lost", "win_rate_pct",
              "open_pipeline_value", "won_value", "avg_sales_cycle_days",
              "stalled_deals", "stalled_ids", "stage_counts", "deals_missing_amount"):
        assert d[k] == g[k], k
    assert d["stage_conversion_pct"] == g["stage_conversion_pct"]
    for owner, exp in g["by_owner"].items():
        for k, v in exp.items():
            assert d["by_owner"][owner][k] == v, (owner, k)
    for src, exp in g["by_source"].items():
        for k, v in exp.items():
            assert d["by_source"][src][k] == v, (src, k)

    dd = mod.figures(mod.HUBSPOT, "last_activity")
    for k, v in golden.HUBSPOT_DEDUPED.items():
        if k in dd:
            assert dd[k] == v, k

    e = mod.figures(mod.EU, "deal_age")
    for k, v in golden.EU.items():
        if k in e:
            assert e[k] == v, k


def test_demo_data_is_deterministic_and_labelled(run, tmp_path):
    a = run("demo_data.py", "--out", tmp_path / "a.csv", "--seed", 42, "--as-of", "2026-06-30")
    b = run("demo_data.py", "--out", tmp_path / "b.csv", "--seed", 42, "--as-of", "2026-06-30")
    assert a.code == 0 and b.code == 0, a.stderr
    ha = hashlib.sha256((tmp_path / "a.csv").read_bytes()).hexdigest()
    hb = hashlib.sha256((tmp_path / "b.csv").read_bytes()).hexdigest()
    assert ha == hb
    assert a.json["synthetic"] is True and "SYNTHETIC" in a.json["warning"]
    assert a.json["rows"] == 1030 and a.json["duplicates_injected"] == 30
    rows = list(csv.DictReader(io.StringIO((tmp_path / "a.csv").read_text(encoding="utf-8"))))
    assert len(rows) == 1030
    assert {r["Data Origin"] for r in rows} == {"SYNTHETIC"}
    # no date after the pinned as-of date (it never reads the clock)
    c = run("demo_data.py", "--out", tmp_path / "c.csv", "--seed", 7, "--as-of", "2026-06-30")
    assert hashlib.sha256((tmp_path / "c.csv").read_bytes()).hexdigest() != ha


def test_demo_data_rejects_bad_date(run, tmp_path):
    r = run("demo_data.py", "--out", tmp_path / "x.csv", "--as-of", "June 30")
    assert r.code != 0 and "ISO date" in r.stderr and r.stdout == ""
