import decimal
import json
from pathlib import Path

import pytest
from sqlglot import exp

from querymem_relate import cli, engines, seed as seed_mod
from querymem_relate.differential import normalize_value, rows_match
from querymem_relate.knowledge import PAIRS, Pair, Rule, Test

EXAMPLES = Path(__file__).parent.parent / "examples"
SQLITE = PAIRS["sqlite->duckdb"]
needs_pg = pytest.mark.skipif(not engines.available("postgres"), reason="uv sync --extra postgres")


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    path = tmp_path_factory.mktemp("store") / "q.rl"
    return path, seed_mod.seed(path)


def run(capsys, *argv):
    code = cli.main(list(argv))
    return code, json.loads(capsys.readouterr().out)


def test_normalize_folds_representation_only():
    assert normalize_value(1) is True
    assert normalize_value(decimal.Decimal("0")) is False
    assert normalize_value(3.0) == normalize_value(decimal.Decimal("3"))
    assert normalize_value(2) != normalize_value(3)
    assert rows_match([(1, "a"), (2, "b")], [(2, "b"), (True, "a")])


def test_seed_verifies_sqlite_pair(store):
    report = store[1]["pairs"]["sqlite->duckdb"]
    assert report["rules"].pop("R-INT-DIV") == "redundant"  # sqlglot handles typed integer division itself
    assert set(report["rules"].values()) == {"trusted"}
    assert set(report["traps"].values()) == {"confirmed"}
    assert set(report["gates"].values()) == {"confirmed"}


def test_seed_rejects_a_wrong_rule(tmp_path):
    wrong = Rule("R-WRONG", "a / b -> a * b", SQLITE.rules[0].match, lambda n: exp.Mul(this=n.left.copy(), expression=n.right.copy()), [Test("SELECT 7/2")])
    no_op = Rule("R-NO-OP", "a / b -> a / b", SQLITE.rules[0].match, lambda n: n.copy(), [Test("SELECT 7/2")])
    pairs = {"sqlite->duckdb": Pair("sqlite", "duckdb", [wrong, no_op], [], [])}
    report = seed_mod.seed(tmp_path / "bad.rl", pairs)["pairs"]["sqlite->duckdb"]
    assert report["rules"] == {"R-WRONG": "rejected", "R-NO-OP": "redundant"}


def test_check_rewrites_and_proves(store, capsys):
    code, out = run(capsys, "--store", str(store[0]), "check", "SELECT 7/2, CAST(3.9 AS INTEGER)")
    assert (code, out["pair"], out["verdict"]) == (0, "sqlite->duckdb", "rewrite")
    assert [r["id"] for r in out["rules"]] == ["R-CAST-TRUNC"]
    assert out["target_sql"] == "SELECT 7 // NULLIF(2, 0), CAST(TRUNC(3.9) AS INT)"
    assert out["verification"]["verdict"] == "PASS"


def test_check_catches_unicode_trap(store, capsys):
    sql = "SELECT customer FROM orders WHERE customer LIKE 'él%'"
    code, out = run(capsys, "--store", str(store[0]), "check", sql, "--setup", str(EXAMPLES / "orders.sql"))
    assert (code, out["verdict"]) == (1, "mismatch")
    assert [t["id"] for t in out["traps"]] == ["T-ILIKE-UNICODE"]


def test_check_blocks_gate(store, capsys):
    code, out = run(capsys, "--store", str(store[0]), "check", "SELECT length(randomblob(4))")
    assert (code, out["verdict"], out["gates"][0]["id"]) == (1, "block", "G-RANDOMBLOB")


def test_why_returns_proof_and_errors(store, capsys):
    code, out = run(capsys, "--store", str(store[0]), "why", "R-LIKE-ILIKE")
    assert code == 0 and out["warns"] == ["T-ILIKE-UNICODE"] and out["source"] == "sqlite"
    assert {r["kind"] for t in out["tests"] for r in t["runs"]} == {"rewrite", "without_rule", "plain_sqlglot"}
    code, out = run(capsys, "--store", str(store[0]), "why", "R-NOPE")
    assert code == 2 and out["error"]["code"] == "UNKNOWN_ID"


def test_check_reports_missing_engine(store, capsys, monkeypatch):
    monkeypatch.setattr(engines, "available", lambda e: e != "postgres")
    code, out = run(capsys, "--store", str(store[0]), "check", "SELECT 1", "--from", "postgres")
    assert (code, out["error"]["code"]) == (2, "ENGINE_UNAVAILABLE")


@needs_pg
def test_seed_verifies_postgres_pair(store):
    report = store[1]["pairs"]["postgres->duckdb"]
    assert set(report["rules"].values()) == {"trusted"}
    assert set(report["traps"].values()) == {"confirmed"}
    assert set(report["gates"].values()) == {"confirmed"}


@needs_pg
def test_postgres_check_rewrite_trap_gate(store, capsys):
    s = str(store[0])
    code, out = run(capsys, "--store", s, "check", "SELECT round(2.5::float8)", "--from", "postgres")
    assert (code, out["verdict"], [r["id"] for r in out["rules"]]) == (0, "rewrite", ["PG-R-ROUND-FLOAT"])
    code, out = run(capsys, "--store", s, "check", "SELECT name FROM products ORDER BY name", "--from", "postgres", "--setup", str(EXAMPLES / "products.pg.sql"))
    assert [t["id"] for t in out["traps"]] == ["PG-T-COLLATION"]
    # ORDER BY makes row order part of the result, so the collation difference is a mismatch.
    assert (code, out["verdict"], out["verification"]["ordered"]) == (1, "mismatch", True)
    code, out = run(capsys, "--store", s, "check", "CREATE TABLE x(id SERIAL)", "--from", "postgres")
    assert (code, out["verdict"]) == (1, "block")


@needs_pg
def test_pairs_do_not_share_rules(store, capsys):
    # LIKE is case-sensitive in Postgres too, so the SQLite ILIKE rule must not apply.
    code, out = run(capsys, "--store", str(store[0]), "check", "SELECT 'Abc' LIKE 'abc'", "--from", "postgres")
    assert (code, out["verdict"], out["rules"]) == (0, "safe", [])


@needs_pg
def test_postgres_checks_get_separate_schemas():
    for _ in range(2):
        src, _tgt = engines.executors("postgres", "duckdb", "CREATE TABLE t(a INT); INSERT INTO t VALUES (1);")
        assert src("SELECT count(*) FROM t") == [(1,)]
