import datetime
import decimal
import json
import os
import signal
import threading
import uuid
from pathlib import Path

import pytest
from sqlglot import exp

from querymem_relate import cli, engines, graph
from querymem_relate import seed as seed_mod
from querymem_relate.differential import normalize_value, rows_match
from querymem_relate.knowledge import PAIRS, Gate, Pair, Rule, Test, Trap

EXAMPLES = Path(__file__).parent.parent / "examples"
SQLITE = PAIRS["sqlite->duckdb"]
needs_pg = pytest.mark.skipif(not engines.available("postgres"), reason="uv sync --extra postgres")
MINI = Path(__file__).parent / "workload_mini"


def copy_mini(dest: Path) -> Path:
    """Copy the mini workload to `dest`. Its fixture is named after the directory."""
    import shutil

    shutil.copytree(MINI, dest)
    (dest / "workload_mini.sqlite.sql").rename(dest / f"{dest.name}.sqlite.sql")
    return dest


def _reject_nan(c):
    raise ValueError(f"non-standard JSON constant {c}")


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    path = tmp_path_factory.mktemp("store") / "q.rl"
    return path, seed_mod.seed(path, allow_partial=True)  # without the extra, the postgres pair is skipped


def run(capsys, *argv):
    code = cli.main(list(argv))
    return code, json.loads(capsys.readouterr().out, parse_constant=_reject_nan)


def interrupted(capsys, *argv):
    """Run the CLI and send this process a real SIGINT (Ctrl-C) after 0.5 s."""
    old = signal.getsignal(signal.SIGINT)
    timer = threading.Timer(0.5, os.kill, (os.getpid(), signal.SIGINT))
    timer.start()
    try:
        return run(capsys, *argv)
    finally:
        timer.cancel()
        signal.signal(signal.SIGINT, old)


# ---- comparison ---------------------------------------------------------------------------------


def test_normalize_folds_representation_only():
    assert normalize_value(True) == normalize_value(1) == normalize_value(decimal.Decimal("1.000"))
    assert normalize_value(2) != normalize_value(3)
    assert rows_match([(1, "a"), (2, "b")], [(2, "b"), (True, "a")])


def test_float_matches_exact_numeric_to_15_digits():
    # Postgres avg(int) is numeric, DuckDB's is a double.
    assert rows_match([(decimal.Decimal("1.66666666666666666667"),)], [(1.6666666666666667,)])
    assert rows_match([(decimal.Decimal("0E-20"),)], [(0.0,)])
    # Two exact values must be equal, so DECIMAL(18,3) rounding is still a mismatch.
    assert not rows_match([(decimal.Decimal("1.23456"),)], [(decimal.Decimal("1.235"),)])


def test_nan_and_json_compare_by_value():
    assert rows_match([(float("nan"),)], [(float("nan"),)])
    assert rows_match([(decimal.Decimal("NaN"),)], [(float("nan"),)])
    assert rows_match([({"b": 1, "a": 2},)], [({"a": 2, "b": 1},)])


def test_exact_values_match_regardless_of_order():
    assert rows_match([(1234567890123456,), (1234567890123457,)], [(1234567890123457,), (1234567890123456,)])
    # An integer that turns into a lossy double is a real change.
    assert not rows_match([(9007199254740993,)], [(9007199254740992.0,)])
    assert rows_match([(2,)], [(2.0,)])


def test_json_numbers_and_nan_text():
    assert rows_match([({"a": 2},)], [({"a": 2.0},)])
    assert rows_match([({"a": 10**20},)], [({"a": 1e20},)])
    assert not rows_match([("NaN",)], [(float("nan"),)])


def test_timeouts_for_embedded_engines(monkeypatch):
    monkeypatch.setattr(engines, "STATEMENT_TIMEOUT_S", 0.5)
    with engines.executors("sqlite", "duckdb") as (src, tgt):
        with pytest.raises(engines.StatementTimeout):
            src("WITH RECURSIVE r(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM r) SELECT count(*) FROM r")
        with pytest.raises(engines.StatementTimeout):
            tgt("SELECT sum(a.range * b.range) FROM range(300000) a, range(300000) b")
        assert src("SELECT 1") == [(1,)]  # the connection still works after a timeout


def test_sanitize_hides_local_paths():
    import tempfile

    msg = f'Cannot access directory "{Path.home()}/.duckdb/x" in {tempfile.gettempdir()}/y'
    out = engines.sanitize(msg)
    assert str(Path.home()) not in out and tempfile.gettempdir() not in out


def test_null_compares_only_to_null():
    for other in (0, 0.0, float("nan"), "None", ""):
        assert not rows_match([(None,)], [(other,)]), other
    assert not rows_match([(None, 1)], [(1, None)])
    assert rows_match([(None,)], [(None,)])


def test_json_integers_stay_exact():
    J = engines.JsonText
    assert not rows_match([(J('{"id": 12345678901234567}'),)], [(J('{"id": 1.2345678901234568e+16}'),)])
    assert rows_match([(J('{"a": 2, "b": 1}'),)], [(J('{"b":1,"a":2.0}'),)])


def test_json_is_not_null_or_text():
    J = engines.JsonText
    assert not rows_match([(J("null"),)], [(None,)])
    assert not rows_match([(J('"a"'),)], [("a",)])


def test_strict_types_keep_bool_date_bytes_apart():
    import datetime as dt

    cases = [(True, 1), (dt.date(2024, 1, 1), dt.datetime(2024, 1, 1)), (b"hi", "hi")]
    for a, b in cases:
        assert rows_match([(a,)], [(b,)]), (a, b)  # loose, for SQLite
        assert not rows_match([(a,)], [(b,)], strict=True), (a, b)


def test_strict_types_tag_nested_and_temporal_values():
    u = uuid.UUID("a0eebc99-9c0b-4ef8-bb6d-6bb9bd380a11")
    for a, b in [(u, str(u)), (datetime.timedelta(days=1), "1 day, 0:00:00"), (datetime.time(12), "12:00:00")]:
        assert rows_match([(a,)], [(b,)]), (a, b)  # loose, for SQLite
        assert not rows_match([(a,)], [(b,)], strict=True), (a, b)
    for a, b in [([1, 2], '[{"$num":"1"},{"$num":"2"}]'), ({"a": 1}, '{"a":{"$num":"1"}}')]:
        assert normalize_value(a) == b  # loose: canonical JSON text
        assert not rows_match([(a,)], [(b,)], strict=True), (a, b)
        assert rows_match([(a,)], [(a,)], strict=True), a
    assert not rows_match([([1, 2],)], [((1, 2),)], strict=True)
    assert not rows_match([([1],)], [({"1": 1},)], strict=True)


def test_unknown_order_keys_compare_whole_rows():
    assert not rows_match([(1,), (2,)], [(2,), (1,)], order_keys=[])
    assert rows_match([(1,), (2,)], [(2,), (1,)])


def test_check_budget_and_statement_cap(monkeypatch):
    monkeypatch.setattr(engines, "CHECK_TIMEOUT_S", 1.0)
    with engines.executors("sqlite", "duckdb") as (src, _tgt):
        slow = "WITH RECURSIVE r(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM r WHERE x < 3000000) SELECT count(*) FROM r"
        with pytest.raises(engines.StatementTimeout):
            src(";".join([slow] * 10))
    monkeypatch.setattr(engines, "MAX_STATEMENTS", 3)
    with engines.executors("sqlite", "duckdb") as (src, _tgt):
        with pytest.raises(engines.ResourceLimit):
            src("SELECT 1; SELECT 2; SELECT 3; SELECT 4")


def test_result_size_cap(monkeypatch):
    monkeypatch.setattr(engines, "MAX_RESULT_ROWS", 100)
    with engines.executors("sqlite", "duckdb") as (_src, tgt):
        with pytest.raises(engines.ResourceLimit):
            tgt("SELECT * FROM range(1000)")


def test_duckdb_spills_to_a_private_capped_dir():
    with engines.executors("sqlite", "duckdb") as (_src, tgt):
        spill, cap, secrets, extensions = tgt(
            "SELECT current_setting('temp_directory'), current_setting('max_temp_directory_size'), "
            "current_setting('secret_directory'), current_setting('extension_directory')"
        )[0]
        assert "querymem-duckdb-" in spill and Path(spill).is_dir()
        assert cap.startswith(("1.0 GiB", "953.6 MiB", "1GB", "1.0GB")) or "GiB" in cap or "MiB" in cap
        assert secrets.startswith(spill) and extensions.startswith(spill)
        with pytest.raises(Exception, match="locked"):
            tgt("SET secret_directory = '/tmp'")
    assert not Path(spill).exists() and spill not in engines._duckdb_dirs


def test_sqlite_caps_string_and_blob_size():
    with engines.executors("sqlite", "duckdb") as (src, _tgt):
        with pytest.raises(Exception, match="too big"):
            src(f"SELECT length(zeroblob({engines.MAX_RESULT_BYTES + 1}))")


def test_empty_statements_do_not_crash(store, capsys, tmp_path):
    (tmp_path / "e.sql").write_text("CREATE TABLE t(x INT);; INSERT INTO t VALUES (1);")
    code, out = run(capsys, "--store", str(store[0]), "check", "SELECT x FROM t;;", "--setup", str(tmp_path / "e.sql"))
    assert (code, out["verdict"]) == (0, "safe")


def test_setup_that_does_not_parse(store, capsys, tmp_path):
    (tmp_path / "bad.sql").write_text("CREATE TABLE t(i INT;")
    code, out = run(capsys, "--store", str(store[0]), "check", "SELECT 1", "--setup", str(tmp_path / "bad.sql"))
    assert (code, out["error"]["code"]) == (2, "SETUP_ERROR")


