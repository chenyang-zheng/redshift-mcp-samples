"""Who a tool call is made on behalf of.

The caller is established by the server, from a source the model cannot
influence, and handed to the tool function. It is never a tool argument: an
identifier the model can type is an identifier the model can change.

An identity source is any function that returns the Caller of the current
call, or None when there is none. This module ships the one that fits a
local stdio server, where the person who starts the process is the caller:
`env_identity` reads REDSHIFT_MCP_CALLER_ID from the process environment,
which the MCP host configuration sets and the model cannot.

A server that many people share needs a different source: one that verifies
the credential on each request (for example the token an API gateway
forwards) and builds the Caller from the verified claims. Until such a
source is in place, a tool that asks for a Caller refuses to run.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Callable, Mapping

from .errors import SetupRequired

ENV_CALLER_ID = "REDSHIFT_MCP_CALLER_ID"
_USER_ID = re.compile(r"^[A-Za-z0-9_.@:\-]{1,128}$")


@dataclass(frozen=True)
class Caller:
    user_id: str
    # Verified attributes of the caller (for example claims of a token), for
    # identity sources that have them.
    claims: Mapping[str, str] = field(default_factory=dict)


Identity = Callable[[], "Caller | None"]


def env_identity(env: Mapping[str, str] | None = None) -> Identity:
    """Identity source for a local, single-user server."""
    env = os.environ if env is None else env

    def identity() -> Caller | None:
        user_id = (env.get(ENV_CALLER_ID) or "").strip()
        if not user_id:
            return None
        if not _USER_ID.match(user_id):
            raise SetupRequired(
                f"{ENV_CALLER_ID} must be 1-128 characters of letters, digits and _ . @ : -"
            )
        return Caller(user_id)

    return identity
