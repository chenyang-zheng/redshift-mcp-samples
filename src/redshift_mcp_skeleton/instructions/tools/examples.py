"""What tools/examples.py tells a model: which question each fixed tool answers."""

INSTRUCTIONS = """\
Fixed tools (prefer them over writing SQL when one matches the question; their definitions are reviewed):
- region_monthly_trend: monthly service orders, cost and SLA rate of one region.
- top_customers_by_cost: the customers with the highest service cost that the current user may see.
"""
