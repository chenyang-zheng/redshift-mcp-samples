"""Toolset `examples`: fixed tools, each answering one business question.

Two tools over the example data mart (examples/sql), written two different
ways on purpose. Neither way is "the" way: a tool function may get its data
however the data platform serves it. Replace these with your own.

    region_monthly_trend    SQL template + bound parameters. Every caller
                            sees the same figures.
    top_customers_by_cost   SQL template + the caller in a session variable.
                            A row-level security policy in the database
                            (examples/sql/security) filters the rows to what
                            that caller may see, and a masking policy hides
                            part of the customer name.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from ..core import Caller, InvalidInput, Result, tool
from ..core.params import Month, TopN
from ..redshift import SqlTemplates, default_api

INSTRUCTIONS = """\
Fixed tools (prefer them over writing SQL when one matches the question; their definitions are reviewed):
- region_monthly_trend: monthly service orders, cost and SLA rate of one region.
- top_customers_by_cost: the customers with the highest service cost that the current user may see.
"""

SQL = SqlTemplates(Path(__file__).parent / "sql")

# A fixed set of values becomes an enum in the tool's schema, so the model
# cannot pass a region that does not exist.
Region = Literal["东北", "华东", "华中", "华北", "华南", "西北", "西南"]


@tool(toolset="examples", max_rows=60)
def region_monthly_trend(region: Region, start_month: Month, end_month: Month) -> Result:
    """Monthly trend of one sales region: service orders, service cost and SLA rate.

    One row per month from start_month to end_month (both YYYY-MM, inclusive).
    """
    if start_month > end_month:
        raise InvalidInput(f"start_month {start_month} is after end_month {end_month}")
    api = default_api()
    result = api.read_only(
        SQL.get("region_monthly_trend"),
        {"region": region, "start_date": f"{start_month}-01", "end_date": f"{end_month}-01"},
    )
    # How current the data is, and how a figure is defined, travel with the
    # rows. Here the latest loaded month stands in for a load date; a real
    # platform would report what its pipeline recorded.
    result.as_of = api.read_only(SQL.get("latest_service_month")).scalar()
    result.notes = ["sla_rate_pct = 100 * SUM(sla_met_cnt) / SUM(order_cnt); cost_sum = parts + labor cost"]
    return result


@tool(toolset="examples", max_rows=100)
def top_customers_by_cost(caller: Caller, top_n: TopN = 10) -> Result:
    """The customers with the highest cumulative service cost, among those the current user may see.

    Ranked by cost, highest first, with order counts and the date of the last order.
    """
    # `caller` comes from the server, never from the model. The database
    # policy reads app.user_id and keeps only the rows of that user's regions;
    # a user without an entry there gets no rows.
    result = default_api().read_only(
        SQL.get("top_customers_by_cost"),
        {"top_n": top_n},
        session_vars={"app.user_id": caller.user_id},
    )
    result.notes = ["Ranked within the regions the current user is entitled to; customer names are partly masked."]
    return result


TOOLS = [region_monthly_trend, top_customers_by_cost]
