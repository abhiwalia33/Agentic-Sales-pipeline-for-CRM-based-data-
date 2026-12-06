"""Builders used by several test modules."""

import json
import os

from conftest import fixture_path, run_script

DEMO_STAGE_STATUS = {
    "new": ("open", 1), "contacted": ("open", 2), "qualified": ("open", 3),
    "proposal": ("open", 4), "proposal sent": ("open", 4),
    "negotiation": ("open", 5), "negotiating": ("open", 5),
    "won": ("won", None), "closed won": ("won", None),
    "lost": ("lost", None), "closed lost": ("lost", None),
}


def load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def write_json(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2, ensure_ascii=False)
    return str(path)


def mapping_copy(name, tmp_path, **changes):
    m = load_json(fixture_path(name))
    m.update(changes)
    return write_json(tmp_path / f"m_{name}", m)


def build(tmp_path, csv_path, mapping_path, *extra, out="out"):
    return run_script("build_warehouse.py", "--input", csv_path, "--mapping", mapping_path,
                      "--out", tmp_path / out, "--no-gitignore", *extra)


def build_fixture(tmp_path, which, *extra, out="out"):
    csv_name, map_name = {"hubspot": ("hubspot_style.csv", "hubspot_mapping.json"),
                          "eu": ("eu_style.csv", "eu_mapping.json")}[which]
    return build(tmp_path, fixture_path(csv_name), fixture_path(map_name), *extra, out=out)


def make_demo(tmp_path, seed=42, as_of="2026-06-30"):
    """Generate demo data, profile it, and answer the questions the way a user
    would (stage meanings from the generator's label set). Returns (csv, mapping)."""
    csv_path = tmp_path / "demo_SYNTHETIC.csv"
    r = run_script("demo_data.py", "--out", csv_path, "--seed", seed, "--as-of", as_of)
    assert r.code == 0, r.stderr
    p = run_script("profile_csv.py", "--input", csv_path, "--out-dir", tmp_path / "prof", "--no-gitignore")
    assert p.code == 0, p.stderr
    m = load_json(tmp_path / "prof" / "mapping.json")
    for label in m["stages"]:
        status, order = DEMO_STAGE_STATUS[label.casefold()]
        m["stages"][label] = {"status": status, "order": order}
    m["default_currency"] = "USD"
    m["as_of_date"] = as_of
    m["confirmed"] = True
    return csv_path, write_json(tmp_path / "demo_mapping.json", m)


def db_path(tmp_path, out="out"):
    return os.path.join(tmp_path, out, "warehouse.db")
