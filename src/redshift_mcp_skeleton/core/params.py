"""Parameter types that validate themselves.

Use these (or your own, built the same way) as the type annotations of tool
parameters. The MCP SDK turns them into the JSON schema the model sees and
rejects a value that does not fit before the tool function runs, so a bad
value never reaches the data platform.

For a fixed set of values, annotate with typing.Literal:

    Region = Literal["North", "South"]
"""

from __future__ import annotations

from typing import Annotated

from pydantic import Field

Month = Annotated[str, Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$", description="A month as YYYY-MM, e.g. 2026-03")]
Year = Annotated[int, Field(ge=2000, le=2100, description="A four-digit year")]
TopN = Annotated[int, Field(ge=1, le=100, description="How many entries to return, 1-100")]
ShortText = Annotated[str, Field(min_length=1, max_length=100)]
