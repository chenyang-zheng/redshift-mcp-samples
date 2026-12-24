"""Toolsets: groups of tools a deployment switches on or off as a whole.

Responsible for turning the building blocks of `redshift` into tools a model
can use. Not for how data is fetched, nor for what happens around a call.

Each module here is one toolset. It exposes TOOLS (functions declared with
@tool) and INSTRUCTIONS (what the model should know to use them, kept in
instructions/). server.py lists the toolsets that exist; REDSHIFT_MCP_TOOLSETS
picks the ones to serve.
"""
