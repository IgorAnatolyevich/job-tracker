"""Local-first job application tracker, exposed as an MCP server."""

from importlib.metadata import PackageNotFoundError, version

try:
    # Read from the installed package, so it cannot fall behind pyproject.toml.
    __version__ = version("job-tracker-mcp")
except PackageNotFoundError:  # run from a source checkout that is not installed
    __version__ = "0+unknown"
