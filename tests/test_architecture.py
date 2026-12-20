"""The layers only depend downwards: server, web -> services -> storage -> domain.

Checked from the source, so a shortcut across layers fails the build instead of creeping in.
"""

import ast
from pathlib import Path

import pytest

PACKAGE = Path(__file__).resolve().parent.parent / "src" / "job_tracker"

# What each layer must not import, by module prefix.
FORBIDDEN = {
    "domain": (
        "job_tracker.storage",
        "job_tracker.services",
        "job_tracker.server",
        "job_tracker.web",
        "mcp",
        "sqlite3",
    ),
    "storage": ("job_tracker.services", "job_tracker.server", "job_tracker.web", "mcp"),
    "services": ("job_tracker.server", "job_tracker.web", "mcp", "sqlite3", "os"),
    # The dashboard only reads through the services, like the MCP server.
    "web": ("job_tracker.storage", "job_tracker.server", "mcp", "sqlite3"),
}


def _imports(path: Path) -> set[str]:
    """Absolute names of everything the module imports."""
    package = ".".join(path.relative_to(PACKAGE.parent).with_suffix("").parts[:-1])
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package.rsplit(".", node.level - 1)[0] if node.level > 1 else package
                module = f"{base}.{node.module}" if node.module else base
            else:
                module = node.module or ""
            found.add(module)
            found.update(f"{module}.{alias.name}" for alias in node.names)
    return found


@pytest.mark.parametrize("layer", sorted(FORBIDDEN))
def test_layer_does_not_reach_upwards(layer: str) -> None:
    modules = sorted((PACKAGE / layer).glob("*.py"))
    assert modules, f"no modules found in {layer}"
    violations = [
        f"{path.name} imports {name}"
        for path in modules
        for name in sorted(_imports(path))
        if any(name == bad or name.startswith(f"{bad}.") for bad in FORBIDDEN[layer])
    ]
    assert violations == []


def test_the_relative_import_resolver_sees_upward_imports() -> None:
    # Guards the test itself: services do import storage, so it must be resolved as such.
    assert "job_tracker.storage" in _imports(PACKAGE / "services" / "context.py")
