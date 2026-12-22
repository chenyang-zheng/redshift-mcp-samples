"""Data-access building blocks for Amazon Redshift.

Optional, and independent of each other: a tool function uses the ones that
fit how the data platform serves data, or none of them.

    DataApi        run SQL through the Redshift Data API (data_api.py)
      .read_only     guarded, in a read-only transaction; binds parameters;
                     can set session context variables for row-level security
      .execute       one trusted statement as-is
    SqlTemplates   reviewed SQL in .sql files with :name placeholders (templates.py)
    catalog        list readable tables, describe one (catalog.py)
    guard          the read-only statement check on its own (guard.py)
    default_api()  the DataApi of this server process, configured from the environment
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
    "translate_aws_error",
]


@lru_cache(maxsize=1)
def default_api() -> DataApi:
    """One client per server process, created on first use.

    A failure here (bad configuration, superuser identity) is not cached, so
    the next tool call checks again after the operator fixes the setup.
    """
    api = DataApi(Settings.from_env())
    api.ensure_not_superuser()
    return api
