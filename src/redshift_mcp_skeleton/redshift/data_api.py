"""Redshift Data API client: submit -> poll -> page through the result.

The Data API is asynchronous and HTTPS-only, so nothing here needs a network
path into the VPC, a JDBC driver, or a connection pool. It works the same way
against a Redshift Serverless workgroup and a provisioned cluster; only the
connection arguments differ (see Settings.target).

There is one way to run a statement, for SQL templates and for SQL a model
wrote alike: `read_only`. It checks the statement, runs it inside
BEGIN READ ONLY ... ROLLBACK, and binds `:name` parameters on the server, so
a value never becomes part of the SQL text.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from functools import partial
from typing import Any, Mapping

from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from ..core import HARD_MAX_ROWS, InvalidInput, Result, SetupRequired, ToolFailure, TryAgainLater
from . import guard
from .config import ConfigError, Settings

_TERMINAL = {"FINISHED", "FAILED", "ABORTED"}
BATCH_LIMIT = 40  # BatchExecuteStatement accepts at most 40 statements
STATEMENT_NAME = "redshift-mcp"


# Session context variables: 'namespace.name', lower case.
_SESSION_VAR = re.compile(r"^[a-z_][a-z0-9_]*\.[a-z_][a-z0-9_]*$")

# Only at the start: an error may quote these words from the SQL or the data.
_PERMISSION_DENIED = re.compile(r"\s*(ERROR:\s*)?permission denied", re.IGNORECASE)


class QueryError(ToolFailure):
    """The statement reached Redshift and failed there.

    An internal failure by default: when the SQL of a fixed tool fails, that
    is a defect, and the database's error text stays in the server log. A
    tool that runs SQL written by the model turns it into InvalidInput so the
    model can read the error and correct its SQL (see tools/explore.py).
    """


class QueryTimeout(QueryError):
    category = "try_again_later"


class PermissionDenied(QueryError):
    """The database refused: the signed-in database user may not read this.

    The database's text names the object, which is news to the user of a
    fixed tool, so it travels as `detail`.
    """

    category = "not_allowed"


@dataclass
class QueryResult(Result):
    """A Result plus the column types. Its source_ref is the Data API id of the batch."""

    column_types: list[str] = field(default_factory=list)


def _convert(cell: dict, type_name: str) -> Any:
    """One Data API Field -> Python value."""
    if cell.get("isNull"):
        return None
    if "longValue" in cell:
        return cell["longValue"]
    if "doubleValue" in cell:
        return cell["doubleValue"]
    if "booleanValue" in cell:
        return cell["booleanValue"]
    if "stringValue" in cell:
        value = cell["stringValue"]
        if type_name in ("numeric", "decimal"):
            try:
                return Decimal(value)
            except ArithmeticError:
                return value
        return value
    if "blobValue" in cell:
        return bytes(cell["blobValue"])
    return None


def _bind(params: Mapping[str, Any]) -> list[dict]:
    """Values as Data API parameters. They travel as text, so cast in SQL where the type matters."""
    for name, value in params.items():
        # The Data API has no parameter for NULL or for a list. As text they would
        # become 'None' or "['a', 'b']", match nothing and look like an empty result.
        if not isinstance(value, (str, int, float, Decimal, date)):  # bool is an int, datetime is a date
            raise TypeError(
                f"parameter :{name} is {type(value).__name__}, which cannot be bound. For an optional filter use a second "
                "SQL template, or an agreed value such as 'ALL' that the SQL tests for; for a list use one parameter per value"
            )
        if value == "":  # the Data API refuses it, with an error the model would not get to see
            raise InvalidInput(f"parameter {name!r} is empty; give it a value")
    return [{"name": k, "value": v if isinstance(v, str) else str(v)} for k, v in params.items()]


class DataApi:
    """One connection target. Creating it checks nothing about the database user.

    Get one from open_api(settings) or default_api() in redshift/__init__.py:
    they also refuse to serve as a database superuser.
    """

    def __init__(self, settings: Settings, *, client=None):
        settings.validate()
        self.settings = settings
        if client is None:
            client = settings.session().client(
                "redshift-data",
                config=Config(retries={"mode": "standard", "max_attempts": 5}),
            )
            _shield_statement_error(client)
        self.client = client

    # ---- low level: the three Data API steps -------------------------------

    def submit_batch(self, sqls: list[str], params: dict[str, Any] | None = None, name: str = STATEMENT_NAME) -> str:
        """Run several statements in one call, as one transaction and one database session.

        Parameters are shared by all statements of the batch, and each one
        has to be used by at least one of them.
        """
        if not 1 <= len(sqls) <= BATCH_LIMIT:
            raise ValueError(f"A batch takes 1..{BATCH_LIMIT} statements, got {len(sqls)}")
        kwargs = dict(self.settings.target(), Sqls=sqls, StatementName=name[:500])
        if params:
            kwargs["Parameters"] = _bind(params)
        return self.client.batch_execute_statement(**kwargs)["Id"]

    def wait(self, statement_id: str, timeout_s: int | None = None) -> dict:
        """Poll DescribeStatement until terminal. Cancels the statement on timeout."""
        deadline = time.monotonic() + (self.settings.timeout_s if timeout_s is None else timeout_s)
        delay = 0.15
        while True:
            desc = self.client.describe_statement(Id=statement_id)
            status = desc["Status"]
            if status == "FINISHED":
                return desc
            if status in _TERMINAL:
                message = _error_of(desc)
                if _PERMISSION_DENIED.match(message):
                    raise PermissionDenied("the database does not let this server read that data", detail=message, source_ref=statement_id)
                raise QueryError(message, source_ref=statement_id)
            if time.monotonic() >= deadline:
                try:
                    self.client.cancel_statement(Id=statement_id)
                except Exception:  # already finished or not cancellable
                    pass
                raise QueryTimeout(f"Statement {statement_id} cancelled after timeout", source_ref=statement_id)
            time.sleep(delay)
            delay = min(delay * 1.4, 1.0)

    def fetch(self, statement_id: str, limit: int, token: str | None = None, types: list[str] | None = None) -> QueryResult:
        """Up to `limit` rows of a finished statement, starting at `token`.

        At most about HARD_MAX_ROWS are read now; `more` of the result reads
        on from there. The Data API keeps a result for 24 hours.
        """
        result = QueryResult(source_ref=statement_id, column_types=types or [])
        while True:
            kwargs = {"Id": statement_id}
            if token:
                kwargs["NextToken"] = token
            page = self.client.get_statement_result(**kwargs)
            if not result.column_types:
                meta = page.get("ColumnMetadata", [])
                result.columns = [c.get("label") or c.get("name", "") for c in meta]
                result.column_types = [c.get("typeName", "") for c in meta]
            for record in page.get("Records", [])[: limit - len(result.rows)]:
                result.rows.append([_convert(cell, t) for cell, t in zip(record, result.column_types)])
            token = page.get("NextToken")
            left = limit - len(result.rows)
            if not token or left <= 0:
                return result
            if len(result.rows) >= HARD_MAX_ROWS:
                result.more = partial(self.fetch, statement_id, left, token, result.column_types)
                return result

    # ---- high level --------------------------------------------------------

    def read_only(
        self,
        sql: str,
        params: dict[str, Any] | None = None,
        *,
        session_vars: Mapping[str, str] | None = None,
        max_rows: int | None = None,
        name: str = STATEMENT_NAME + ":query",
        timeout_s: int | None = None,
    ) -> QueryResult:
        """Run one statement that must not change anything.

        The statement passes the guard, then runs between BEGIN READ ONLY and
        ROLLBACK in a single Data API batch, so even a statement the guard
        misjudged cannot persist anything. Use it for SQL from an untrusted
        author (a person or an LLM) and for SQL templates alike.

        max_rows      most rows to hand out in all, never above REDSHIFT_MCP_MAX_ROWS.
                      The result holds the first ones; `more` reads the rest.
        params        values for `:name` placeholders, bound on the server:
                      text, numbers, booleans and dates. None, lists and empty text are refused.
        session_vars  session context variables to set before the statement,
                      e.g. {"app.user_id": caller.user_id}. A row-level
                      security policy can read them with current_setting()
                      and filter to that user. They are set for this one
                      transaction only: the batch is its own database
                      session, so nothing carries over to the next call.
        """
        stmt = guard.check_read_only(sql)
        bound = dict(params or {})
        setters = []
        for i, (var, value) in enumerate((session_vars or {}).items()):
            if not _SESSION_VAR.match(var):
                raise ValueError(f"Not a valid session variable name: {var!r}. Use 'namespace.name' in lower case.")
            key = f"session_var_{i}"
            if key in bound:
                raise ValueError(f"The parameter name {key!r} is reserved for session variables")
            bound[key] = value
            # The name is validated above and written by the tool author, not
            # the model; the value is bound. TRUE = for this transaction only.
            setters.append(f"SELECT set_config('{var}', :{key}, TRUE)")
        sid = self.submit_batch(["BEGIN READ ONLY", *setters, stmt, "ROLLBACK"], bound, name)
        desc = self.wait(sid, timeout_s)
        sub = desc["SubStatements"][1 + len(setters)]
        result = self._result(sub["Id"], sub, max_rows)
        # The id of the whole batch, as for a failure: describe-statement gives
        # the Redshift query ids only for the batch, not for a statement in it.
        result.source_ref = sid
        return result

    def ensure_not_superuser(self) -> None:
        """Refuse to serve as a database superuser.

        A superuser ignores every GRANT, so the schema-level restriction (the
        real security boundary) would not apply. This happens more easily than
        it sounds: Redshift Serverless signs an IAM administrator in as a
        superuser when no narrower role is assumed first. Only a clear "no"
        passes; an answer that says nothing either way is refused too.
        """
        if self.settings.allow_superuser:
            return
        result = self.read_only(
            "SELECT current_user, usesuper FROM pg_user WHERE usename = current_user",
            name=STATEMENT_NAME + ":whoami",
        )
        if result.rows and result.rows[0][1] is False:
            return
        if result.rows and result.rows[0][1] is True:
            found = f"The database user {result.rows[0][0]!r} is a superuser, so GRANT-based restrictions do not apply to it."
        else:
            found = "Could not confirm that the database user is not a superuser."
        raise ConfigError(
            f"{found} Point the server at a least-privilege identity (REDSHIFT_MCP_ROLE_ARN, "
            "REDSHIFT_MCP_DB_USER or REDSHIFT_MCP_SECRET_ARN), or set REDSHIFT_MCP_ALLOW_SUPERUSER=1 "
            "to accept the risk."
        )

    def _result(self, statement_id: str, desc: dict, max_rows: int | None) -> QueryResult:
        if not desc.get("HasResultSet"):
            return QueryResult(source_ref=statement_id)
        ceiling = self.settings.max_rows
        result = self.fetch(statement_id, ceiling if max_rows is None else min(max_rows, ceiling))
        result.total_rows = max(int(desc.get("ResultRows", 0)), len(result.rows))
        return result


# Service-level name on purpose: botocore runs handlers of the more specific
# event name first, and the handler we need to bracket is registered here.
_EVENT = "response-received.redshift-data"
_STASH = "_redshift_mcp_statement_error"


def _shield_statement_error(client) -> None:
    """Keep a failed statement's error text away from botocore's auth handler.

    DescribeStatement returns the SQL error of a failed statement in a
    top-level string field named `Error`. botocore (seen in 1.45.3) has a
    response handler that assumes any top-level `Error` is its own
    {"Code": ...} structure and raises AttributeError on a string, so every
    failed statement would crash instead of reporting its SQL error. Move the
    field aside before that handler runs and put it back afterwards. Harmless
    on botocore versions without the problem.
    """
    events = client.meta.events

    def stash(parsed_response, **_):
        if isinstance(parsed_response, dict) and isinstance(parsed_response.get("Error"), str):
            parsed_response[_STASH] = parsed_response.pop("Error")

    def restore(parsed_response, **_):
        if isinstance(parsed_response, dict) and _STASH in parsed_response:
            parsed_response["Error"] = parsed_response.pop(_STASH)

    events.register_first(_EVENT, stash)
    events.register_last(_EVENT, restore)


def _error_of(desc: dict) -> str:
    """Most specific error available: the failing sub-statement first."""
    for sub in desc.get("SubStatements", []):
        if sub.get("Status") in ("FAILED", "ABORTED") and sub.get("Error"):
            return sub["Error"]
    return desc.get("Error") or f"Statement {desc.get('Status', 'FAILED')}"


_SIGN_IN_AGAIN = {
    "CredentialRetrievalError",
    "NoCredentialsError",
    "PartialCredentialsError",
    "ExpiredToken",
    "ExpiredTokenException",
}
_THROTTLED = {"ThrottlingException", "Throttling", "TooManyRequestsException", "ActiveStatementsExceededException"}


def translate_aws_error(exc: BaseException) -> ToolFailure | None:
    """Sort AWS SDK failures into the framework's categories (see core/errors.py).

    Anything not recognised here stays an internal failure: the model gets a
    reference id and the AWS error goes to the server log.
    """
    if not isinstance(exc, (ClientError, BotoCoreError)):
        return None
    code = exc.response.get("Error", {}).get("Code", "") if isinstance(exc, ClientError) else type(exc).__name__
    if code in _SIGN_IN_AGAIN:
        # Nothing the model can fix by retrying: the person has to renew their login.
        return SetupRequired(
            f"AWS credentials are missing or expired ({code}). Ask the user to sign in again "
            "on the machine that runs this server, then retry."
        )
    if code in _THROTTLED:
        return TryAgainLater(f"the data platform is busy ({code})")
    return None
