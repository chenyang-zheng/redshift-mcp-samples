"""SQL scanning and the read-only statement guard.

This is the first of three independent layers that keep a data consumer
read-only:

  1. this guard      - one statement, must start with SELECT/WITH/SHOW/EXPLAIN,
                       no write/DDL/session keywords anywhere outside literals
  2. the transaction - free-form SQL runs inside BEGIN READ ONLY ... ROLLBACK
  3. the database    - the database user the server signs in as only has
                       SELECT on the schemas you chose to expose

Layer 3 is the real security boundary. This guard exists to fail early with a
clear message, and it fails closed: anything it cannot parse is rejected.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

MAX_SQL_CHARS = 100_000  # Data API limit is 100 KB per statement

_ALLOWED_FIRST = {"SELECT", "WITH", "SHOW", "EXPLAIN"}

_DENIED_KEYWORDS = {
    # DML / DDL
    "INSERT", "UPDATE", "DELETE", "MERGE", "CREATE", "ALTER", "DROP", "TRUNCATE",
    "INTO",  # SELECT ... INTO creates a table
    # privileges, bulk I/O, procedures, maintenance
    "GRANT", "REVOKE", "COPY", "UNLOAD", "CALL", "VACUUM", "ANALYZE", "COMMENT", "REFRESH",
    # session / transaction / cursor control
    "SET", "RESET", "PREPARE", "EXECUTE", "DEALLOCATE", "DECLARE", "FETCH", "CLOSE",
    "CANCEL", "LOCK", "BEGIN", "START", "COMMIT", "ROLLBACK", "ABORT", "USE",
}

_DENIED_FUNCTIONS = {
    "SET_CONFIG", "PG_CANCEL_BACKEND", "PG_TERMINATE_BACKEND",
    "CHANGE_QUERY_PRIORITY", "CHANGE_SESSION_PRIORITY", "CHANGE_USER_PRIORITY",
}

_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_$]*")
_DOLLAR_TAG = re.compile(r"\$[A-Za-z_]*\$")


class GuardError(ValueError):
    """The SQL was rejected before being sent to Redshift."""


@dataclass(frozen=True)
class Statement:
    text: str      # the statement as written, without the trailing semicolon
    skeleton: str  # same, with comments and quoted content blanked out

    @property
    def words(self) -> list[str]:
        return [w.upper() for w in _WORD.findall(self.skeleton)]


def scan(sql: str) -> list[Statement]:
    """Split SQL into statements, tracking comments, strings and identifiers.

    Semicolons inside string literals, quoted identifiers, dollar-quoted
    strings and comments do not split. Unterminated constructs raise.
    """
    out: list[Statement] = []
    text: list[str] = []
    skel: list[str] = []
    i, n = 0, len(sql)
    has_code = False  # comments before a statement's first token are not part of it

    def flush() -> None:
        nonlocal has_code
        t, s = "".join(text).strip(), "".join(skel)
        if s.strip():  # comment-only / empty statements are dropped
            out.append(Statement(t, s))
        text.clear()
        skel.clear()
        has_code = False

    while i < n:
        ch = sql[i]
        two = sql[i : i + 2]

        if two == "--":
            j = sql.find("\n", i)
            j = n if j < 0 else j
            if has_code:
                text.append(sql[i:j])
            skel.append(" ")
            i = j
        elif two == "/*":
            depth, j = 1, i + 2
            while j < n and depth:
                if sql[j : j + 2] == "/*":
                    depth, j = depth + 1, j + 2
                elif sql[j : j + 2] == "*/":
                    depth, j = depth - 1, j + 2
                else:
                    j += 1
            if depth:
                raise GuardError("Unterminated /* comment")
            if has_code:
                text.append(sql[i:j])
            skel.append(" ")
            i = j
        elif ch == "'":
            j = i + 1
            while True:
                if j >= n:
                    raise GuardError("Unterminated string literal")
                if sql[j] == "\\":
                    k = j
                    while k < n and sql[k] == "\\":
                        k += 1
                    # An odd run of backslashes right before a quote reads
                    # differently depending on whether backslash escapes are
                    # on. Refuse rather than guess which way Redshift reads it.
                    if k < n and sql[k] == "'" and (k - j) % 2 == 1:
                        raise GuardError("Ambiguous backslash before a quote in a string literal; use '' to escape quotes")
                    j = k
                elif sql[j] == "'":
                    if sql[j + 1 : j + 2] == "'":
                        j += 2
                    else:
                        j += 1
                        break
                else:
                    j += 1
            text.append(sql[i:j])
            skel.append("''")
            has_code = True
            i = j
        elif ch == '"':
            j = i + 1
            while True:
                if j >= n:
                    raise GuardError("Unterminated quoted identifier")
                if sql[j] == '"':
                    if sql[j + 1 : j + 2] == '"':
                        j += 2
                    else:
                        j += 1
                        break
                else:
                    j += 1
            text.append(sql[i:j])
            skel.append('""')
            has_code = True
            i = j
        elif ch == "$" and (m := _DOLLAR_TAG.match(sql, i)):
            tag = m.group(0)
            end = sql.find(tag, m.end())
            if end < 0:
                raise GuardError("Unterminated dollar-quoted string")
            j = end + len(tag)
            text.append(sql[i:j])
            skel.append("''")
            has_code = True
            i = j
        elif ch == ";":
            flush()
            i += 1
        else:
            text.append(ch)
            skel.append(ch)
            has_code = has_code or not ch.isspace()
            i += 1

    flush()
    return out


def split_statements(sql: str) -> list[str]:
    """Statements of a trusted SQL file, in order (used by setup, not by consumers)."""
    return [s.text for s in scan(sql)]


def check_read_only(sql: str) -> str:
    """Return the single read-only statement in `sql`, or raise GuardError."""
    if not sql or not sql.strip():
        raise GuardError("Empty SQL")
    if len(sql) > MAX_SQL_CHARS:
        raise GuardError(f"SQL longer than {MAX_SQL_CHARS} characters")

    statements = scan(sql)
    if len(statements) != 1:
        raise GuardError(f"Exactly one statement is allowed, found {len(statements)}")
    stmt = statements[0]

    words = stmt.words
    if not words or words[0] not in _ALLOWED_FIRST:
        first = words[0] if words else "?"
        raise GuardError(f"Only SELECT / WITH / SHOW / EXPLAIN are allowed, got {first}")

    denied = sorted(set(words) & _DENIED_KEYWORDS)
    if denied:
        raise GuardError(
            f"Keyword not allowed in a read-only query: {', '.join(denied)}. "
            'If this is a column or table name, wrap it in double quotes.'
        )

    funcs = sorted(set(words) & _DENIED_FUNCTIONS)
    if funcs:
        raise GuardError(f"Function not allowed in a read-only query: {', '.join(funcs)}")

    return stmt.text


def referenced_relations(sql: str) -> list[str]:
    """Lower-cased relation names after FROM / JOIN (best effort, for freshness hints)."""
    names: list[str] = []
    for stmt in scan(sql):
        for m in re.finditer(r"\b(?:FROM|JOIN)\s+([A-Za-z_][\w$]*(?:\.[A-Za-z_][\w$]*)?)", stmt.skeleton, re.IGNORECASE):
            name = m.group(1).lower()
            if name not in names:
                names.append(name)
    return names
