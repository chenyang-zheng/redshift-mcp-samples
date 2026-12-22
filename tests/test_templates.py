import pytest

from redshift_mcp_skeleton.redshift import SqlTemplates
from redshift_mcp_skeleton.tools import examples


def test_template_is_loaded_checked_and_its_placeholders_listed(tmp_path):
    (tmp_path / "by_region.sql").write_text(
        "-- a comment with :not_a_param\nSELECT ':also_not' AS s, n::int FROM t WHERE region = :region AND m >= :from_month;\n",
        encoding="utf-8",
    )
    sql = SqlTemplates(tmp_path)
    assert sql.names() == ["by_region"]
    assert "WHERE region = :region" in sql.get("by_region")
    assert sql.placeholders("by_region") == {"region", "from_month"}  # not the comment, the literal or the ::cast


def test_a_template_that_writes_is_a_defect_not_a_bad_argument(tmp_path):
    (tmp_path / "bad.sql").write_text("DELETE FROM t WHERE region = :region", encoding="utf-8")
    with pytest.raises(ValueError, match="'bad': Only SELECT"):  # not a ToolFailure, so internal
        SqlTemplates(tmp_path).get("bad")


@pytest.mark.parametrize("name", ["missing", "../secrets", "Bad Name", ""])
def test_unknown_or_odd_names_are_refused(tmp_path, name):
    with pytest.raises(ValueError):
        SqlTemplates(tmp_path).get(name)


def test_the_shipped_templates_load_and_take_the_parameters_the_tools_pass():
    assert examples.SQL.names() == ["latest_service_month", "region_monthly_trend", "top_customers_by_cost"]
    assert examples.SQL.placeholders("region_monthly_trend") == {"region", "start_date", "end_date"}
    assert examples.SQL.placeholders("latest_service_month") == set()
    # Who may see which rows is the database's decision, not a parameter of the template.
    assert examples.SQL.placeholders("top_customers_by_cost") == {"top_n"}
