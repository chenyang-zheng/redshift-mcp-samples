"""A stand-in for the boto3 redshift-data client, shared by the tests."""


class FakeClient:
    """Records every call and answers from canned pages / statement descriptions."""

    def __init__(self, pages=None, describe=None, total_rows=0):
        self.calls = []
        self.pages = pages or []
        self.describe = describe or [
            {"Status": "FINISHED", "HasResultSet": bool(pages), "ResultRows": total_rows, "Duration": 2_000_000}
        ]

    def execute_statement(self, **kw):
        self.calls.append(("execute_statement", kw))
        return {"Id": "s1"}

    def batch_execute_statement(self, **kw):
        self.calls.append(("batch_execute_statement", kw))
        return {"Id": "b1"}

    def describe_statement(self, Id):
        self.calls.append(("describe_statement", Id))
        return self.describe.pop(0) if len(self.describe) > 1 else self.describe[0]

    def get_statement_result(self, **kw):
        self.calls.append(("get_statement_result", kw))
        return self.pages[int(kw.get("NextToken", 0))]

    def cancel_statement(self, Id):
        self.calls.append(("cancel_statement", Id))

    def names(self):
        return [c[0] for c in self.calls]

    def batches(self):
        return [kw["Sqls"] for kind, kw in self.calls if kind == "batch_execute_statement"]

    def batch_parameters(self):
        """Bound parameters of each batch, as {name: value}."""
        return [{p["name"]: p["value"] for p in kw.get("Parameters", [])}
                for kind, kw in self.calls if kind == "batch_execute_statement"]


def read_only_batch(columns, rows, total_rows=None, setters=0):
    """Describe + result page of a successful BEGIN READ ONLY / [set_config ...] / statement / ROLLBACK batch.

    `columns` is a list of (name, typeName); `rows` holds Data API records;
    `setters` is the number of session-variable statements before the query.
    """
    subs = [{"Id": "b1:1", "Status": "FINISHED"}]
    subs += [{"Id": f"b1:{i + 2}", "Status": "FINISHED", "HasResultSet": True, "ResultRows": 1} for i in range(setters)]
    subs.append({"Id": f"b1:{setters + 2}", "Status": "FINISHED", "HasResultSet": True,
                 "ResultRows": len(rows) if total_rows is None else total_rows, "Duration": 1_000_000})
    subs.append({"Id": f"b1:{setters + 3}", "Status": "FINISHED"})
    page = {"ColumnMetadata": [{"name": n, "typeName": t} for n, t in columns], "Records": rows}
    return FakeClient(pages=[page], describe=[{"Status": "FINISHED", "SubStatements": subs}])


def cells(*values):
    """One Data API record from plain Python values."""
    out = []
    for v in values:
        if v is None:
            out.append({"isNull": True})
        elif isinstance(v, bool):
            out.append({"booleanValue": v})
        elif isinstance(v, int):
            out.append({"longValue": v})
        elif isinstance(v, float):
            out.append({"doubleValue": v})
        else:
            out.append({"stringValue": str(v)})
    return out