def test_seed_deletes_a_pair_that_fails_midway(tmp_path, monkeypatch):
    real, calls = seed_mod._diff, []

    def flaky(*a, **k):
        calls.append(1)
        if len(calls) > 3:  # after the first trap's tests are written
            raise engines.EngineError("engine died", "restart it")
        return real(*a, **k)

    monkeypatch.setattr(seed_mod, "_diff", flaky)
    report = seed_mod.seed(tmp_path / "p.rl", {"sqlite->duckdb": SQLITE}, allow_partial=True)
    assert report["pairs"]["sqlite->duckdb"] == {"skipped": "engine died", "fix": "restart it"}
    conn = graph.connect(tmp_path / "p.rl", read_only=True)
    try:
        assert graph.statuses(conn, "sqlite", "duckdb") == {}
        assert conn.execute("MATCH (n) WHERE n:Test OR n:Run RETURN count(n) AS n").data()[0]["n"] == 0
    finally:
        conn.close()


def test_seed_defaults_to_refusing_a_partial_store(tmp_path, monkeypatch):
    monkeypatch.setattr(engines, "available", lambda e: e != "postgres")
    with pytest.raises(seed_mod.SeedIncomplete):
        seed_mod.seed(tmp_path / "q.rl")
    assert list(tmp_path.iterdir()) == []


def test_seed_cleans_temp_store_on_failure(tmp_path, monkeypatch):
    def boom(*_a, **_k):
        raise ValueError("matcher bug")

    monkeypatch.setattr(seed_mod, "seed_pair", boom)
    with pytest.raises(ValueError):
        seed_mod.seed(tmp_path / "q.rl", {"sqlite->duckdb": SQLITE})
    assert list(tmp_path.iterdir()) == []


def test_select_star_order_is_checked(store, capsys, tmp_path):
    from querymem_relate.convert import convert

    setup = "CREATE TABLE t(n INT, s TEXT); INSERT INTO t VALUES (1, 'a'), (2, 'b');"
    assert convert("SELECT * FROM t ORDER BY s", SQLITE, setup).order_keys == [1]
    (tmp_path / "o.sql").write_text(setup)
    code, out = run(capsys, "--store", str(store[0]), "check", "SELECT * FROM t ORDER BY s", "--setup", str(tmp_path / "o.sql"))
    assert (code, out["verdict"], out["verification"]["ordered"]) == (0, "safe", True)
    assert "order_checked" not in out["verification"]


def test_wide_exact_values_stay_distinct():
    assert not rows_match([(10**30 + 1,)], [(10**30,)], strict=True)
    assert not rows_match([(decimal.Decimal("1234567890123456789012345678.91"),)], [(decimal.Decimal("1234567890123456789012345678.9"),)])
    assert rows_match([(decimal.Decimal("1.500"),)], [(decimal.Decimal("1.5"),)])


def test_qualified_order_key_is_not_an_output_alias():
    import sqlglot

    from querymem_relate.convert import order_keys

    q = "SELECT a.name, b.k FROM a JOIN b ON a.k = b.k ORDER BY b.name"
    assert order_keys(sqlglot.parse_one(q, read="postgres")) == []  # unknown, so whole rows in sequence
    assert order_keys(sqlglot.parse_one("SELECT a.name FROM a ORDER BY a.name")) == [0]
    assert order_keys(sqlglot.parse_one("SELECT name FROM a ORDER BY name")) == [0]
    # Single table: a qualified key is that table's unqualified output column.
    assert order_keys(sqlglot.parse_one("SELECT name, x FROM a ORDER BY a.name")) == [0]
    assert order_keys(sqlglot.parse_one("SELECT name FROM a AS t ORDER BY t.name")) == [0]
    # An output alias that only shares the name is not the key.
    assert order_keys(sqlglot.parse_one("SELECT b.k AS name, b.name AS label FROM b ORDER BY b.name")) == [1]
    assert order_keys(sqlglot.parse_one("SELECT k AS name FROM b ORDER BY b.name")) == []


# SQLite returns 0 rows (LIKE keeps É and é apart). DuckDB's ILIKE folds them and returns 10.
FOLDED = "WITH RECURSIVE t(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM t WHERE x < 10) SELECT x FROM t WHERE 'É' LIKE 'é'"


def test_target_over_row_cap_is_a_mismatch(store, capsys, monkeypatch):
    monkeypatch.setattr(engines, "MAX_RESULT_ROWS", 5)
    code, out = run(capsys, "--store", str(store[0]), "check", FOLDED)
    assert (code, out["verdict"], out["verification"]["verdict"]) == (1, "mismatch", "MISMATCH")
    assert out["verification"]["source"] == [] and "row counts differ" in out["verification"]["note"]


def test_target_over_byte_cap_is_unverified(store, capsys, monkeypatch):
    monkeypatch.setattr(engines, "MAX_RESULT_BYTES", 100)
    code, out = run(capsys, "--store", str(store[0]), "check", FOLDED)
    assert (code, out["verdict"], out["verification"]["verdict"]) == (1, "unverified", "TARGET_ERROR")
    assert "limit" in out["verification"]["note"] and "fewer rows" in out["next"]


def test_dml_last_statement_is_unverified(store, capsys, tmp_path):
    (tmp_path / "t.sql").write_text("CREATE TABLE t(a INT); INSERT INTO t VALUES (1);")
    setup = ("--setup", str(tmp_path / "t.sql"))
    for sql in ("INSERT INTO t VALUES (2)", "UPDATE t SET a = 3", "DELETE FROM t"):
        code, out = run(capsys, "--store", str(store[0]), "check", sql, *setup)
        assert (code, out["verdict"]) == (1, "unverified"), sql
        assert "RETURNING" in out["verification"]["note"] and "SELECT" in out["next"]
    code, out = run(capsys, "--store", str(store[0]), "check", "INSERT INTO t VALUES (2) RETURNING a", *setup)
    assert (code, out["verdict"], out["verification"]["target"]) == (0, "safe", [[2]])
    code, out = run(capsys, "--store", str(store[0]), "check", "INSERT INTO t VALUES (2); SELECT a FROM t", *setup)
    assert (code, out["verdict"]) == (0, "safe")


def test_order_checks_keys_not_ties():
    src = [(0, 1), (0, 2), (1, 3)]
    assert rows_match(src, [(0, 2), (0, 1), (1, 3)], order_keys=[0])  # ties may come back in any order
    assert not rows_match(src, [(1, 3), (0, 1), (0, 2)], order_keys=[0])


def test_split_respects_literals_and_comments():
    sql = "INSERT INTO t VALUES ('x;y'); -- a;b\nSELECT 1;"
    assert engines.split(sql, "sqlite") == ["INSERT INTO t VALUES ('x;y')", "-- a;b\nSELECT 1"]


# ---- seed ---------------------------------------------------------------------------------------


def test_seed_verifies_sqlite_pair(store):
    report = store[1]["pairs"]["sqlite->duckdb"]
    assert report["rules"].pop("R-INT-DIV") == "redundant"  # sqlglot handles typed integer division itself
    assert set(report["rules"].values()) == {"trusted"}
    assert set(report["traps"].values()) == {"confirmed"}
    assert set(report["gates"].values()) == {"confirmed"}


def test_seed_rejects_wrong_and_unused_rules(tmp_path):
    div = SQLITE.rules[0].match
    wrong = Rule("R-WRONG", "a / b -> a * b", div, lambda n: exp.Mul(this=n.left.copy(), expression=n.right.copy()), [Test("SELECT 7/2")])
    no_op = Rule("R-NO-OP", "a / b -> a / b", div, lambda n: n.copy(), [Test("SELECT 7/2")])
    never = Rule("R-NEVER", "matches nothing", lambda n: False, lambda n: n, [Test("SELECT 7/2")])
    pairs = {"sqlite->duckdb": Pair("sqlite", "duckdb", [wrong, no_op, never], [], [])}
    report = seed_mod.seed(tmp_path / "bad.rl", pairs)["pairs"]["sqlite->duckdb"]
    assert report["rules"] == {"R-WRONG": "rejected", "R-NO-OP": "redundant", "R-NEVER": "rejected"}


def test_seed_rejects_a_rule_that_breaks_an_ignore_test(tmp_path):
    cast = next(r for r in SQLITE.rules if r.id == "R-CAST-TRUNC")
    fires = Rule("R-FIRES", cast.summary, cast.match, cast.rewrite, cast.tests, ignores=[Test("SELECT CAST(2.9 AS INTEGER)")])
    # The rule leaves this input alone, but it still differs: SQLite LIKE ignores ASCII case, DuckDB's does not.
    fails = Rule("R-FAILS", cast.summary, cast.match, cast.rewrite, cast.tests, ignores=[Test("SELECT 'A' LIKE 'a'")])
    control = Rule("R-CONTROL", cast.summary, cast.match, cast.rewrite, cast.tests, ignores=[Test("SELECT 2.9")])
    pairs = {"sqlite->duckdb": Pair("sqlite", "duckdb", [fires, fails, control], [], [])}
    report = seed_mod.seed(tmp_path / "i.rl", pairs)["pairs"]["sqlite->duckdb"]
    assert report["rules"] == {"R-FIRES": "rejected", "R-FAILS": "rejected", "R-CONTROL": "trusted"}


