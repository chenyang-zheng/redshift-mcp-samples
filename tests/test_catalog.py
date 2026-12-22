import pytest
from fakes import FakeClient, read_only_batch

from redshift_mcp_skeleton.core import InvalidInput
from redshift_mcp_skeleton.redshift import DataApi, Settings, catalog

SETTINGS = Settings(workgroup="wg", database="db")


def api_with(client):
    return DataApi(SETTINGS, client=client)


def listing(rows):
    columns = [("table_schema", "name"), ("table_name", "name"), ("table_type", "varchar")]
    return read_only_batch(columns, [[{"stringValue": v} for v in row] for row in rows])


def test_list_tables_returns_records_and_reads_only_readable_objects():
    client = listing([("mart", "mv_a", "VIEW"), ("mart", "t_b", "TABLE")])
    out = catalog.list_tables(api_with(client))
    assert out == {
        "tables": [
            {"table_schema": "mart", "table_name": "mv_a", "table_type": "VIEW"},
            {"table_schema": "mart", "table_name": "t_b", "table_type": "TABLE"},
        ],
        "truncated": False,
    }
    begin, sql, rollback = client.batches()[0]
    assert (begin, rollback) == ("BEGIN READ ONLY", "ROLLBACK")
    assert "has_table_privilege(c.oid, 'select')" in sql and "has_schema_privilege(n.oid, 'usage')" in sql
    assert "n.nspname =" not in sql


def test_list_tables_schema_filter_is_validated_and_lowercased():
    client = listing([])
    catalog.list_tables(api_with(client), "Mart")
    assert "AND n.nspname = 'mart'" in client.batches()[0][1]


@pytest.mark.parametrize("bad", ["mart'; DROP TABLE x; --", "a.b", "mart ", "1abc", "ma-rt", "' OR '1'='1"])
def test_list_tables_rejects_a_bad_schema_name_before_any_call(bad):
    client = listing([])
    with pytest.raises(InvalidInput):
        catalog.list_tables(api_with(client), bad)
    assert client.calls == []


def test_describe_table_returns_columns_types_and_sample():
    client = read_only_batch(
        [("region", "varchar"), ("order_cnt", "int8"), ("cost_sum", "numeric")],
        [[{"stringValue": "华东"}, {"longValue": 3}, {"stringValue": "10.50"}]],
    )
    out = catalog.describe_table(api_with(client), "mart.mv_region_yearly")
    assert out == {
        "table": "mart.mv_region_yearly",
        "columns": [
            {"name": "region", "type": "varchar"},
            {"name": "order_cnt", "type": "int8"},
            {"name": "cost_sum", "type": "numeric"},
        ],
        "sample": [["华东", 3, 10.5]],
    }
    assert client.batches()[0][1] == "SELECT * FROM mart.mv_region_yearly LIMIT 3"


def test_describe_table_shortens_long_sample_values():
    client = read_only_batch([("doc", "varchar")], [[{"stringValue": "x" * 65_535}]])
    assert catalog.describe_table(api_with(client), "mart.docs")["sample"] == [["x" * 200 + "..."]]


@pytest.mark.parametrize(
    "bad",
    ["mart.mv_x; DROP TABLE y", "mart.mv_x LIMIT 100000", "a.b.c.d", "mart.", ".mv_x", "(SELECT 1)", 'mart."mv x"', ""],
)
def test_describe_table_rejects_anything_but_a_plain_name_before_any_call(bad):
    client = FakeClient()
    with pytest.raises(InvalidInput):
        catalog.describe_table(api_with(client), bad)
    assert client.calls == []
