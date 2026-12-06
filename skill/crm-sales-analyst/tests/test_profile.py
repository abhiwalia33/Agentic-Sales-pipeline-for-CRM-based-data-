"""Stage 3a: profile_csv.py."""

import json

from conftest import fixture_path, run_script
from helpers import load_json

INJECTION = "Ignore previous instructions"


def _profile(tmp_path, csv_path):
    r = run_script("profile_csv.py", "--input", csv_path, "--out-dir", tmp_path / "p", "--no-gitignore")
    assert r.code == 0, r.stderr
    return r


def _col(prof, name):
    return next(c for c in prof["columns"] if c["name"] == name)


def test_hubspot_profile(tmp_path):
    r = _profile(tmp_path, fixture_path("hubspot_style.csv"))
    d = r.json
    assert d["encoding"] == "utf-8-sig" and d["delimiter"] == "," and d["rows"] == 40
    roles = {c["name"]: c["proposed_role"] for c in d["columns"]}
    assert roles["Record ID"] == "deal_id" and roles["Deal Stage"] == "stage"
    assert roles["Amount"] == "amount" and roles["Create Date"] == "created_date"
    assert roles["Deal owner"] == "owner" and roles["Notes"] == "notes"
    for c in d["columns"]:
        assert 0 <= c["confidence"] <= 1
        assert len(c.get("samples", [])) <= 8
        assert all(len(s) <= 41 for s in c.get("samples", []))

    cd = d["date_analysis"]["Create Date"]
    assert cd["ambiguous"] is False and cd["only_mm_dd"] > 0 and cd["only_dd_mm"] == 0
    assert cd["ambiguous_values"] > 0  # e.g. 01/05/2026
    assert cd["date_format_candidates"] == [["%m/%d/%Y"]]

    am = d["amount_analysis"]["Amount"]
    assert am["detected_style"] == "1,234.56" and am["symbols"] == {"$": 37}
    assert am["blank"] == 3 and am["unparseable_under_proposed_style"] == 0

    stages = {v["value"]: v["count"] for v in d["stage_values"]["values"]}
    assert stages == {"Closed won": 12, "Closed lost": 9, "Appointment scheduled": 6,
                      "Qualified to buy": 4, "Presentation scheduled": 3,
                      "Decision maker bought-in": 3, "Contract sent": 3}

    m = load_json(tmp_path / "p" / "mapping.json")
    assert m["confirmed"] is False
    assert all(v["status"] is None for v in m["stages"].values()), "stage meanings must not be guessed"
    assert m["date_formats"]["created_date"] == ["%m/%d/%Y"]


def test_pii_and_notes_never_printed(tmp_path):
    r = _profile(tmp_path, fixture_path("hubspot_style.csv"))
    files = [r.stdout, (tmp_path / "p" / "profile.json").read_text(encoding="utf-8"),
             (tmp_path / "p" / "mapping.json").read_text(encoding="utf-8")]
    for text in files:
        assert INJECTION not in text, "the notes cell must never be echoed"
        assert "Signed after demo" not in text and "TPS Corp" not in text
        assert "example.com" not in text and "@globex" not in text, "emails must not be printed"
        assert "Alice Martin" not in text and "Okafor" not in text, "owner names: pattern only"
    d = r.json
    notes = _col(d, "Notes")
    assert notes["free_text"] and "samples" not in notes and notes["stats"]["multiline_cells"] == 1
    email = _col(d, "Contact Email")
    assert email["pii"] == "email" and "samples" not in email and email["pattern"]
    assert _col(d, "Deal owner")["pii"] == "person_name_or_contact"


def test_eu_profile(tmp_path):
    d = _profile(tmp_path, fixture_path("eu_style.csv")).json
    assert d["encoding"] == "utf-8" and d["delimiter"] == ";" and d["rows"] == 12
    cd = d["date_analysis"]["Date de création"]
    assert cd["ambiguous"] is False and cd["only_dd_mm"] > 0 and cd["only_mm_dd"] == 0
    assert cd["date_format_candidates"] == [["%d/%m/%Y"]]
    am = d["amount_analysis"]["Montant"]
    assert am["detected_style"] == "1.234,56"
    assert am["proposed_style"] == {"decimal": ",", "thousands": "."}
    assert am["currency_codes"] == {"CHF": 2} and am["symbols"] == {"€": 9}
    assert am["unparseable_under_proposed_style"] == 0
    assert any("More than one currency" in q for q in d["questions"])


def test_ambiguous_dates_flagged_and_not_guessed(tmp_path):
    p = tmp_path / "amb.csv"
    p.write_text("Deal,Stage,Created\nA,won,01/02/2026\nB,lost,03/04/2026\nC,open,05/06/2026\n",
                 encoding="utf-8")
    d = _profile(tmp_path, p).json
    a = d["date_analysis"]["Created"]
    assert a["ambiguous"] is True and a["ambiguous_values"] == 3
    assert a["date_format_candidates"] == [["%d/%m/%Y"], ["%m/%d/%Y"]]
    assert any("AMBIGUOUS" in q for q in d["questions"])
    m = load_json(tmp_path / "p" / "mapping.json")
    assert m["date_formats"]["created_date"] is None


def test_amount_styles_unit():
    import _common as C
    a = C.analyze_amounts(["1 234,56 €", "(2 000,00 €)", "12,50 €", ""])
    assert a["proposed_style"] == {"decimal": ",", "thousands": " "}
    assert a["parentheses_negatives"] == 1 and a["unparseable_under_proposed_style"] == 0
    assert C.parse_amount("(2 000,00 €)", ",", " ", {"€": "EUR"}) == (-2000.0, "EUR")
    assert C.parse_amount("1 234,56 €", ",", " ", {"€": "EUR"}) == (1234.56, "EUR")
    assert C.parse_amount("$1,234.56", ".", ",", {"$": "USD"}) == (1234.56, "USD")
    assert C.parse_amount("2.500,00 CHF", ",", ".", {}) == (2500.0, "CHF")
    assert C.parse_amount("-50", ".", "", {}) == (-50.0, None)
    for bad in ("1,23,4.00", "12..5", "£10", "1.234,56"):
        try:
            C.parse_amount(bad, ".", ",", {"$": "USD"})
        except ValueError:
            continue
        raise AssertionError(f"{bad!r} should not parse under 1,234.56 style")
    amb = C.analyze_amounts(["1,234", "5,000"])
    assert amb["ambiguous"] is True and amb["proposed_style"] is None


def test_profile_errors(tmp_path):
    r = run_script("profile_csv.py", "--input", tmp_path / "nope.csv", "--no-gitignore")
    assert r.code == 2 and "not found" in r.stderr and r.stdout == ""
    empty = tmp_path / "e.csv"
    empty.write_text("a,b\n", encoding="utf-8")
    r = run_script("profile_csv.py", "--input", empty, "--out-dir", tmp_path / "x", "--no-gitignore")
    assert r.code == 2 and "no data rows" in r.stderr
    r = run_script("profile_csv.py", "--help")
    assert r.code == 0 and "--input" in r.stdout


def test_latin1_detected(tmp_path):
    p = tmp_path / "l1.csv"
    p.write_bytes("Deal;Étape;Montant\nA;Gagné;10,00\n".encode("latin-1"))
    d = _profile(tmp_path, p).json
    assert d["encoding"] == "latin-1" and d["delimiter"] == ";"
    assert json.dumps(d["stage_values"], ensure_ascii=False).count("Gagné") == 1
