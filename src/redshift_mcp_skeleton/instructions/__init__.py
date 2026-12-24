"""What the server tells a model about itself: one text file per topic, sent when a client connects.

Responsible for the texts that hold for the whole server or for a whole toolset.
Not for the description of a single tool: that is the docstring of its function,
next to the parameters it describes.

    about.md       how to read results and failures; rarely changes
    explore.md     how to use the toolset `explore`
    examples.md    how to use the toolset `examples`
    data_rules.md  what to know about the data; an example, replace it with your
                   own by passing data_rules to server.main

server.py joins about, the enabled toolsets and the data rules, in this order.
The model reads every character of these files, so notes for people go here.
"""

from __future__ import annotations

from pathlib import Path

__all__ = ["load"]


def load(name: str) -> str:
    """The text of one file in this directory, e.g. load("about")."""
    return (Path(__file__).parent / f"{name}.md").read_text(encoding="utf-8")
