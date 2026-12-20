"""MCP server: a thin layer that exposes the services as tools.

It turns arguments into service calls and results into JSON, and adds MCP-specific hints
(which tool to call next) to the domain's error messages.

    app.py          builds the server and registers the tools
    tools/          the tools, one class per service; each public method is a tool
    instructions.py what the model is told about the tracker as a whole
    errors.py       domain errors turned into tool errors, with hints
    schema.py       JSON schema helpers for tool arguments
"""

from .app import build_server

__all__ = ["build_server"]
