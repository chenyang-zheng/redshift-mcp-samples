"""SQL templates: reviewed SQL in .sql files, with `:name` placeholders.

A template fixes the business definition of a figure. The SQL is written and
reviewed once; a tool only supplies values, which the Data API binds on the
server, so a value can never change the shape of the statement.

    SQL = SqlTemplates(Path(__file__).parent / "sql")
    api.read_only(SQL.get("top_customers"), {"top_n": 10})

Every template is checked when it is first loaded: it has to be a single
read-only statement. A missing or refused template is a defect of the server,
so it raises ValueError (an internal failure). `placeholders(name)` lists the
parameters a template expects.
The check reads a placeholder like any other word, so one named after a
keyword it denies (`:start`, `:set`, ...) is refused; name it `:start_date`.
"""

from __future__ import annotations

import re
from pathlib import Path

from . import guard

_NAME = re.compile(r"^[a-z][a-z0-9_]*$")
_PLACEHOLDER = re.compile(r"(?<!:):([A-Za-z_]\w*)")


class SqlTemplates:
    def __init__(self, directory: Path | str):
        self.directory = Path(directory)
        self._loaded: dict[str, tuple[str, frozenset[str]]] = {}

    def names(self) -> list[str]:
        return sorted(p.stem for p in self.directory.glob("*.sql"))

    def get(self, name: str) -> str:
        """The SQL of one template, after the read-only check."""
        return self._load(name)[0]

    def placeholders(self, name: str) -> frozenset[str]:
        return self._load(name)[1]

    def _load(self, name: str) -> tuple[str, frozenset[str]]:
        if name not in self._loaded:
            if not _NAME.match(name):
                raise ValueError(f"Not a valid template name: {name!r}")
            path = self.directory / f"{name}.sql"
            if not path.is_file():
                raise ValueError(f"No SQL template named {name!r} in {self.directory}")
            try:
                sql = guard.check_read_only(path.read_text(encoding="utf-8"))
            except guard.GuardError as e:
                # The author's mistake, not the model's: do not blame the arguments.
                raise ValueError(f"SQL template {name!r}: {e}") from None
            # Placeholders are looked for outside string literals and comments.
            used = frozenset(_PLACEHOLDER.findall(guard.scan(sql)[0].skeleton))
            self._loaded[name] = (sql, used)
        return self._loaded[name]
