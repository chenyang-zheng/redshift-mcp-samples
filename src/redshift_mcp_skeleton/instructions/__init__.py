"""What the server tells a model about itself, sent when a client connects.

The texts for X.py are in instructions/X.py:

    server.py          instructions/server.py
    tools/explore.py   instructions/tools/explore.py
    tools/examples.py  instructions/tools/examples.py

Responsible for texts about the whole server or a whole toolset. Not for the
description of a single tool: that is the docstring of its function, next to
the parameters it describes. Only the strings reach the model, comments do not.
"""
