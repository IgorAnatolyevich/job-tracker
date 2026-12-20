"""What a set of tools is: a class whose public methods are the tools."""

from collections.abc import Callable
from typing import Any

from pydantic import BaseModel


def dump(model: BaseModel) -> dict[str, Any]:
    """A result as JSON-ready data."""
    return model.model_dump(mode="json")


class ToolSet:
    """Each public method of a subclass is one MCP tool.

    Its name, parameters and docstring are what the model sees. ``{name}`` placeholders in
    a docstring are filled in from the values the server passes, so limits and rules are
    quoted from where they are defined.
    """

    def tools(self) -> list[Callable[..., Any]]:
        return [
            getattr(self, name)
            for name, member in vars(type(self)).items()
            if callable(member) and not name.startswith("_")
        ]
