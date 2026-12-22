from datetime import date
from decimal import Decimal

import pytest

from fakes import FakeClient, read_only_batch
from redshift_mcp_skeleton.core import InvalidInput
from redshift_mcp_skeleton.redshift import default_api, open_api
from redshift_mcp_skeleton.redshift.config import ConfigError, Settings
from botocore.exceptions import ClientError, NoCredentialsError

from redshift_mcp_skeleton.redshift.data_api import (
    DataApi, PermissionDenied, QueryError, QueryTimeout, translate_aws_error,
)
from redshift_mcp_skeleton.redshift.guard import GuardError

SETTINGS = Settings(workgroup="wg", database="db", max_rows=1000, timeout_s=5)

META = [{"name": "region", "typeName": "varchar"}, {"name": "n", "typeName": "int8"}, {"name": "amt", "typeName": "numeric"},
        {"name": "ok", "typeName": "bool"}, {"name": "ratio", "typeName": "float8"}, {"name": "nothing", "typeName": "varchar"}]
ROW = [{"stringValue": "华东"}, {"longValue": 7}, {"stringValue": "12.50"}, {"booleanValue": True}, {"doubleValue": 0.5}, {"isNull": True}]


def paged(pages, total_rows):
    """A successful read-only batch whose result comes in several pages."""
    client = read_only_batch([], [], total_rows=total_rows)
    client.pages = pages
    return client


def test_values_are_converted_by_type():
    client = paged([{"ColumnMetadata": META, "Records": [ROW]}], total_rows=1)
    result = DataApi(SETTINGS, client=client).read_only("SELECT ...")
    assert result.columns == ["region", "n", "amt", "ok", "ratio", "nothing"]
    assert result.rows == [["华东", 7, Decimal("12.50"), True, 0.5, None]]
    assert result.records()[0]["amt"] == Decimal("12.50")
    assert (result.total_rows, result.truncated) == (1, False)


@pytest.mark.parametrize(
    "settings, expected",
    [
        (Settings(workgroup="wg", database="db"), {"WorkgroupName": "wg", "Database": "db"}),
        (Settings(cluster_id="cl", database="db"), {"ClusterIdentifier": "cl", "Database": "db"}),
        (Settings(cluster_id="cl", database="db", db_user="reader"),
         {"ClusterIdentifier": "cl", "Database": "db", "DbUser": "reader"}),
        (Settings(cluster_id="cl", database="db", secret_arn="arn:secret"),
         {"ClusterIdentifier": "cl", "Database": "db", "SecretArn": "arn:secret"}),
    ],
)
def test_connection_arguments_reach_the_call(settings, expected):
    client = FakeClient()
    DataApi(settings, client=client).submit_batch(["SELECT 1"])
    connection_keys = {"WorkgroupName", "ClusterIdentifier", "Database", "DbUser", "SecretArn"}
    assert {k: v for k, v in client.calls[0][1].items() if k in connection_keys} == expected


def test_fetch_follows_next_token():
    pages = [
        {"ColumnMetadata": META[:2], "Records": [ROW[:2], ROW[:2]], "NextToken": "1"},
        {"Records": [ROW[:2]]},
    ]
    result = DataApi(SETTINGS, client=paged(pages, total_rows=3)).read_only("SELECT ...")
    assert result.row_count == 3 and not result.truncated


def test_max_rows_truncates_and_stops_paging():
    pages = [
        {"ColumnMetadata": META[:2], "Records": [ROW[:2], ROW[:2]], "NextToken": "1"},
        {"Records": [ROW[:2], ROW[:2]], "NextToken": "2"},
        {"Records": [ROW[:2]]},
    ]
    client = paged(pages, total_rows=5)
    result = DataApi(SETTINGS, client=client).read_only("SELECT ...", max_rows=3)
    assert result.row_count == 3 and result.truncated and result.total_rows == 5
    assert client.names().count("get_statement_result") == 2  # third page never requested


@pytest.mark.parametrize("asked, got", [(None, 2), (3, 2), (1, 1)])
def test_the_configured_ceiling_cannot_be_raised_by_a_call(asked, got):
    settings = Settings(workgroup="wg", database="db", max_rows=2)
    client = paged([{"ColumnMetadata": META[:2], "Records": [ROW[:2]] * 5}], total_rows=5)
    result = DataApi(settings, client=client).read_only("SELECT ...", max_rows=asked)
    assert result.row_count == got and result.truncated and result.total_rows == 5


def test_read_only_wraps_in_read_only_transaction_and_reads_middle_statement():
    client = read_only_batch([("region", "varchar"), ("n", "int8")], [ROW[:2]])
    result = DataApi(SETTINGS, client=client).read_only("SELECT region, n FROM mart.mv_x;")
    assert client.batches() == [["BEGIN READ ONLY", "SELECT region, n FROM mart.mv_x", "ROLLBACK"]]
    assert ("get_statement_result", {"Id": "b1:2"}) in client.calls
    assert result.rows == [["华东", 7]] and result.source_ref == "b1"


