"""What tools/explore.py tells a model: in which order to use the tools."""

INSTRUCTIONS = """\
Exploring the database:
1. Call list_tables to see the tables and views you are allowed to read.
2. Call describe_table for the columns and a few sample rows of the one you need.
3. Write ONE SELECT statement and call query. Aggregate in SQL instead of fetching many rows.
"""
