import decimal
import json
from pathlib import Path

import pytest
from sqlglot import exp

from querymem_relate import cli, seed as seed_mod
from querymem_relate.differential import normalize_value, rows_match
from querymem_relate.knowledge import RULES, Rule, Test

EXAMPLE = Path(__file__).parent.parent / "examples" / "orders.sql"


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    path = tmp_path_factory.mktemp("store") / "q.rl"
    report = seed_mod.seed(path)
    return path, report


def run(capsys, *argv):
    code = cli.main(list(argv))
    return code, json.loads(capsys.readouterr().out)


def test_normalize_folds_representation_only():
    assert normalize_value(1) is True
    assert normalize_value(3.0) == normalize_value(decimal.Decimal("3"))
    assert normalize_value(2) != normalize_value(3)
    assert rows_match([(1, "a"), (2, "b")], [(2, "b"), (True, "a")])


def test_seed_verifies_every_item(store):
    _, report = store
    assert report["rules"].pop("R-INT-DIV") == "redundant"  # sqlglot handles typed integer division itself
    assert set(report["rules"].values()) == {"trusted"}
    assert set(report["traps"].values()) == {"confirmed"}
    assert set(report["gates"].values()) == {"confirmed"}


def test_seed_rejects_a_wrong_rule(tmp_path, monkeypatch):
    wrong = Rule("R-WRONG", "a / b -> a * b", RULES[0].match, lambda n: exp.Mul(this=n.left.copy(), expression=n.right.copy()), [Test("SELECT 7/2")])
    no_op = Rule("R-NO-OP", "a / b -> a / b", RULES[0].match, lambda n: n.copy(), [Test("SELECT 7/2")])
    monkeypatch.setattr(seed_mod, "RULES", [wrong, no_op])
    assert seed_mod.seed(tmp_path / "bad.rl")["rules"] == {"R-WRONG": "rejected", "R-NO-OP": "redundant"}


def test_check_rewrites_and_proves(store, capsys):
    path, _ = store
    code, out = run(capsys, "--store", str(path), "check", "SELECT 7/2, CAST(3.9 AS INTEGER)")
    assert code == 0
    assert out["verdict"] == "rewrite"
    assert [r["id"] for r in out["rules"]] == ["R-CAST-TRUNC"]
    assert out["target_sql"] == "SELECT 7 // NULLIF(2, 0), CAST(TRUNC(3.9) AS INT)"
    assert out["verification"]["verdict"] == "PASS"


def test_check_catches_unicode_trap(store, capsys):
    path, _ = store
    sql = "SELECT customer FROM orders WHERE customer LIKE 'él%'"
    code, out = run(capsys, "--store", str(path), "check", sql, "--setup", str(EXAMPLE))
    assert code == 1
    assert out["verdict"] == "mismatch"
    assert [t["id"] for t in out["traps"]] == ["T-ILIKE-UNICODE"]


def test_check_blocks_gate(store, capsys):
    path, _ = store
    code, out = run(capsys, "--store", str(path), "check", "SELECT length(randomblob(4))")
    assert (code, out["verdict"], out["gates"][0]["id"]) == (1, "block", "G-RANDOMBLOB")


def test_why_returns_proof_and_errors(store, capsys):
    path, _ = store
    code, out = run(capsys, "--store", str(path), "why", "R-LIKE-ILIKE")
    assert code == 0 and out["warns"] == ["T-ILIKE-UNICODE"]
    assert {r["kind"] for t in out["tests"] for r in t["runs"]} == {"rewrite", "without_rule", "plain_sqlglot"}
    code, out = run(capsys, "--store", str(path), "why", "R-NOPE")
    assert code == 2 and out["error"]["code"] == "UNKNOWN_ID"