def test_read_only_rejects_before_any_call():
    client = FakeClient()
    with pytest.raises(GuardError):
        DataApi(SETTINGS, client=client).read_only("DELETE FROM mart.mv_x")
    assert client.calls == []


def test_failed_statement_reports_sql_error():
    client = FakeClient(describe=[{"Status": "FAILED", "Error": "ERROR: relation \"x\" does not exist"}])
    with pytest.raises(QueryError, match="does not exist") as caught:
        DataApi(SETTINGS, client=client).read_only("SELECT * FROM x")
    assert caught.value.source_ref == "b1"


def test_failed_batch_reports_the_failing_substatement():
    describe = [{"Status": "FAILED", "Error": "Query #2 failed", "SubStatements": [
        {"Id": "b1:1", "Status": "FINISHED"},
        {"Id": "b1:2", "Status": "FAILED", "Error": "ERROR: permission denied for schema dwd"},
        {"Id": "b1:3", "Status": "ABORTED"},
    ]}]
    with pytest.raises(PermissionDenied) as caught:
        DataApi(SETTINGS, client=FakeClient(describe=describe)).read_only("SELECT 1")
    assert caught.value.category == "not_allowed" and "dwd" not in str(caught.value)
    assert caught.value.detail == "ERROR: permission denied for schema dwd"


def test_an_error_that_only_quotes_permission_denied_is_an_ordinary_error():
    error = 'ERROR: invalid input syntax for integer: "permission denied"'
    with pytest.raises(QueryError) as caught:
        DataApi(SETTINGS, client=FakeClient(describe=[{"Status": "FAILED", "Error": error}])).read_only("SELECT 1")
    assert caught.value.category == "internal"


def test_timeout_cancels_the_statement():
    client = FakeClient(describe=[{"Status": "STARTED"}])
    with pytest.raises(QueryTimeout):
        DataApi(SETTINGS, client=client).wait("s1", timeout_s=0)
    assert ("cancel_statement", "s1") in client.calls


def test_batch_size_is_checked():
    api = DataApi(SETTINGS, client=FakeClient())
    with pytest.raises(ValueError):
        api.submit_batch([])
    with pytest.raises(ValueError):
        api.submit_batch(["SELECT 1"] * 41)


def test_missing_configuration_is_a_config_error():
    with pytest.raises(ConfigError):
        DataApi(Settings(), client=FakeClient())


def whoami(is_superuser):
    return read_only_batch([("current_user", "name"), ("usesuper", "bool")],
                           [[{"stringValue": "someone"}, {"booleanValue": is_superuser}]])


def test_superuser_identity_is_refused():
    with pytest.raises(ConfigError, match="superuser"):
        DataApi(SETTINGS, client=whoami(True)).ensure_not_superuser()


@pytest.mark.parametrize("rows", [[], [[{"stringValue": "someone"}, {"isNull": True}]]], ids=["no row", "null"])
def test_an_unclear_answer_is_refused_like_a_superuser(rows):
    client = read_only_batch([("current_user", "name"), ("usesuper", "bool")], rows)
    with pytest.raises(ConfigError, match="Could not confirm.*REDSHIFT_MCP_ALLOW_SUPERUSER=1"):
        DataApi(SETTINGS, client=client).ensure_not_superuser()


def test_every_way_to_open_a_connection_checks_for_a_superuser(monkeypatch):
    class Session:
        def client(self, *args, **kwargs):
            return whoami(True)

    monkeypatch.setattr(Settings, "session", lambda self: Session())
    monkeypatch.setattr("redshift_mcp_skeleton.redshift.data_api._shield_statement_error", lambda client: None)
    monkeypatch.setenv("REDSHIFT_MCP_WORKGROUP", "wg")
    monkeypatch.setenv("REDSHIFT_MCP_DATABASE", "db")
    monkeypatch.delenv("REDSHIFT_MCP_ALLOW_SUPERUSER", raising=False)
    default_api.cache_clear()
    with pytest.raises(ConfigError, match="is a superuser"):
        open_api(SETTINGS)
    with pytest.raises(ConfigError, match="is a superuser"):
        default_api()


def test_ordinary_user_passes_the_superuser_check():
    DataApi(SETTINGS, client=whoami(False)).ensure_not_superuser()


def test_superuser_check_can_be_switched_off_without_a_query():
    client = whoami(True)
    DataApi(Settings(workgroup="wg", database="db", allow_superuser=True), client=client).ensure_not_superuser()
    assert client.calls == []


