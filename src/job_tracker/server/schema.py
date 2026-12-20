"""JSON schema helpers for tool arguments."""

from typing import Annotated, Any

from pydantic import BaseModel, WithJsonSchema

from ..domain.models import ImportItem


def inline_schema(model: type[BaseModel]) -> dict[str, Any]:
    """The model's JSON schema with its $defs inlined, to embed inside another schema."""
    schema = model.model_json_schema()
    defs = schema.pop("$defs", {})

    def resolve(node: Any) -> Any:
        if isinstance(node, dict):
            ref = node.get("$ref")
            if isinstance(ref, str) and ref.startswith("#/$defs/"):
                return resolve(defs[ref.removeprefix("#/$defs/")])
            return {key: resolve(value) for key, value in node.items()}
        if isinstance(node, list):
            return [resolve(item) for item in node]
        return node

    resolved: dict[str, Any] = resolve(schema)
    return resolved


# Import items are validated one by one in the service (see services/imports.py), so the tool
# takes plain objects; it still advertises the item schema, so the model knows the fields.
ImportItemArg = Annotated[dict[str, Any], WithJsonSchema(inline_schema(ImportItem))]