def test_seed_does_not_confirm_items_whose_matcher_never_fires(tmp_path):
    # The engines disagree on the trap test and DuckDB rejects the gate test, but nothing detects them.
    trap = Trap("T-NEVER", "never matches", lambda n: False, [Test("SELECT 'A' LIKE 'a'")])
    gate = Gate("G-NEVER", "never matches", "none", lambda n: False, [Test("SELECT length(randomblob(4))")])
    pairs = {"sqlite->duckdb": Pair("sqlite", "duckdb", [], [trap], [gate])}
    report = seed_mod.seed(tmp_path / "n.rl", pairs)["pairs"]["sqlite->duckdb"]
    assert (report["traps"], report["gates"]) == ({"T-NEVER": "unconfirmed"}, {"G-NEVER": "unconfirmed"})


def test_seed_refuses_to_drop_a_pair(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(engines, "available", lambda e: e != "postgres")
    code, out = run(capsys, "--store", str(tmp_path / "p.rl"), "seed")
    assert (code, out["error"]["code"]) == (2, "SEED_INCOMPLETE")
    assert not (tmp_path / "p.rl").exists()
    code, out = run(capsys, "--store", str(tmp_path / "p.rl"), "seed", "--allow-partial")
    assert code == 0 and "skipped" in out["pairs"]["postgres->duckdb"]


def test_committed_store_has_every_pair():
    conn = graph.connect(graph.DEFAULT_STORE, read_only=True)
    try:
        for p in PAIRS.values():
            assert graph.statuses(conn, p.source, p.target), f"{p.name} missing from {graph.DEFAULT_STORE}"
    finally:
        conn.close()


# ---- check --------------------------------------------------------------------------------------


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


def test_check_blocks_gate_on_ast_only(store, capsys):
    code, out = run(capsys, "--store", str(store[0]), "check", "SELECT length(randomblob(4))")
    assert (code, out["verdict"], out["gates"][0]["id"]) == (1, "block", "G-RANDOMBLOB")
    code, out = run(capsys, "--store", str(store[0]), "check", "SELECT 'randomblob(4)' AS s")
    assert (code, out["verdict"]) == (0, "safe")


def test_setup_with_semicolon_in_literal(store, capsys, tmp_path):
    (tmp_path / "s.sql").write_text("CREATE TABLE t(a TEXT); INSERT INTO t VALUES ('x;y');")
    code, out = run(capsys, "--store", str(store[0]), "check", "SELECT a FROM t", "--setup", str(tmp_path / "s.sql"))
    assert (code, out["verdict"], out["verification"]["source"]) == (0, "safe", [["x;y"]])


def test_source_error_is_unverified(store, capsys):
    code, out = run(capsys, "--store", str(store[0]), "check", "SELECT * FROM nope")
    assert (code, out["verdict"]) == (1, "unverified")
    assert "--setup" in out["verification"]["note"] and "--setup" in out["next"]
    code, out = run(capsys, "--store", str(store[0]), "check", "SELECT no_such_fn(1)")
    assert out["verdict"] == "unverified" and "runs on SQLite" in out["next"]
    code, out = run(capsys, "--store", str(store[0]), "check", "SELECT 7/2")
    assert out["next"] == cli.WHY_NEXT


def test_missing_setup_file_is_a_json_error(store, capsys):
    code, out = run(capsys, "--store", str(store[0]), "check", "SELECT 1", "--setup", "nope.sql")
    assert (code, out["error"]["code"]) == (2, "SETUP_NOT_FOUND")


def test_bad_setup_is_a_json_error(store, capsys, tmp_path):
    (tmp_path / "bad.sql").write_text("CREATE TABLE t(a INT); INSERT INTO nope VALUES (1);")
    code, out = run(capsys, "--store", str(store[0]), "check", "SELECT 1", "--setup", str(tmp_path / "bad.sql"))
    assert (code, out["error"]["code"]) == (2, "SETUP_ERROR")


def test_sqlite_cannot_attach_files(store, capsys, tmp_path):
    target = tmp_path / "side.db"
    run(capsys, "--store", str(store[0]), "check", f"ATTACH DATABASE '{target}' AS x")
    assert not target.exists()


def test_duckdb_cannot_read_files():
    with engines.executors("sqlite", "duckdb") as (_src, tgt):
        with pytest.raises(Exception, match="Permission"):
            tgt("SELECT * FROM read_csv('/etc/hosts')")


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


def test_check_reports_pair_missing_from_store(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(engines, "available", lambda e: e != "postgres")
    seed_mod.seed(tmp_path / "s.rl", allow_partial=True)
    monkeypatch.setattr(engines, "available", lambda e: True)
    code, out = run(capsys, "--store", str(tmp_path / "s.rl"), "check", "SELECT 1", "--from", "postgres")
    assert (code, out["error"]["code"]) == (2, "NO_PAIR_KNOWLEDGE")
    assert "git checkout" in out["error"]["fix"]


def test_engine_start_failure_is_a_json_error(capsys, monkeypatch):
    # Windows is refused before pgserver is imported, so this runs without the extra too. The
    # committed store has the postgres pair even when this run could not seed it.
    monkeypatch.setattr(engines, "available", lambda e: True)
    monkeypatch.setattr(engines, "_pg_admin_dsn", None)
    monkeypatch.setattr(engines.sys, "platform", "win32")
    code, out = run(capsys, "--store", str(graph.DEFAULT_STORE), "check", "SELECT 1", "--from", "postgres")
    assert (code, out["error"]["code"]) == (2, "ENGINE_START_FAILED")
    assert "127.0.0.1" in out["error"]["message"] and "WSL" in out["error"]["fix"]


def test_unexpected_engine_failure_is_a_json_error(store, capsys, monkeypatch):
    def boom(*_a, **_k):
        raise RuntimeError(f"driver bug in {Path.home()}/x")

    monkeypatch.setattr(cli, "differential_check", boom)
    code, out = run(capsys, "--store", str(store[0]), "check", "SELECT 1")
    assert (code, out["error"]["code"]) == (2, "ENGINE_ERROR")
    assert str(Path.home()) not in out["error"]["message"]


def test_ctrl_c_is_interrupted_not_unverified(store, capsys):
    slow = "WITH RECURSIVE r(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM r) SELECT count(*) FROM r"
    code, out = interrupted(capsys, "--store", str(store[0]), "check", slow)
    assert (code, out["error"]["code"]) == (130, "INTERRUPTED")


def test_ctrl_c_stops_a_duckdb_query():
    old = signal.getsignal(signal.SIGINT)
    engines.install_signal_handlers()
    timer = threading.Timer(0.5, os.kill, (os.getpid(), signal.SIGINT))
    try:
        with engines.executors("sqlite", "duckdb") as (_src, tgt):
            timer.start()
            with pytest.raises(KeyboardInterrupt):
                tgt("SELECT sum(a.range * b.range) FROM range(300000) a, range(300000) b")
    finally:
        timer.cancel()
        signal.signal(signal.SIGINT, old)


def test_postgres_round_matcher_ignores_a_domain():
    from querymem_relate.convert import convert

    # DuckDB has no CREATE DOMAIN, so `check` reports SETUP_ERROR. The matcher must not crash first.
    setup = "CREATE DOMAIN f8 AS float8; CREATE TABLE t(x f8); INSERT INTO t VALUES (2.5);"
    assert convert("SELECT round(x) FROM t", PAIRS["postgres->duckdb"], setup).rules == []


def test_windows_refuses_pgserver(monkeypatch):
    monkeypatch.setattr(engines, "_pg_admin_dsn", None)
    monkeypatch.setattr(engines.sys, "platform", "win32")
    with pytest.raises(engines.EngineError, match="trust auth"):
        engines._pg_admin()


# ---- postgres -----------------------------------------------------------------------------------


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
    assert (code, out["verdict"], out["verification"]["ordered"]) == (1, "mismatch", True)
    for ddl in ("CREATE TABLE x(id SERIAL)", "CREATE TABLE x(id BIGSERIAL)", "CREATE TABLE x(id INT GENERATED ALWAYS AS\n IDENTITY)"):
        code, out = run(capsys, "--store", s, "check", ddl, "--from", "postgres")
        assert (code, out["verdict"]) == (1, "block"), ddl


@needs_pg
def test_postgres_no_false_positives(store, capsys, tmp_path):
    s = str(store[0])
    # LIKE is case-sensitive in Postgres too, so the SQLite ILIKE rule must not apply.
    code, out = run(capsys, "--store", s, "check", "SELECT 'Abc' LIKE 'abc'", "--from", "postgres")
    assert (code, out["verdict"], out["rules"]) == (0, "safe", [])
    # A column named serial is not a SERIAL column.
    (tmp_path / "d.sql").write_text("CREATE TABLE devices(serial TEXT); INSERT INTO devices VALUES ('x');")
    code, out = run(capsys, "--store", s, "check", "SELECT serial FROM devices", "--from", "postgres", "--setup", str(tmp_path / "d.sql"))
    assert (code, out["verdict"]) == (0, "safe")
    # numeric avg() vs DuckDB double.
    (tmp_path / "a.sql").write_text("CREATE TABLE t(g INT, x INT); INSERT INTO t VALUES (1,1),(1,2),(1,2),(2,0);")
    code, out = run(capsys, "--store", s, "check", "SELECT g, avg(x) FROM t GROUP BY g", "--from", "postgres", "--setup", str(tmp_path / "a.sql"))
    assert (code, out["verdict"]) == (0, "safe")
    # numeric round() already rounds half away from zero, like DuckDB: no rewrite.
    code, out = run(capsys, "--store", s, "check", "SELECT round(2.5), round(-2.5)", "--from", "postgres")
    assert (code, out["verdict"], out["rules"]) == (0, "safe", [])
    (tmp_path / "i.sql").write_text("CREATE TABLE t(x INT); INSERT INTO t VALUES (2),(3);")
    code, out = run(capsys, "--store", s, "check", "SELECT round(avg(x)) FROM t", "--from", "postgres", "--setup", str(tmp_path / "i.sql"))
    assert (code, out["verdict"], out["rules"]) == (0, "safe", [])
    # Subquery and CTE columns that sqlglot types as DOUBLE are numeric in Postgres: no rewrite.
    code, out = run(capsys, "--store", s, "check", "SELECT round(a) FROM (SELECT avg(x) AS a FROM t) q", "--from", "postgres", "--setup", str(tmp_path / "i.sql"))
    assert (code, out["verdict"], out["rules"]) == (0, "safe", [])
    code, out = run(capsys, "--store", s, "check", "WITH c AS (SELECT 2.5 AS a) SELECT round(a) FROM c", "--from", "postgres")
    assert (code, out["verdict"], out["rules"]) == (0, "safe", [])
    # An unknown function is not a missing table.
    code, out = run(capsys, "--store", s, "check", "SELECT no_such_fn(1)", "--from", "postgres")
    assert out["verdict"] == "unverified" and "--setup" not in out["verification"]["note"]


@needs_pg
def test_postgres_nan_output_is_strict_json(store, capsys, tmp_path):
    (tmp_path / "n.sql").write_text("CREATE TABLE t(x DOUBLE PRECISION); INSERT INTO t VALUES ('NaN'), (2.5);")
    code, out = run(capsys, "--store", str(store[0]), "check", "SELECT round(x) FROM t", "--from", "postgres", "--setup", str(tmp_path / "n.sql"))
    assert (code, out["verdict"]) == (0, "rewrite")


@needs_pg
def test_postgres_jsonb_build_is_a_gate(store, capsys):
    code, out = run(capsys, "--store", str(store[0]), "check", "SELECT jsonb_build_object('a', 1, 'a', 2)->>'a'", "--from", "postgres")
    assert (code, out["verdict"], [g["id"] for g in out["gates"]]) == (1, "block", ["PG-G-JSONB-BUILD"])


@needs_pg
def test_postgres_strict_nested_and_temporal_types():
    from querymem_relate.differential import differential_check

    u = "'a0eebc99-9c0b-4ef8-bb6d-6bb9bd380a11'"
    pg = f"SELECT ARRAY[1, 2], '1 day'::interval, TIME '12:00', {u}::uuid"
    with engines.executors("postgres", "duckdb") as (src, tgt):
        same = f"SELECT [1, 2], INTERVAL '1 day', TIME '12:00', {u}::UUID"
        assert differential_check(src, tgt, pg, same, strict=True).verdict == "PASS"
        for text in (f"SELECT '[1,2]', INTERVAL '1 day', TIME '12:00', {u}::UUID", f"SELECT [1, 2], INTERVAL '1 day', '12:00:00', {u}"):
            assert differential_check(src, tgt, pg, text, strict=True).verdict == "MISMATCH", text
        # Known limit: both drivers load an interval as a timedelta, which counts a month as 30 days.
        assert differential_check(src, tgt, "SELECT '1 month'::interval", "SELECT INTERVAL '30 days'", strict=True).verdict == "PASS"


@needs_pg
def test_postgres_strict_types_and_json_null(store, capsys):
    s = str(store[0])
    code, out = run(capsys, "--store", s, "check", "SELECT 'null'::jsonb, '\"a\"'::jsonb, true", "--from", "postgres")
    assert (code, out["verdict"]) == (0, "safe")
    with engines.executors("postgres", "duckdb") as (src, tgt):
        from querymem_relate.differential import differential_check

        d = differential_check(src, tgt, "SELECT 1 > 0, DATE '2024-01-01'", "SELECT 1, TIMESTAMP '2024-01-01'", strict=True)
        assert d.verdict == "MISMATCH"


@needs_pg
def test_postgres_collation_trap_covers_greatest(store, capsys, tmp_path):
    (tmp_path / "g.sql").write_text("CREATE TABLE t(s TEXT); INSERT INTO t VALUES ('a'),('B');")
    _code, out = run(capsys, "--store", str(store[0]), "check", "SELECT greatest(s, 'b') FROM t", "--from", "postgres", "--setup", str(tmp_path / "g.sql"))
    assert [t["id"] for t in out["traps"]] == ["PG-T-COLLATION"]


@needs_pg
def test_seed_maps_target_setup_failure():
    from querymem_relate.knowledge import PAIRS as P

    d = seed_mod._diff(P["postgres->duckdb"], Test("SELECT id FROM s", "CREATE TABLE s(id SERIAL); INSERT INTO s DEFAULT VALUES;"), "SELECT id FROM s")
    assert d.verdict == "TARGET_ERROR"


@needs_pg
def test_postgres_gate_in_setup_blocks(store, capsys, tmp_path):
    (tmp_path / "s.sql").write_text("CREATE TABLE s(id SERIAL, n TEXT); INSERT INTO s(n) VALUES ('x');")
    code, out = run(capsys, "--store", str(store[0]), "check", "SELECT id, n FROM s", "--from", "postgres", "--setup", str(tmp_path / "s.sql"))
    assert (code, out["verdict"], [g["id"] for g in out["gates"]]) == (1, "block", ["PG-G-SERIAL"])


@needs_pg
def test_postgres_open_or_aborted_transaction(store, capsys):
    code, out = run(capsys, "--store", str(store[0]), "check", "BEGIN; SELECT 1/0", "--from", "postgres")
    assert (code, out["verdict"]) == (1, "unverified")
    code, out = run(capsys, "--store", str(store[0]), "check", "BEGIN; CREATE TABLE leak(a int); SELECT 1", "--from", "postgres")
    assert out["verdict"] == "safe"
    with engines.executors("postgres", "duckdb") as (src, _tgt):
        assert src("SELECT count(*) FROM pg_namespace WHERE nspname LIKE 'qm\\_%' AND nspname <> current_schema()") == [(0,)]


@needs_pg
def test_postgres_role_per_check(tmp_path):
    with engines.executors("postgres", "duckdb", "CREATE TABLE secret(a INT); INSERT INTO secret VALUES (1);") as (a, _):
        role, schema = a("SELECT current_user, current_schema()")[0]
        a("ALTER ROLE current_user SET work_mem = '77MB'")
        a("ALTER ROLE current_user PASSWORD 'leaked'")
        a("SELECT lo_create(0)")
        with engines.executors("postgres", "duckdb") as (b, _):
            assert b("SELECT current_user")[0][0] != role
            with pytest.raises(Exception, match="permission denied"):
                b(f"SELECT * FROM {schema}.secret")  # a check running at the same time
    with engines.executors("postgres", "duckdb") as (c, _):
        assert c("SHOW work_mem") != [("77MB",)]
        assert c(f"SELECT count(*) FROM pg_roles WHERE rolname = '{role}'") == [(0,)]
        assert c("SELECT count(*) FROM pg_largeobject_metadata") == [(0,)]


@needs_pg
def test_postgres_streams_rows_under_the_cap(monkeypatch):
    import time

    monkeypatch.setattr(engines, "MAX_RESULT_ROWS", 10)
    with engines.executors("postgres", "duckdb") as (src, _tgt):
        start = time.monotonic()
        with pytest.raises(engines.RowLimit):
            src("SELECT generate_series(1, 50000000)")  # buffered whole, this takes many seconds
        assert time.monotonic() - start < 3
        # Statements without rows stream too.
        assert src("CREATE TABLE t(a INT); INSERT INTO t VALUES (1); INSERT INTO t VALUES (2) RETURNING a") == [(2,)]
        assert src("UPDATE t SET a = 3") == []


@needs_pg
def test_postgres_ctrl_c_is_interrupted(store, capsys):
    code, out = interrupted(capsys, "--store", str(store[0]), "check", "SELECT pg_sleep(5)", "--from", "postgres")
    assert (code, out["error"]["code"]) == (130, "INTERRUPTED")


@needs_pg
def test_postgres_cannot_create_schemas():
    with engines.executors("postgres", "duckdb") as (src, _tgt):
        with pytest.raises(Exception, match="permission denied"):
            src("CREATE SCHEMA leftover")


@needs_pg
def test_postgres_timeout_cannot_be_turned_off(monkeypatch):
    monkeypatch.setattr(engines, "STATEMENT_TIMEOUT_S", 1.0)
    with engines.executors("postgres", "duckdb") as (src, _tgt):
        with pytest.raises(engines.StatementTimeout):
            src("SET statement_timeout = 0; SELECT pg_sleep(5)")


@needs_pg
def test_postgres_ddl_traps_fire_from_setup(store, capsys, tmp_path):
    (tmp_path / "p.sql").write_text("CREATE TABLE p(price NUMERIC); INSERT INTO p VALUES (1.23456);")
    code, out = run(capsys, "--store", str(store[0]), "check", "SELECT price FROM p", "--from", "postgres", "--setup", str(tmp_path / "p.sql"))
    assert (code, out["verdict"], [t["id"] for t in out["traps"]]) == (1, "mismatch", ["PG-T-NUMERIC-SCALE"])


@needs_pg
def test_postgres_runs_as_non_superuser(tmp_path):
    marker = tmp_path / "pwned"
    with engines.executors("postgres", "duckdb") as (src, _tgt):
        assert src("SELECT rolsuper FROM pg_roles WHERE rolname = current_user") == [(False,)]
        with pytest.raises(Exception, match="pg_execute_server_program"):
            src(f"COPY (SELECT 1) TO PROGRAM 'touch {marker}'")
        with pytest.raises(Exception, match="permission denied"):
            src("SELECT pg_read_file('/etc/hosts')")
    assert not marker.exists()


@needs_pg
def test_postgres_schema_dropped_after_check():
    with engines.executors("postgres", "duckdb", "CREATE TABLE t(a INT); INSERT INTO t VALUES (1);") as (src, _tgt):
        schema = src("SELECT current_schema()")[0][0]
        assert src("SELECT count(*) FROM t") == [(1,)]
    with engines.executors("postgres", "duckdb") as (src, _tgt):
        assert src(f"SELECT count(*) FROM pg_namespace WHERE nspname = '{schema}'") == [(0,)]


@needs_pg
def test_pgserver_refuses_root(monkeypatch):
    monkeypatch.setattr(engines, "_pg_admin_dsn", None)
    monkeypatch.setattr(engines.os, "geteuid", lambda: 0, raising=False)
    with pytest.raises(engines.EngineError, match="root"):
        engines._pg_admin()


@needs_pg
def test_seed_keeps_store_when_an_engine_fails(tmp_path, capsys, monkeypatch):
    store = tmp_path / "keep.rl"
    seed_mod.seed(store, {"sqlite->duckdb": SQLITE})
    before = store.read_bytes()
    monkeypatch.setattr(engines, "_pg_admin_dsn", None)
    monkeypatch.setattr(engines.os, "geteuid", lambda: 0, raising=False)  # pgserver refuses to start
    code, out = run(capsys, "--store", str(store), "seed")
    assert (code, out["error"]["code"]) == (2, "SEED_INCOMPLETE")
    assert store.read_bytes() == before


# ---- workload (LLD-03) ---------------------------------------------------------------------------


def test_parse_queries_reads_names_intents_and_sql():
    from querymem_relate.workload import parse_queries

    qs = parse_queries("-- name: a\n-- intent: first\nSELECT 1;\n\n-- name: b\n-- intent: second\nSELECT\n  2;\n")
    assert [(q.name, q.intent, q.sql) for q in qs] == [("a", "first", "SELECT 1"), ("b", "second", "SELECT\n  2")]


def test_bucket_rules():
    from querymem_relate.differential import DiffResult
    from querymem_relate.workload import bucket

    P, M, T, S = (DiffResult(v) for v in ("PASS", "MISMATCH", "TARGET_ERROR", "SOURCE_ERROR"))
    assert bucket(P, P, [], [], []) == "correct"
    assert bucket(P, M, ["R"], [], []) == "broken_by_querymem"
    assert bucket(M, P, ["R"], [], []) == "silent_drift_fixed_by_rule"
    assert bucket(M, P, [], [], []) == "silent_drift_fixed_by_types"
    assert bucket(M, M, [], ["T"], []) == "silent_drift_explained"
    assert bucket(M, M, [], [], []) == "silent_drift_unexplained"
    assert bucket(T, M, [], [], ["G"]) == "loud_failure_explained"
    # A trap predicts different rows. It does not explain a query DuckDB rejects (LLD-03, LLD-08).
    assert bucket(T, T, [], ["T"], []) == "loud_failure_unexplained"
    assert bucket(T, M, [], ["T"], []) == "loud_failure_explained"  # it runs now, and the trap predicts the rows
    assert bucket(S, S, [], [], []) == "invalid_query"


def test_eval_on_a_small_workload(store, capsys, tmp_path):
    w = tmp_path / "mini"
    copy_mini(w)
    code, out = run(capsys, "--store", str(store[0]), "eval", str(w))
    assert code == 0
    t = out["totals"]
    assert (t["correct"], t["silent_drift_fixed_by_types"], t["silent_drift_fixed_by_rule"], t["invalid_query"]) == (1, 1, 1, 1)
    report = json.loads(Path(out["report"]).read_text())
    assert {q["name"]: q["bucket"] for q in report["queries"]}["names_a_ci"] == "silent_drift_fixed_by_rule"


def test_workload_fixture_is_named_after_its_directory(store, capsys, tmp_path):
    import gzip
    import shutil

    from querymem_relate import workload

    s = tmp_path / "z.rl"  # a copy, so the shared store records no extra workload
    shutil.copy(store[0], s)
    # A gzipped fixture named after the directory loads like a plain one, and audit finds it too.
    w = copy_mini(tmp_path / "zipped")
    plain = w / "zipped.sqlite.sql"
    (w / "zipped.sqlite.sql.gz").write_bytes(gzip.compress(plain.read_bytes()))
    text = plain.read_text()
    plain.unlink()
    assert workload.read_fixture(w, "sqlite") == text
    code, out = run(capsys, "--store", str(s), "eval", str(w))
    assert code == 0 and out["totals"]["silent_drift_fixed_by_rule"] == 1
    run(capsys, "--store", str(s), "counterexample", "R-LIKE-ILIKE", "SELECT 'É' LIKE 'é'")
    code, out = run(capsys, "--store", str(s), "audit", "R-LIKE-ILIKE")
    assert out["status"] == "quarantined" and "zipped" in {r["workload"] for r in out["rechecked"]}

    # A fixture named after another workload is not picked up, and the error names the expected file.
    other = copy_mini(tmp_path / "other")
    (other / "other.sqlite.sql").rename(other / "chinook.sqlite.sql")
    with pytest.raises(FileNotFoundError, match="other.sqlite.sql"):
        workload.fixture(other, "sqlite")
    code, out = run(capsys, "--store", str(s), "eval", str(other))
    assert (code, out["error"]["code"]) == (2, "NO_WORKLOAD")


@needs_pg
def test_postgres_intervals_compare_like_duckdb():
    with engines.executors("postgres", "duckdb") as (src, tgt):
        q = "SELECT age(DATE '2026-01-01', DATE '1962-02-18'), interval '-1 day 02:03:04.5'"
        assert src(q) == tgt(q)
        # The session's interval style is untouched, so interval::text in checked SQL is unchanged.
        assert src("SELECT CAST(INTERVAL '2 days' AS TEXT)") == [("2 days",)]


# ---- conversion memory and quarantine (LLD-04) ---------------------------------------------------


@pytest.fixture
def memory_store(store, tmp_path, capsys):
    """A writable copy of the seeded store with the mini workload's conversions recorded."""
    import shutil

    path = tmp_path / "m.rl"
    shutil.copy(store[0], path)
    w = tmp_path / "mini"
    copy_mini(w)
    run(capsys, "--store", str(path), "eval", str(w))
    return path


def test_eval_records_conversions(memory_store):
    conn = graph.connect(memory_store, read_only=True)
    try:
        n = conn.execute("MATCH (c:Conversion {status: 'current'})-[:CONVERTS]->(:Query)<-[:HAS]-(:Workload {id: 'mini'}) RETURN count(c) AS n").data()
        used = conn.execute("MATCH (c:Conversion {status: 'current'})-[:USED]->(r:Rule) RETURN r.id AS r").data()
    finally:
        conn.close()
    assert n[0]["n"] == 4
    assert [u["r"] for u in used] == ["R-LIKE-ILIKE"]


def test_audit_passing_rule_changes_nothing(memory_store, capsys):
    code, out = run(capsys, "--store", str(memory_store), "audit", "R-CAST-TRUNC")
    assert (code, out["status"], out["failures"], out["rechecked"]) == (0, "trusted", [], [])


def test_counterexample_audit_impact(memory_store, capsys):
    s = str(memory_store)
    code, out = run(capsys, "--store", s, "counterexample", "R-LIKE-ILIKE", "SELECT 'É' LIKE 'é'")
    assert code == 0 and out["test"] == "R-LIKE-ILIKE#counterexample0"
    code, out = run(capsys, "--store", s, "impact", "R-LIKE-ILIKE")
    assert out["status"] == "trusted"  # a counterexample alone does not change the status

    code, out = run(capsys, "--store", s, "audit", "R-LIKE-ILIKE")
    assert (code, out["status"]) == (1, "quarantined")
    assert [f["test"] for f in out["failures"]] == ["R-LIKE-ILIKE#counterexample0"]
    assert out["rechecked"] == [{"workload": "mini", "query": "names_a_ci", "before": "PASS", "after": "MISMATCH"}]

    code, out = run(capsys, "--store", s, "impact", "R-LIKE-ILIKE")
    assert (out["status"], out["conversions"], out["changed_after_recheck"]) == ("quarantined", 1, 1)
    assert out["affected"][0]["query"] == "names_a_ci"

    # A quarantined rule is no longer applied.
    code, out = run(capsys, "--store", s, "check", "SELECT 'Abc' LIKE 'abc'")
    assert out["rules"] == [] and out["verdict"] == "mismatch"


def test_memory_commands_reject_unknown_rules(store, capsys):
    for cmd in (["audit", "R-NOPE"], ["impact", "R-NOPE"], ["counterexample", "R-NOPE", "SELECT 1"]):
        code, out = run(capsys, "--store", str(store[0]), *cmd)
        assert (code, out["error"]["code"]) == (2, "UNKNOWN_ID")


def test_committed_store_has_workload_conversions():
    conn = graph.connect(graph.DEFAULT_STORE, read_only=True)
    try:
        rows = conn.execute("MATCH (c:Conversion {status: 'current'}) RETURN c.pair AS pair, count(c) AS n ORDER BY pair").data()
    finally:
        conn.close()
    assert {r["pair"]: r["n"] for r in rows} == {"postgres->duckdb": 30, "sqlite->duckdb": 30}


def test_audit_works_from_any_directory(memory_store, capsys, monkeypatch, tmp_path):
    other = tmp_path / "elsewhere"
    other.mkdir()
    monkeypatch.chdir(other)
    s = str(memory_store)
    run(capsys, "--store", s, "counterexample", "R-LIKE-ILIKE", "SELECT 'É' LIKE 'é'")
    code, out = run(capsys, "--store", s, "audit", "R-LIKE-ILIKE")
    assert (code, out["status"], len(out["rechecked"])) == (1, "quarantined", 1)


def test_eval_rerun_keeps_the_blast_radius(memory_store, capsys, tmp_path):
    s = str(memory_store)
    run(capsys, "--store", s, "counterexample", "R-LIKE-ILIKE", "SELECT 'É' LIKE 'é'")
    run(capsys, "--store", s, "audit", "R-LIKE-ILIKE")
    run(capsys, "--store", s, "eval", str(tmp_path / "mini"))
    _code, out = run(capsys, "--store", s, "impact", "R-LIKE-ILIKE")
    assert (out["conversions"], out["changed_after_recheck"]) == (1, 1)
    assert out["affected"][0]["after"] == "MISMATCH"


def test_committed_store_paths_are_repo_relative():
    conn = graph.connect(graph.DEFAULT_STORE, read_only=True)
    try:
        paths = [r["p"] for r in conn.execute("MATCH (w:Workload) RETURN w.path AS p").data()]
    finally:
        conn.close()
    assert paths == ["workload/chinook"]


# ---- template rules and replacement (LLD-05) ------------------------------------------------------

UPPER = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
FOLD = f"translate({{x}}, '{UPPER}', '{UPPER.lower()}') LIKE translate({{p}}, '{UPPER}', '{UPPER.lower()}')"


def test_template_matching():
    import sqlglot

    from querymem_relate.knowledge.template import match, parse_template

    t = parse_template("{x} = {x}", "sqlite")
    assert match(sqlglot.parse_one("a = a"), t) is not None
    assert match(sqlglot.parse_one("a = b"), t) is None  # a repeated placeholder must bind equal expressions
    like = parse_template("{x} LIKE {p}", "sqlite")
    assert match(sqlglot.parse_one("a ILIKE b"), like) is None  # a different operator
    assert match(sqlglot.parse_one("a NOT LIKE b"), like) is not None  # the NOT form is covered


def test_template_rewrite_keeps_negation():
    from querymem_relate.convert import convert
    from querymem_relate.knowledge.template import template_rule

    r = template_rule("R-T", "t", "{x} LIKE {p}", FOLD, "sqlite", "duckdb", [])
    out = convert("SELECT 'Abc' NOT LIKE 'x%'", SQLITE, rules=[r]).target_sql
    assert out.startswith("SELECT (NOT (TRANSLATE(")


def test_template_errors():
    from querymem_relate.knowledge.template import TemplateError, template_rule

    with pytest.raises(TemplateError, match="does not bind"):
        template_rule("R-T", "t", "{x} LIKE {p}", "{q}", "sqlite", "duckdb", [])


def test_replacement_rule_restores_the_blast_radius(memory_store, capsys):
    s = str(memory_store)
    run(capsys, "--store", s, "counterexample", "R-LIKE-ILIKE", "SELECT 'É' LIKE 'é'")
    run(capsys, "--store", s, "audit", "R-LIKE-ILIKE")
    code, out = run(capsys, "--store", s, "propose-rule", "R-FOLD", "--replaces", "R-LIKE-ILIKE", "--match", "{x} LIKE {p}", "--rewrite", FOLD)
    assert (code, out["status"], out["failures"]) == (0, "trusted", [])
    assert out["rechecked"] == [{"workload": "mini", "query": "names_a_ci", "before": "MISMATCH", "after": "PASS"}]
    _code, out = run(capsys, "--store", s, "impact", "R-LIKE-ILIKE")
    # Earlier evals of the same workload may add PASS entries in front; the tail is this story.
    assert out["affected"][0]["history"][-3:] == ["PASS", "MISMATCH", "PASS"]
    _code, out = run(capsys, "--store", s, "check", "SELECT 'É' LIKE 'é'")
    assert ([r["id"] for r in out["rules"]], out["verification"]["verdict"]) == (["R-FOLD"], "PASS")
    conn = graph.connect(memory_store, read_only=True)
    try:
        assert conn.execute("MATCH (:Rule {id: 'R-LIKE-ILIKE'})-[:DEPRECATED_BY]->(n:Rule) RETURN n.id AS n").data() == [{"n": "R-FOLD"}]
    finally:
        conn.close()


def test_wrong_proposal_is_rejected_and_not_applied(memory_store, capsys):
    s = str(memory_store)
    # Plain ILIKE fails the counterexample, so it cannot replace the rule.
    run(capsys, "--store", s, "counterexample", "R-LIKE-ILIKE", "SELECT 'É' LIKE 'é'")
    code, out = run(capsys, "--store", s, "propose-rule", "R-BAD", "--replaces", "R-LIKE-ILIKE", "--match", "{x} LIKE {p}", "--rewrite", "{x} ILIKE {p}")
    assert (code, out["status"], out["rechecked"]) == (1, "rejected", [])
    _code, out = run(capsys, "--store", s, "check", "SELECT 'Abc' LIKE 'abc'")
    assert "R-BAD" not in [r["id"] for r in out["rules"]]


def test_proposal_errors(memory_store, capsys):
    s = str(memory_store)
    code, out = run(capsys, "--store", s, "propose-rule", "R-LIKE-ILIKE", "--match", "{x}", "--rewrite", "{x}", "--test", "SELECT 1")
    assert (code, out["error"]["code"]) == (2, "BAD_PROPOSAL")  # the id exists
    code, out = run(capsys, "--store", s, "propose-rule", "R-NEW", "--match", "{x} LIKE {p}", "--rewrite", "{q}", "--test", "SELECT 1")
    assert (code, out["error"]["code"]) == (2, "BAD_TEMPLATE")


def test_eval_on_another_store_does_not_touch_the_workload_report(store, capsys, tmp_path):
    w = tmp_path / "mini2"
    copy_mini(w)
    code, out = run(capsys, "--store", str(store[0]), "eval", str(w))
    assert code == 0
    assert not (w / "report.sqlite.json").exists()
    assert Path(out["report"]).parent == Path(store[0]).resolve().parent



def test_template_review_fixes():
    import sqlglot

    from querymem_relate.convert import convert
    from querymem_relate.knowledge.template import match, parse_template, template_rule

    # A NOT-form template matches only NOT forms.
    neg = parse_template("{x} NOT LIKE {p}", "sqlite")
    assert match(sqlglot.parse_one("a LIKE b"), neg) is None
    assert match(sqlglot.parse_one("a NOT LIKE b"), neg) is not None
    # NOT LIKE ... ESCAPE is left alone instead of producing SQL DuckDB cannot parse.
    fold = template_rule("R-T", "t", "{x} LIKE {p}", FOLD, "sqlite", "duckdb", [])
    out = convert("SELECT 'ax' NOT LIKE 'A!%' ESCAPE '!'", SQLITE, rules=[fold])
    assert out.rules == []
    # Substitution keeps precedence.
    in_or = template_rule("R-IN", "t", "{x} IN ({a}, {b})", "{x} = {a} OR {x} = {b}", "sqlite", "duckdb", [])
    with engines.executors("sqlite", "duckdb") as (src, tgt):
        for q in ("SELECT 2 NOT IN (1, 2)", "SELECT 0 AND 2 IN (1, 2)"):
            assert rows_match(src(q), tgt(convert(q, SQLITE, rules=[in_or]).target_sql)), q
        sq = template_rule("R-SQ", "t", "abs({x})", "{x} * {x}", "sqlite", "duckdb", [])
        assert tgt(convert("SELECT abs(1 + 2)", SQLITE, rules=[sq]).target_sql) == [(9,)]


def test_replacement_deprecates_the_old_rule_without_an_audit(memory_store, capsys):
    s = str(memory_store)
    run(capsys, "--store", s, "counterexample", "R-LIKE-ILIKE", "SELECT 'É' LIKE 'é'")
    code, out = run(capsys, "--store", s, "propose-rule", "R-FOLD", "--replaces", "R-LIKE-ILIKE", "--match", "{x} LIKE {p}", "--rewrite", FOLD)
    assert (code, out["status"]) == (0, "trusted")
    _code, out = run(capsys, "--store", s, "check", "SELECT 'É' LIKE 'é'")
    assert ([r["id"] for r in out["rules"]], out["verification"]["verdict"]) == (["R-FOLD"], "PASS")


def test_chained_replacement_and_impact_of_a_proposed_rule(memory_store, capsys):
    s = str(memory_store)
    run(capsys, "--store", s, "counterexample", "R-LIKE-ILIKE", "SELECT 'É' LIKE 'é'")
    run(capsys, "--store", s, "audit", "R-LIKE-ILIKE")
    run(capsys, "--store", s, "propose-rule", "R-FOLD", "--replaces", "R-LIKE-ILIKE", "--match", "{x} LIKE {p}", "--rewrite", FOLD)
    _code, out = run(capsys, "--store", s, "impact", "R-FOLD")
    # Used only by re-checks, still found: one chain per query, each ending in PASS. The shared test
    # store may hold other workloads that used the rule too.
    chains = {(x["workload"], x["query"]): x["history"] for x in out["affected"]}
    assert ("mini", "names_a_ci") in chains and all(h[-1] == "PASS" for h in chains.values())
    code, out = run(capsys, "--store", s, "propose-rule", "R-FOLD2", "--replaces", "R-FOLD", "--match", "{x} LIKE {p}", "--rewrite", FOLD + " AND TRUE")
    assert (code, out["status"], len(out["rechecked"])) == (0, "trusted", len(chains))


# ---- demo and MCP (LLD-06) -----------------------------------------------------------------------


def test_demo_runs_the_arc_and_leaves_the_store_alone(capsys):
    before = graph.DEFAULT_STORE.read_bytes()
    code = cli.main(["demo"])
    out = capsys.readouterr().out
    assert code == 0
    assert "audit -> quarantined" in out and "PASS -> MISMATCH -> PASS" in out
    assert graph.DEFAULT_STORE.read_bytes() == before


def test_mcp_tools_return_the_cli_json():
    pytest.importorskip("mcp")
    import asyncio

    from querymem_relate import mcp_server

    server = mcp_server.build(str(graph.DEFAULT_STORE))

    async def call(name, args):
        r = await server.call_tool(name, args)
        return json.loads(r.content[0].text)

    tools = asyncio.run(server.list_tools())
    assert sorted(t.name for t in tools) == ["check", "impact", "results", "why"]
    via_mcp = asyncio.run(call("check", {"sql": "SELECT 7/2, CAST(3.9 AS INTEGER)"}))
    code, via_cli = cli.call(["check", "SELECT 7/2, CAST(3.9 AS INTEGER)"])
    assert via_mcp.pop("exit_code") == code and via_mcp == via_cli
    assert asyncio.run(call("why", {"id": "R-LIKE-ILIKE"}))["status"] == "trusted"
    assert set(asyncio.run(call("results", {}))) == {"sqlite->duckdb", "postgres->duckdb"}



def test_export_web_has_three_real_states(tmp_path):
    from querymem_relate import export

    before = graph.DEFAULT_STORE.read_bytes()
    counts = export.write(tmp_path / "graph.json", graph.DEFAULT_STORE)
    assert graph.DEFAULT_STORE.read_bytes() == before
    assert list(counts) == ["committed", "after_audit", "after_replacement"]
    assert counts["committed"]["nodes"] < counts["after_audit"]["nodes"] < counts["after_replacement"]["nodes"]
    data = json.loads((tmp_path / "graph.json").read_text())
    statuses = {r["id"]: r["status"] for r in data["snapshots"]["after_replacement"]["nodes"]["Rule"]}
    assert (statuses["R-LIKE-ILIKE"], statuses["R-LIKE-ASCII-FOLD"]) == ("deprecated", "trusted")


# ---- learned traps (LLD-05 part 2) --------------------------------------------------------------

MOD_REPRO = "SELECT 10 % 3.5, -7.5 % 2"
MOD_SUMMARY = "SQLite % casts both operands to integers; DuckDB keeps the fraction."


@pytest.fixture
def learn_store(store, tmp_path, capsys):
    """A seeded store copy with the mini workload plus one query no seed trap explains."""
    import shutil

    path = tmp_path / "l.rl"
    shutil.copy(store[0], path)
    w = copy_mini(tmp_path / "mini")
    with open(w / "queries.sqlite.sql", "a") as f:
        f.write("\n-- name: mod_frac\n-- intent: remainder of a fraction\nSELECT Milliseconds % 2.5 FROM Track ORDER BY TrackId;\n")
    code, out = run(capsys, "--store", str(path), "eval", str(w))
    assert out["totals"]["silent_drift_unexplained"] == 1
    return path, w


def test_learn_rejects_a_wrong_matcher_or_no_difference(learn_store, capsys):
    s = str(learn_store[0])
    code, out = run(capsys, "--store", s, "learn", "T-X1", "--matcher", "func:HEX", "--repro", MOD_REPRO, "--summary", "x")
    assert out["status"] == "unconfirmed" and "the matcher does not fire on the repro" in out["reasons"]
    code, out = run(capsys, "--store", s, "learn", "T-X2", "--matcher", "node:Mod", "--repro", "SELECT 10 % 3", "--summary", "x")
    assert out["status"] == "unconfirmed" and out["runs"] == ["PASS", "PASS"]
    code, out = run(capsys, "--store", s, "learn", "T-X3", "--matcher", "node:NoSuchNode", "--repro", MOD_REPRO, "--summary", "x")
    assert code != 0 and out["error"]["code"] == "BAD_MATCHER"


def test_learned_trap_explains_the_query_on_rerun(learn_store, capsys):
    s, w = str(learn_store[0]), learn_store[1]
    code, out = run(capsys, "--store", s, "learn", "T-MOD-FRACTION", "--matcher", "node:Mod", "--repro", MOD_REPRO,
                    "--summary", MOD_SUMMARY, "--query", "mini:sqlite->duckdb:mod_frac")
    assert (out["status"], out["runs"]) == ("confirmed", ["MISMATCH", "MISMATCH"]) and out["learned_from"]
    conn = graph.connect(learn_store[0], read_only=True)
    try:
        lf = conn.execute("MATCH (:Trap {id: 'T-MOD-FRACTION'})-[:LEARNED_FROM]->(c:Conversion) RETURN count(c) AS n").data()
    finally:
        conn.close()
    assert lf[0]["n"] == 1
    code, out = run(capsys, "--store", s, "check", "SELECT 10 % 3.5")
    assert "T-MOD-FRACTION" in json.dumps(out)
    code, out = run(capsys, "--store", s, "eval", str(w))
    assert out["totals"]["silent_drift_unexplained"] == 0 and out["totals"]["silent_drift_explained"] >= 1


def test_mcp_write_tools_teach_the_memory(learn_store, capsys):
    pytest.importorskip("mcp")
    import asyncio

    from querymem_relate import mcp_server

    assert "learn" not in {t.name for t in asyncio.run(mcp_server.build(str(learn_store[0])).list_tools())}
    server = mcp_server.build(str(learn_store[0]), write=True)

    async def call(name, args):
        r = await server.call_tool(name, args)
        return json.loads(r.content[0].text)

    out = asyncio.run(call("learn", {"trap": "T-MOD-FRACTION", "matcher": "node:Mod", "repro": MOD_REPRO,
                                     "summary": MOD_SUMMARY, "query": "mini:sqlite->duckdb:mod_frac"}))
    assert out["status"] == "confirmed" and out["learned_from"]
    assert asyncio.run(call("counterexample", {"rule": "R-LIKE-ILIKE", "sql": "SELECT 'É' LIKE 'é'"}))["exit_code"] == 0
    assert asyncio.run(call("audit", {"rule": "R-LIKE-ILIKE"}))["status"] == "quarantined"
    up = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    fold = lambda v: f"translate({v}, '{up}', '{up.lower()}')"  # noqa: E731
    out = asyncio.run(call("propose_rule", {"rule": "R-LIKE-ASCII-FOLD", "match": "{x} LIKE {p}",
                                            "rewrite": f"{fold('{x}')} LIKE {fold('{p}')}", "replaces": "R-LIKE-ILIKE"}))
    assert out["status"] == "trusted"


def test_mcp_write_refuses_the_committed_store(capsys):
    code, out = run(capsys, "mcp", "--write")
    assert code != 0 and out["error"]["code"] == "COMMITTED_STORE"


# ---- held-out fixes (LLD-08) --------------------------------------------------------------------

from querymem_relate.convert import convert  # noqa: E402


def test_rules_see_rewritten_and_typed_operands():
    # R-CAST-TRUNC must apply after R-JULIANDAY rewrites its operand (Sakila customer_rental_span).
    c = convert("SELECT CAST(julianday('2024-01-02 18:00:00') - julianday('2024-01-01') AS INTEGER)", SQLITE)
    assert c.rules == ["R-JULIANDAY", "R-CAST-TRUNC"]
    with engines.executors("sqlite", "duckdb") as (src, tgt):
        assert src("SELECT CAST(julianday('2024-01-02 18:00:00') - julianday('2024-01-01') AS INTEGER)") == tgt(c.target_sql) == [(1,)]


def test_group_by_pk_wraps_only_determined_columns():
    setup = "CREATE TABLE c(id INTEGER PRIMARY KEY, name TEXT, grp INT);"
    c = convert("SELECT c.id, c.name, COUNT(*) FROM c GROUP BY c.id", SQLITE, setup)
    assert "R-GROUP-BY-PK" in c.rules and "ANY_VALUE(c.name)" in c.target_sql
    # SQLite picks the bare column from the MAX row here, which any_value() would not keep.
    c = convert("SELECT c.grp, c.name, MAX(c.id) FROM c GROUP BY c.grp", SQLITE, setup)
    assert "R-GROUP-BY-PK" not in c.rules


def test_primary_keys_from_alter_table():
    pg = PAIRS["postgres->duckdb"]
    setup = "CREATE TABLE c(id INT NOT NULL, name TEXT); ALTER TABLE c ADD CONSTRAINT c_pkey PRIMARY KEY (id);"
    assert "PG-R-GROUP-BY-PK" in convert("SELECT c.id, c.name FROM c GROUP BY c.id", pg, setup).rules


def test_type_matcher_reads_declared_types():
    from querymem_relate.knowledge.learned import learned_trap

    t = learned_trap("T-X", "x", "type:TIMESTAMP", "SELECT MAX(d) FROM r")
    assert "T-X" in convert("SELECT MAX(d) FROM r", SQLITE, "CREATE TABLE r(d TIMESTAMP);", traps=[t]).traps
    assert "T-X" not in convert("SELECT MAX(d) FROM r", SQLITE, "CREATE TABLE r(d TEXT);", traps=[t]).traps


def test_group_by_pk_matches_mixed_case_ddl():
    # Chinook declares [Customer] and [CustomerId]; qualify() lowercases them.
    setup = "CREATE TABLE [Customer] ([CustomerId] INTEGER NOT NULL, [FirstName] TEXT, CONSTRAINT [PK_Customer] PRIMARY KEY ([CustomerId]));"
    assert "R-GROUP-BY-PK" in convert("SELECT c.CustomerId, c.FirstName FROM Customer c GROUP BY c.CustomerId", SQLITE, setup).rules


def test_double_quoted_name_becomes_a_string_only_when_no_column_has_it():
    setup = "CREATE TABLE t(name TEXT, city TEXT);"
    c = convert('SELECT "city" FROM t WHERE name = "Bo Lee"', SQLITE, setup)
    assert c.rules == ["R-DQ-STRING"] and "'Bo Lee'" in c.target_sql and "'city'" not in c.target_sql
    # A table we have no schema for could own the name, so nothing is marked.
    assert "R-DQ-STRING" not in convert('SELECT "x" FROM u', SQLITE, setup).rules


def test_bare_column_next_to_max_and_through_a_join_key():
    setup = "CREATE TABLE c(id INTEGER PRIMARY KEY, last TEXT); CREATE TABLE o(cid INT, amt INT);"
    assert convert("SELECT last, MAX(id) FROM c", SQLITE, setup).rules == ["R-BARE-MINMAX"]
    assert convert("SELECT c.last, COUNT(*) FROM o JOIN c ON o.cid = c.id GROUP BY o.cid", SQLITE, setup).rules == ["R-GROUP-BY-PK"]
    # grouped by a column that determines nothing: SQLite picks a row at random, so only the gate fires
    c = convert("SELECT c.last, COUNT(*) FROM o JOIN c ON o.cid = c.id GROUP BY o.amt", SQLITE, setup)
    assert c.rules == [] and c.gates == ["G-BARE-COLUMN"]


def test_ties_under_order_by_are_not_a_mismatch():
    from querymem_relate.convert import tie_probe
    from querymem_relate.differential import only_ties

    sql = "SELECT g FROM t GROUP BY g ORDER BY COUNT(*) DESC LIMIT 1"
    probe, width, keys, distinct = tie_probe(sql, "sqlite")
    assert "LIMIT" not in probe and width == 1 and keys == [1]
    full = [("a", 2), ("b", 2), ("c", 1)]  # a and b tie on the sort key
    assert only_ties(full, width, keys, [("b",)]) and not only_ties(full, width, keys, [("c",)])
    # without LIMIT, every group must be there, in key order
    assert only_ties(full, width, keys, [("b",), ("a",), ("c",)]) and not only_ties(full, width, keys, [("c",), ("a",), ("b",)])
    assert tie_probe("SELECT g FROM t ORDER BY g OFFSET 1", "sqlite") is None
    assert tie_probe("SELECT DISTINCT g FROM t ORDER BY h", "sqlite")[3] and not distinct


def test_mixed_column_gate_reads_the_target_schema():
    src, tgt = "CREATE TABLE t(x INT, s TEXT);", "CREATE TABLE t(x VARCHAR, s VARCHAR);"
    assert "G-MIXED-COLUMN" in convert("SELECT AVG(x) FROM t", SQLITE, src, target_setup=tgt).gates
    assert "G-MIXED-COLUMN" in convert("SELECT s FROM t WHERE x > 3", SQLITE, src, target_setup=tgt).gates
    # read as text, or with no target schema, it is not flagged
    assert "G-MIXED-COLUMN" not in convert("SELECT x FROM t WHERE x = ''", SQLITE, src, target_setup=tgt).gates
    assert "G-MIXED-COLUMN" not in convert("SELECT AVG(x) FROM t", SQLITE, src).gates


def test_nondeterministic_order_traps():
    setup = "CREATE TABLE t(a TEXT, b INT);"
    nested = "SELECT a FROM t WHERE a = (SELECT a FROM t GROUP BY a ORDER BY COUNT(*) LIMIT 1)"
    assert "T-NESTED-LIMIT-TIES" in convert(nested, SQLITE, setup).traps
    assert "T-NESTED-LIMIT-TIES" not in convert("SELECT a FROM t ORDER BY b LIMIT 1", SQLITE, setup).traps


def test_tie_verdict_on_real_engines():
    from querymem_relate.differential import DiffResult
    from querymem_relate.workload import _ties

    setup = "CREATE TABLE t(n TEXT, k INT); INSERT INTO t VALUES ('a',1),('b',1),('a',2),('c',3);"
    with engines.executors("sqlite", "duckdb", setup) as (src, tgt):
        # repeated output rows without DISTINCT are fine; a and b tie on k = 1
        sql = "SELECT n FROM t ORDER BY k"
        assert _ties(src, sql, SQLITE, DiffResult("MISMATCH", src(sql), [("b",), ("a",), ("a",), ("c",)]))
        assert not _ties(src, sql, SQLITE, DiffResult("MISMATCH", src(sql), [("c",), ("a",), ("a",), ("b",)]))
        # DISTINCT ordered by a key that 'a' has twice: no defined order, so no verdict
        sql = "SELECT DISTINCT n FROM t ORDER BY k"
        assert not _ties(src, sql, SQLITE, DiffResult("MISMATCH", src(sql), [("b",), ("a",), ("c",)]))


def test_floats_one_ulp_apart_are_equal():
    # 15-digit rounding splits these two (…538 and …539); a relative difference does not.
    assert rows_match([(70.94615384615385,)], [(70.94615384615386,)])
    assert not rows_match([(70.9461538461,)], [(70.9461538462,)])


# ---- playground (LLD-11) ------------------------------------------------------------------------


def test_playground_matches_check_on_every_example():
    import asyncio
    import sqlite3

    import duckdb

    from querymem_relate import examples, playground, workload

    fixture = (Path(__file__).parent.parent / "workload" / "chinook" / "chinook.sqlite.sql").read_text()
    ddl = workload.ddl_only(fixture, "sqlite")
    src = sqlite3.connect(":memory:")
    src.executescript(fixture)
    tgt = duckdb.connect()
    for stmt in playground.duckdb_setup(fixture):
        tgt.execute(stmt)
    store = graph.connect(graph.DEFAULT_STORE, read_only=True)
    conn = playground.GraphConn(lambda q, p: store.execute(q, p).data())

    async def run_target(q):
        return [list(r) for r in tgt.execute(q).fetchall()]

    try:
        got = {e["id"]: asyncio.run(playground.check(examples.render(e), ddl, conn, lambda q: src.execute(q).fetchall(), run_target))
               for e in examples.EXAMPLES}
    finally:
        store.close()
    assert got["like-search"]["verdict"] in ("rewrite", "warn") and got["like-search"]["plain"]["same"] is False
    assert got["like-search"]["rules"] == ["R-LIKE-ILIKE"] and got["like-search"]["querymem"]["count"] == 7
    assert got["accent"]["verdict"] == "mismatch"  # the committed state still trusts R-LIKE-ILIKE
    assert got["days-between"]["plain"].get("error") and got["days-between"]["querymem"]["same"] is True
    assert got["group-by-key"]["rules"] == ["R-GROUP-BY-PK"] and got["group-by-key"]["querymem"]["same"] is True
    assert {e: got[e]["querymem"]["same"] for e in ("whole-minutes", "cast-truncate", "total-sum")} == {
        "whole-minutes": True, "cast-truncate": True, "total-sum": True}
    assert got["upper-unicode"]["traps"]


def test_browser_wheel_matches_the_source():
    # The playground installs docs/py's wheel; a stale one would run old rules in the browser.
    import zipfile

    root = Path(__file__).parent.parent
    wheel = next((root / "docs" / "py").glob("querymem_relate-*.whl"))
    with zipfile.ZipFile(wheel) as z:
        stale = [n for n in z.namelist() if n.endswith(".py") and z.read(n) != (root / "src" / n).read_bytes()]
    assert not stale, f"rebuild with `uv build --wheel --out-dir docs/py`: {stale}"


def test_break_rule_in_the_page_matches_the_cli_audit(tmp_path):
    # The playground's "Break a rule" uses the CLI's graph functions on a writable graph.
    import asyncio
    import shutil
    import sqlite3

    import duckdb

    from querymem_relate import playground, workload

    fixture = (Path(__file__).parent.parent / "workload" / "chinook" / "chinook.sqlite.sql").read_text()
    src = sqlite3.connect(":memory:")
    src.executescript(fixture)
    tgt = duckdb.connect()
    for stmt in playground.duckdb_setup(fixture):
        tgt.execute(stmt)
    path = tmp_path / "b.rl"
    shutil.copy(graph.DEFAULT_STORE, path)
    store = graph.connect(path)
    conn = playground.GraphConn(lambda q, p: store.execute(q, p).data())

    async def run_target(q):
        return [list(r) for r in tgt.execute(q).fetchall()]

    def brk(rule, sql, at):
        return asyncio.run(playground.break_rule(rule, sql, workload.ddl_only(fixture, "sqlite"), conn,
                                                 lambda q: src.execute(q).fetchall(), run_target, "test", at))

    try:
        held = brk("R-JULIANDAY", "SELECT julianday('2024-03-01')", "2026-12-04T00:00:00")
        assert (held["verdict"], held["status"], held["rechecked"]) == ("PASS", "trusted", [])
        broke = brk("R-LIKE-ILIKE", "SELECT 'É' LIKE 'é'", "2026-12-04T00:00:01")
        assert (broke["verdict"], broke["status"]) == ("MISMATCH", "quarantined")
        assert sorted((x["query"], x["after"]) for x in broke["rechecked"]) == [
            ("artists_named_the", "MISMATCH"), ("audio_media_types", "PASS"),
            ("customers_city_search", "MISMATCH"), ("customers_last_name_g", "MISMATCH")]
        assert broke["traversal"]["rows"] == 4 and any(":REVISES" in w["cypher"] for w in broke["writes"])
        assert graph.statuses(store, "sqlite", "duckdb")["R-LIKE-ILIKE"] == "quarantined"
    finally:
        store.close()