def test_error_categories():
    # A failing statement is internal unless the tool says the model wrote it.
    assert QueryError("x").category == "internal"
    assert QueryTimeout("x").category == "try_again_later"
    assert PermissionDenied("x").category == "not_allowed"


def test_read_only_binds_parameters_in_the_same_batch():
    client = read_only_batch([("n", "int8")], [[{"longValue": 1}]])
    DataApi(SETTINGS, client=client).read_only("SELECT :a AS n, :b", {"a": "x'; DROP TABLE t; --", "b": 1})
    # The value never enters the SQL text; numbers travel as strings.
    assert client.batches() == [["BEGIN READ ONLY", "SELECT :a AS n, :b", "ROLLBACK"]]
    assert client.batch_parameters() == [{"a": "x'; DROP TABLE t; --", "b": "1"}]


def test_numbers_booleans_and_dates_are_bound_as_text():
    client = read_only_batch([("n", "int8")], [])
    DataApi(SETTINGS, client=client).read_only(
        "SELECT :i, :f, :d, :b, :day", {"i": 1, "f": 0.5, "d": Decimal("1.50"), "b": True, "day": date(2026, 3, 1)}
    )
    assert client.batch_parameters() == [{"i": "1", "f": "0.5", "d": "1.50", "b": "True", "day": "2026-03-01"}]


@pytest.mark.parametrize("value", [None, ["华东", "华南"], ("a",), {"a": 1}, b"x"], ids=lambda v: type(v).__name__)
def test_a_value_that_cannot_be_bound_is_refused_before_any_call(value):
    client = FakeClient()
    with pytest.raises(TypeError, match="parameter :region .* cannot be bound.*second SQL template"):
        DataApi(SETTINGS, client=client).read_only("SELECT 1 WHERE region = :region", {"region": value})
    with pytest.raises(TypeError, match="cannot be bound"):
        DataApi(SETTINGS, client=client).read_only("SELECT 1", session_vars={"app.user_id": value})
    assert client.calls == []


def test_empty_text_is_the_callers_to_correct():
    client = FakeClient()
    with pytest.raises(InvalidInput, match="parameter 'region' is empty"):
        DataApi(SETTINGS, client=client).read_only("SELECT 1 WHERE region = :region", {"region": ""})
    assert client.calls == []


def test_session_variables_are_set_before_the_statement_and_bound():
    client = read_only_batch([("region", "varchar")], [[{"stringValue": "华东"}]], setters=1)
    result = DataApi(SETTINGS, client=client).read_only(
        "SELECT region FROM agent.v WHERE x = :x", {"x": 1}, session_vars={"app.user_id": "u'1"}
    )
    assert client.batches() == [[
        "BEGIN READ ONLY",
        "SELECT set_config('app.user_id', :session_var_0, TRUE)",
        "SELECT region FROM agent.v WHERE x = :x",
        "ROLLBACK",
    ]]
    # The value travels as a bound parameter, never inside the SQL text.
    assert client.batch_parameters() == [{"x": "1", "session_var_0": "u'1"}]
    # The result is read from the statement after the setter.
    assert ("get_statement_result", {"Id": "b1:3"}) in client.calls
    assert result.rows == [["华东"]]


@pytest.mark.parametrize("bad", ["user_id", "app.user_id'; DROP", "App.User", "a.b.c", "app.", ""])
def test_session_variable_names_are_validated_before_any_call(bad):
    client = FakeClient()
    with pytest.raises(ValueError, match="session variable"):
        DataApi(SETTINGS, client=client).read_only("SELECT 1", session_vars={bad: "u1"})
    assert client.calls == []


def test_session_variable_parameter_names_are_reserved():
    client = FakeClient()
    with pytest.raises(ValueError, match="reserved"):
        DataApi(SETTINGS, client=client).read_only(
            "SELECT :session_var_0", {"session_var_0": "x"}, session_vars={"app.user_id": "u1"}
        )
    assert client.calls == []


def test_aws_errors_are_sorted_into_categories():
    expired = ClientError({"Error": {"Code": "ExpiredTokenException", "Message": "expired"}}, "ExecuteStatement")
    throttled = ClientError({"Error": {"Code": "ThrottlingException", "Message": "slow down"}}, "ExecuteStatement")
    denied = ClientError({"Error": {"Code": "AccessDeniedException", "Message": "arn:..."}}, "ExecuteStatement")
    assert translate_aws_error(expired).category == "setup_required"
    assert translate_aws_error(NoCredentialsError()).category == "setup_required"
    assert translate_aws_error(throttled).category == "try_again_later"
    assert translate_aws_error(denied) is None          # stays internal: details only in the log
    assert translate_aws_error(RuntimeError("x")) is None
