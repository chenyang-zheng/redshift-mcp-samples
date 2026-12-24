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
