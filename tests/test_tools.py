"""The shipped toolsets, against a fake Data API client."""

import pytest
from fakes import FakeClient, cells, read_only_batch

from redshift_mcp_skeleton.core import Caller, InvalidInput, NotAllowed, Result
from redshift_mcp_skeleton.core.conventions import problems
from redshift_mcp_skeleton.core.contract import spec_of
from redshift_mcp_skeleton.redshift import DataApi, PermissionDenied, Settings
from redshift_mcp_skeleton.tools import examples, explore

SETTINGS = Settings(workgroup="wg", database="db")


@pytest.fixture
def use(monkeypatch):
    """Point both toolsets at a DataApi that talks to the given fake client."""

    def install(client):
        api = DataApi(SETTINGS, client=client)
        monkeypatch.setattr(explore, "default_api", lambda: api)
        monkeypatch.setattr(examples, "default_api", lambda: api)
        return client

    return install


def failing(error):
    return FakeClient(describe=[{"Status": "FAILED", "SubStatements": [
        {"Id": "b1:1", "Status": "FINISHED"}, {"Id": "b1:2", "Status": "FAILED", "Error": error}, {"Id": "b1:3", "Status": "ABORTED"},
    ]}])


def test_the_shipped_tools_follow_the_conventions():
    for module in (explore, examples):
        assert problems([spec_of(fn) for fn in module.TOOLS]) == []
    assert {spec_of(fn).toolset for fn in explore.TOOLS} == {"explore"}
    assert {spec_of(fn).toolset for fn in examples.TOOLS} == {"examples"}


# ---- explore ----------------------------------------------------------------

def test_query_runs_read_only_and_caps_rows(use):
    client = use(read_only_batch([("n", "int8")], [cells(1), cells(2), cells(3)], total_rows=9))
    result = explore.query("SELECT n FROM t", max_rows=2)
    assert isinstance(result, Result)
    assert client.batches() == [["BEGIN READ ONLY", "SELECT n FROM t", "ROLLBACK"]]
    assert result.rows == [[1], [2]] and result.truncated and result.total_rows == 9


@pytest.mark.parametrize("asked, got", [(0, 1), (-5, 1), (5000, 1000)])
def test_query_keeps_max_rows_within_bounds(use, asked, got):
    rows = [cells(i) for i in range(1200)]
    use(read_only_batch([("n", "int8")], rows))
    assert explore.query("SELECT n FROM t", max_rows=asked).row_count == got


def test_a_sql_error_in_model_written_sql_is_the_models_to_correct(use):
    use(failing('ERROR: column "regoin" does not exist'))
    with pytest.raises(InvalidInput, match='column "regoin" does not exist') as caught:
        explore.query("SELECT regoin FROM t")
    assert caught.value.source_ref == "b1"
    use(failing('ERROR: relation "mart.nope" does not exist'))
    with pytest.raises(InvalidInput, match="does not exist"):
        explore.describe_table("mart.nope")


def test_a_refusal_names_the_object_only_where_the_model_wrote_the_sql(use):
    use(failing("ERROR: permission denied for schema dwd"))
    with pytest.raises(NotAllowed, match="permission denied for schema dwd") as caught:
        explore.query("SELECT * FROM dwd.fact_service_order")
    assert caught.value.source_ref == "b1"
    with pytest.raises(PermissionDenied) as caught:
        examples.top_customers_by_cost(Caller("u_east"))
    assert "dwd" not in str(caught.value) and "dwd" in caught.value.detail


def test_writes_never_reach_the_database(use):
    client = use(FakeClient())
    with pytest.raises(InvalidInput, match="Only SELECT"):
        explore.query("DROP TABLE t")
    assert client.calls == []


# ---- examples ---------------------------------------------------------------

def test_region_monthly_trend_binds_its_parameters_and_reports_as_of(use):
    client = use(read_only_batch(
        [("month", "varchar"), ("order_cnt", "int8"), ("cost_sum", "numeric"), ("sla_rate_pct", "numeric")],
        [cells("2026-03", 12, "345.60", "91.67")],
    ))
    result = examples.region_monthly_trend("华东", "2026-01", "2026-03")
    trend, latest = client.batches()
    assert "FROM mart.mv_service_monthly" in trend[1] and "WHERE region = :region" in trend[1]
    assert "华东" not in trend[1]  # values are bound, not written into the SQL
    assert client.batch_parameters()[0] == {"region": "华东", "start_date": "2026-01-01", "end_date": "2026-03-01"}
    assert "MAX(order_month)" in latest[1]
    assert result.as_of == "2026-03" and result.notes and result.columns[0] == "month"


def test_region_monthly_trend_rejects_a_reversed_range_before_any_call(use):
    client = use(FakeClient())
    with pytest.raises(InvalidInput, match="after end_month"):
        examples.region_monthly_trend("华东", "2026-05", "2026-01")
    assert client.calls == []


def test_top_customers_tells_the_database_who_is_asking(use):
    client = use(read_only_batch([("rnk", "int8"), ("customer_name", "varchar")], [cells(1, "某医***")], setters=1))
    result = examples.top_customers_by_cost(Caller("u_east"), top_n=3)
    begin, setter, sql, rollback = client.batches()[0]
    assert setter == "SELECT set_config('app.user_id', :session_var_0, TRUE)"
    assert client.batch_parameters() == [{"top_n": "3", "session_var_0": "u_east"}]
    # The template reads the protected view and has no user filter of its own.
    assert "FROM agent.v_customer_service" in sql and "user_id" not in sql and "u_east" not in sql
    assert result.rows == [[1, "某医***"]] and result.notes
