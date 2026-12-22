"""Framework core: the tool contract and what happens around every tool call.

Responsible for the contract, caller identity, the shape and limits of
results, failure categories, audit and the convention checks. Not for getting
data: nothing here knows Redshift, AWS or any business. Start with
contract.py (what a tool is), then tooling.py (what happens around a call).

Other packages use the names below and the parameter types in params.py.
"""

from .caller import Caller, Identity, env_identity
from .contract import ConventionError, ToolSpec, spec_of, tool
from .errors import InvalidInput, NotAllowed, SetupRequired, ToolFailure, Translator, TryAgainLater
from .result import HARD_MAX_ROWS, Result, jsonable
from .tooling import Before, register

__all__ = [
    "Before",
    "Caller",
    "ConventionError",
    "HARD_MAX_ROWS",
    "Identity",
    "InvalidInput",
    "NotAllowed",
    "Result",
    "SetupRequired",
    "ToolFailure",
    "ToolSpec",
    "Translator",
    "TryAgainLater",
    "env_identity",
    "jsonable",
    "register",
    "spec_of",
    "tool",
]
