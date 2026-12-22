"""Data-access building blocks for Amazon Redshift.

Responsible for connecting, running statements read-only and looking up what
can be read. Not for tools: nothing here knows the MCP protocol or which tool
is asking. Optional, and independent of each other: a tool function uses the
ones that fit how the data platform serves data, or none of them.

    DataApi        run SQL through the Redshift Data API (data_api.py)
      .read_only     guarded, in a read-only transaction; binds parameters;
                     can set session context variables for row-level security
    SqlTemplates   reviewed SQL in .sql files with :name placeholders (templates.py)
    catalog        list readable tables, describe one (catalog.py)
    guard          the read-only statement check on its own (guard.py)
    open_api(settings)   a DataApi whose database user is known not to be a superuser
    default_api()        the one of this server process, configured from the environment
"""

from __future__ import annotations

from functools import lru_cache

from .config import ConfigError, Settings
from .data_api import DataApi, PermissionDenied, QueryError, QueryResult, QueryTimeout, translate_aws_error
from .guard import GuardError
from .templates import SqlTemplates

__all__ = [
    "ConfigError",
    "DataApi",
    "GuardError",
    "PermissionDenied",
    "QueryError",
    "QueryResult",
    "QueryTimeout",
    "Settings",
    "SqlTemplates",
    "default_api",
    "open_api",
    "translate_aws_error",
]


def open_api(settings: Settings) -> DataApi:
    """Connect, and refuse a database superuser. Use it for a second Redshift as well."""
    api = DataApi(settings)
    api.ensure_not_superuser()
    return api


@lru_cache(maxsize=1)
def default_api() -> DataApi:
    """One client per server process, created on first use.

    A failure here (bad configuration, superuser identity) is not cached, so
    the next tool call checks again after the operator fixes the setup.
    """
    return open_api(Settings.from_env())
