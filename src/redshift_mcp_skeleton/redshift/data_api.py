"""Redshift Data API client: submit -> poll -> page through the result.

The Data API is asynchronous and HTTPS-only, so nothing here needs a network
path into the VPC, a JDBC driver, or a connection pool. It works the same way
against a Redshift Serverless workgroup and a provisioned cluster; only the
connection arguments differ (see Settings.target).

Two ways to run a statement:

    read_only(sql, params, session_vars=...)   guarded, inside BEGIN READ ONLY ... ROLLBACK.
                                               For SQL a model wrote and for SQL templates.
    execute(sql, params)                       one trusted statement as-is (autocommit).

Both bind `:name` parameters on the server, so a value never becomes part of
the SQL text.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Mapping

from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from ..core.errors import SetupRequired, ToolFailure, TryAgainLater
from ..core.result import Result
from . import guard
from .config import ConfigError, Settings

_TERMINAL = {"FINISHED", "FAILED", "ABORTED"}
BATCH_LIMIT = 40  # BatchExecuteStatement accepts at most 40 statements
STATEMENT_NAME = "redshift-mcp"


# Session context variables: 'namespace.name', lower case.
_SESSION_VAR = re.compile(r"^[a-z_][a-z0-9_]*\.[a-z_][a-z0-9_]*$")


class QueryError(ToolFailure):
    """The statement reached Redshift and failed there.

    An internal failure by default: when the SQL of a fixed tool fails, that
    is a defect, and the database's error text stays in the server log. A
    tool that runs SQL written by the model turns it into InvalidInput so the
    model can read the error and correct its SQL (see tools/explore.py).
    """

    def __init__(self, message: str, statement_id: str | None = None):
        super().__init__(message)
        self.statement_id = statement_id


class QueryTimeout(QueryError):
    category = "try_again_later"


class PermissionDenied(QueryError):
    """The database refused: the signed-in database user may not read this."""

    category = "not_allowed"


@dataclass
class QueryResult(Result):
    """A Result plus what the Data API reported about the statement."""

    column_types: list[str] = field(default_factory=list)
    statement_id: str = ""
    duration_ms: int = 0  # execution time reported by Redshift
    elapsed_ms: int = 0   # wall clock including queueing and polling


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


class DataApi:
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

    def submit(self, sql: str, params: dict[str, Any] | None = None, name: str = STATEMENT_NAME) -> str:
        kwargs = dict(self.settings.target(), Sql=sql, StatementName=name[:500])
        if params:
            # Server-side binding of :name placeholders. Values travel as
            # strings, so cast in SQL where the type matters.
            kwargs["Parameters"] = [{"name": k, "value": str(v)} for k, v in params.items()]
        return self.client.execute_statement(**kwargs)["Id"]

    def submit_batch(self, sqls: list[str], params: dict[str, Any] | None = None, name: str = STATEMENT_NAME) -> str:
        """Run several statements in one call, as one transaction and one database session.

        Parameters are shared by all statements of the batch, and each one
        has to be used by at least one of them.
        """
        if not 1 <= len(sqls) <= BATCH_LIMIT:
            raise ValueError(f"A batch takes 1..{BATCH_LIMIT} statements, got {len(sqls)}")
        kwargs = dict(self.settings.target(), Sqls=sqls, StatementName=name[:500])
        if params:
            kwargs["Parameters"] = [{"name": k, "value": str(v)} for k, v in params.items()]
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
                kind = PermissionDenied if "permission denied" in message.lower() else QueryError
                raise kind(message, statement_id)
            if time.monotonic() >= deadline:
                try:
                    self.client.cancel_statement(Id=statement_id)
                except Exception:  # already finished or not cancellable
                    pass
                raise QueryTimeout(f"Statement {statement_id} cancelled after timeout", statement_id)
            time.sleep(delay)
            delay = min(delay * 1.4, 1.0)

    def fetch(self, statement_id: str, max_rows: int | None = None) -> tuple[list[str], list[str], list[list[Any]]]:
        """Page through GetStatementResult, stopping once max_rows are collected."""
        limit = self.settings.max_rows if max_rows is None else max_rows
        columns: list[str] = []
        types: list[str] = []
        rows: list[list[Any]] = []
        token: str | None = None
        while True:
            kwargs = {"Id": statement_id}
            if token:
                kwargs["NextToken"] = token
            page = self.client.get_statement_result(**kwargs)
            if not columns:
                meta = page.get("ColumnMetadata", [])
                columns = [c.get("label") or c.get("name", "") for c in meta]
                types = [c.get("typeName", "") for c in meta]
            for record in page.get("Records", []):
                if len(rows) >= limit:
                    return columns, types, rows
                rows.append([_convert(cell, t) for cell, t in zip(record, types)])
            token = page.get("NextToken")
            if not token:
                return columns, types, rows

    # ---- high level --------------------------------------------------------

    def execute(
        self,
        sql: str,
        params: dict[str, Any] | None = None,
        *,
        max_rows: int | None = None,
        name: str = STATEMENT_NAME,
        timeout_s: int | None = None,
    ) -> QueryResult:
        """Run one trusted statement as-is (autocommit), with optional :name parameters.

        For SQL text you wrote, with values bound server-side. Nothing stops
        this statement from writing, so never pass model-written SQL here;
        use read_only for that, and prefer read_only for templates too.
        """
        started = time.monotonic()
        sid = self.submit(sql, params, name)
        desc = self.wait(sid, timeout_s)
        return self._result(sid, desc, max_rows, started)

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

        params        values for `:name` placeholders, bound on the server.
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
        started = time.monotonic()
        sid = self.submit_batch(["BEGIN READ ONLY", *setters, stmt, "ROLLBACK"], bound, name)
        desc = self.wait(sid, timeout_s)
        sub = desc["SubStatements"][1 + len(setters)]
        return self._result(sub["Id"], sub, max_rows, started)

    def ensure_not_superuser(self) -> None:
        """Refuse to serve as a database superuser.

        A superuser ignores every GRANT, so the schema-level restriction (the
        real security boundary) would not apply. This happens more easily than
        it sounds: Redshift Serverless signs an IAM administrator in as a
        superuser when no narrower role is assumed first.
        """
        if self.settings.allow_superuser:
            return
        result = self.read_only(
            "SELECT current_user, usesuper FROM pg_user WHERE usename = current_user",
            name=STATEMENT_NAME + ":whoami",
        )
        if result.rows and result.rows[0][1]:
            raise ConfigError(
                f"The database user {result.rows[0][0]!r} is a superuser, so GRANT-based restrictions "
                "do not apply to it. Point the server at a least-privilege identity (REDSHIFT_MCP_ROLE_ARN, "
                "REDSHIFT_MCP_DB_USER or REDSHIFT_MCP_SECRET_ARN), or set REDSHIFT_MCP_ALLOW_SUPERUSER=1 "
                "to accept the risk."
            )

    def _result(self, statement_id: str, desc: dict, max_rows: int | None, started: float) -> QueryResult:
        result = QueryResult(
            statement_id=statement_id,
            duration_ms=int(desc.get("Duration", 0) / 1_000_000),
            total_rows=max(int(desc.get("ResultRows", 0)), 0),
        )
        if desc.get("HasResultSet"):
            result.columns, result.column_types, result.rows = self.fetch(statement_id, max_rows)
            result.total_rows = max(result.total_rows, len(result.rows))
        result.elapsed_ms = int((time.monotonic() - started) * 1000)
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
