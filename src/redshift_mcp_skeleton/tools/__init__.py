"""Toolsets: groups of tools a deployment switches on or off as a whole.

Each module here is one toolset. It exposes TOOLS (functions declared with
@tool) and INSTRUCTIONS (what the model should know to use them). server.py
lists the toolsets that exist; REDSHIFT_MCP_TOOLSETS picks the ones to serve.
"""
