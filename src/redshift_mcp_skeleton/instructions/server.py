"""What server.py tells every model, whichever toolsets are enabled."""

# How to read results and what to do about failures. True for any database.
RESULTS_AND_FAILURES = """\
Read-only access to data in Amazon Redshift.

Results: every table-shaped result has columns, rows, row_count and truncated (plus total_rows
when truncated). It may carry as_of (how current the data is) and notes (definitions and caveats);
pass both on to the user. next_cursor means there is another page: it is for programs that need
every row. To answer a question, aggregate instead of paging.

Failures start with a category that tells you what to do:
- invalid_input: correct the arguments and call again.
- not_allowed: the current user may not see this; tell them, do not retry.
- try_again_later: wait briefly, then retry.
- setup_required: tell the user what has to be fixed on the server.
- internal: tell the user the reference id.
"""

# What to know about the data: which schema to read, how measures aggregate,
# what dimension values look like. This is an EXAMPLE, for the service-order
# data mart in examples/sql. Replace it: pass data_rules to server.main.
DATA_RULES = """\
Rules of the data (example - replace with the rules of your own data):
- Read the pre-aggregated views in schema `mart`. Detail tables are not exposed.
- Measures are additive sums and counts. Compute ratios as SUM(numerator) / SUM(denominator)
  (e.g. SLA rate = SUM(sla_met_cnt) / SUM(order_cnt)); never average a ratio.
- Dimension values are Chinese (e.g. region '华东', modality 'CT', order_type '故障维修').
"""
