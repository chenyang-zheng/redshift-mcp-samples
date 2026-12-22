import pytest

from redshift_mcp_skeleton.redshift.guard import GuardError, check_read_only, referenced_relations, scan, split_statements


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT 1",
        "select region, sum(order_cnt) from mart.mv_service_monthly group by 1;",
        "WITH t AS (SELECT 1 AS x) SELECT x FROM t",
        "(SELECT 1) UNION ALL (SELECT 2)",
        "EXPLAIN SELECT * FROM mart.mv_install_base",
        "SHOW TABLES FROM SCHEMA dev.mart",
        "SELECT 'DROP TABLE x; DELETE' AS harmless_text",
        "SELECT 1 -- ; DROP TABLE x",
        "SELECT /* ; DELETE FROM x */ 1",
        'SELECT "update", "set" FROM mart.mv_install_base',
        "SELECT CASE WHEN a > 1 THEN 'x' ELSE 'y' END FROM t",
        "SELECT REPLACE(name, 'a', 'b') FROM t",
        "SELECT 'it''s' AS s",
        "SELECT $$ ; DROP TABLE x $$ AS s",
        "SELECT * FROM t WHERE region = :region",
    ],
)
def test_allows_read_only(sql):
    assert check_read_only(sql)


@pytest.mark.parametrize(
    "sql",
    [
        "",
        "   ",
        "-- only a comment",
        "SELECT 1; DROP TABLE t",
        "SELECT 1; SELECT 2",
        "DELETE FROM mart.mv_service_monthly",
        "INSERT INTO t VALUES (1)",
        "UPDATE t SET x = 1",
        "DROP TABLE t",
        "TRUNCATE t",
        "CREATE TABLE t (x int)",
        "SELECT * INTO new_table FROM t",
        "WITH x AS (SELECT 1) INSERT INTO t SELECT * FROM x",
        "UNLOAD ('select 1') TO 's3://b/k'",
        "COPY t FROM 's3://b/k'",
        "CALL some_proc()",
        "GRANT SELECT ON t TO PUBLIC",
        "SET search_path TO dwd",
        "BEGIN",
        "COMMIT",
        "REFRESH MATERIALIZED VIEW mart.mv_service_monthly",
        "VACUUM",
        "ANALYZE t",
        "EXPLAIN DELETE FROM t",
        "SELECT pg_terminate_backend(123)",
        "SELECT set_config('search_path', 'dwd', false)",
        "SELECT 'unterminated",
        "SELECT 1 /* unterminated",
        'SELECT "unterminated',
        "SELECT $tag$ unterminated",
        r"SELECT 'a\'; DROP TABLE t; --'",
    ],
)
def test_rejects(sql):
    with pytest.raises(GuardError):
        check_read_only(sql)


def test_rejects_oversized_sql():
    with pytest.raises(GuardError):
        check_read_only("SELECT '" + "x" * 100_001 + "'")


def test_returns_statement_without_trailing_semicolon():
    assert check_read_only("  SELECT 1 ;  ") == "SELECT 1"


def test_even_backslashes_before_quote_are_unambiguous():
    assert check_read_only(r"SELECT 'a\\' AS s")


def test_split_ignores_semicolons_in_literals_and_comments():
    sql = "CREATE TABLE a (x int); -- c;\nINSERT INTO a VALUES ('x;y'); /* ; */ SELECT 1;"
    assert len(split_statements(sql)) == 3


def test_nested_block_comment():
    assert len(scan("SELECT /* a /* b */ ; c */ 1")) == 1


def test_referenced_relations():
    sql = "SELECT * FROM mart.mv_a a JOIN mv_b b ON a.k = b.k WHERE x IN (SELECT k FROM Mart.MV_A)"
    assert referenced_relations(sql) == ["mart.mv_a", "mv_b"]


def test_referenced_relations_ignores_literals():
    assert referenced_relations("SELECT 'FROM mart.mv_x' FROM mart.mv_y") == ["mart.mv_y"]
