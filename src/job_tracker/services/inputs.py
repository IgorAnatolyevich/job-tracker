"""Describing invalid input, shared by the services and the interfaces."""

from pydantic import ValidationError


def format_validation_error(exc: ValidationError) -> str:
    """One line per problem, e.g. ``role: Field required``, joined with ``; ``."""
    parts = []
    for error in exc.errors():
        location = ".".join(map(str, error["loc"]))
        parts.append(f"{location}: {error['msg']}" if location else error["msg"])
    return "; ".join(parts)
