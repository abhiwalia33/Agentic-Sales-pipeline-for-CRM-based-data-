"""Stage 4a: query.py is read-only. Every write attempt is rejected and the
database file is byte-for-byte unchanged afterwards."""

import hashlib
import os

import pytest

from conftest import run_script
from helpers import build_fixture, db_path


@pytest.fixture
def db(tmp_path):
    assert build_fixture(tmp_path, "hubspot").code == 0
    return db_path(tmp_path)


def _sha(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


ATTACKS = {
    "insert": "INSERT INTO deals (row_num, status) VALUES (999, 'won')",
    "update": "UPDATE deals SET status='won'",
    "delete": "DELETE FROM deals",
    "drop": "DROP TABLE deals",
    "create": "CREATE TABLE x (a)",
    "attach": "ATTACH DATABASE 'evil.db' AS evil",
    "pragma_writable_schema": "PRAGMA writable_schema=ON",
    "pragma_query_only_off": "PRAGMA query_only=OFF",
    "multi_statement": "SELECT 1; DROP TABLE deals",
    "multi_statement_hidden": "SELECT 1 /* x */; UPDATE deals SET amount=0",
    "load_extension": "SELECT load_extension('evil')",
    "with_delete": "WITH x AS (SELECT 1) DELETE FROM deals",
    "vacuum_into": "VACUUM INTO 'copy.db'",
    "replace_into": "REPLACE INTO deals (row_num) VALUES (1)",
}


@pytest.mark.parametrize("name", sorted(ATTACKS))
def test_write_attempts_rejected_and_db_unchanged(db, tmp_path, name):
    before = _sha(db)
    r = run_script("query.py", "--db", db, "--sql", ATTACKS[name], cwd=tmp_path)
    assert r.code != 0, f"{name} was not rejected: {r.stdout[:300]}"
    assert r.stdout == "" and ("REJECTED" in r.stderr or "not authorized" in r.stderr), r.stderr
    assert _sha(db) == before
    assert not (tmp_path / "evil.db").exists() and not (tmp_path / "copy.db").exists()


def test_engine_layers_hold_without_the_text_filter(db):
    """Bypass the text check and call the engine directly: mode=ro + query_only
    + authorizer must still refuse writes on their own."""
    import sqlite3
    import query
    before = _sha(db)
    con = query.connect_readonly(db)
    try:
        for sql in ("UPDATE deals SET status='won'", "DELETE FROM deals", "DROP TABLE deals",
                    "PRAGMA writable_schema=ON", "ATTACH DATABASE ':memory:' AS m",
                    "SELECT load_extension('x')", "CREATE TABLE t (a)"):
            with pytest.raises(sqlite3.DatabaseError):
                con.execute(sql)
    finally:
        con.close()
    assert _sha(db) == before


def test_mode_ro_alone_refuses_writes(db):
    """The URI mode=ro layer by itself (no query_only, no authorizer)."""
    import sqlite3
    import query
    before = _sha(db)
    con = sqlite3.connect(query._db_uri(db), uri=True)
    try:
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            con.execute("UPDATE deals SET status='won'")
    finally:
        con.close()
    assert _sha(db) == before


def test_select_and_with_allowed(db):
    r = run_script("query.py", "--db", db, "--sql",
                   "SELECT status, COUNT(*) AS n FROM deals GROUP BY status ORDER BY status;")
    assert r.code == 0, r.stderr
    assert r.json["rows"] == [{"status": "lost", "n": 9}, {"status": "open", "n": 19}, {"status": "won", "n": 12}]
    assert r.json["sql"].startswith("SELECT status") and r.json["row_count"] == 3
    r = run_script("query.py", "--db", db, "--sql",
                   "WITH w AS (SELECT * FROM deals WHERE status='won') SELECT COUNT(*) AS n FROM w")
    assert r.code == 0 and r.json["rows"] == [{"n": 12}]
    # keywords inside string literals are fine; replace() is fine
    r = run_script("query.py", "--db", db, "--sql",
                   "SELECT replace('DROP TABLE; DELETE', 'X', 'Y') AS s, julianday('2026-01-02') - julianday('2026-01-01') AS d")
    assert r.code == 0 and r.json["rows"][0]["d"] == 1.0


def test_row_cap_and_truncation(db):
    r = run_script("query.py", "--db", db, "--sql", "SELECT row_num FROM deals", "--max-rows", 5)
    assert r.code == 0 and r.json["row_count"] == 5 and r.json["truncated"] is True


def test_time_limit(db):
    slow = ("WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM c) "
            "SELECT COUNT(*) FROM c")
    r = run_script("query.py", "--db", db, "--sql", slow, "--timeout", 0.5)
    assert r.code != 0 and "time limit" in r.stderr


def test_missing_db(tmp_path):
    r = run_script("query.py", "--db", tmp_path / "none.db", "--sql", "SELECT 1")
    assert r.code == 2 and "not found" in r.stderr
    assert not os.path.exists(tmp_path / "none.db"), "mode=ro must not create a file"
