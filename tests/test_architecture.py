"""The layers only depend downwards, checked from the source.

    interfaces: server.py (MCP), web/ (dashboard), files.py (files for the user)
        -> services/ -> storage/ -> domain/

``__main__`` is the composition root and may import anything; ``demo`` seeds data through
the services; ``settings`` reads the environment. A shortcut across layers fails the build
instead of creeping in, and so does a new module nobody gave rules to.
"""

import ast
from pathlib import Path

import pytest

PACKAGE = Path(__file__).resolve().parent.parent / "src" / "job_tracker"

_INTERFACES = ("job_tracker.server", "job_tracker.web", "job_tracker.files")
_STARTUP = ("job_tracker.__main__", "job_tracker.settings", "job_tracker.demo")

# What each part must not import, by module prefix. Keys are packages or top-level modules.
FORBIDDEN: dict[str, tuple[str, ...]] = {
    "domain": (
        "job_tracker.storage",
        "job_tracker.services",
        *_INTERFACES,
        *_STARTUP,
        "mcp",
        "sqlite3",
        "os",
    ),
    "storage": ("job_tracker.services", *_INTERFACES, *_STARTUP, "mcp"),
    "services": (*_INTERFACES, *_STARTUP, "mcp", "sqlite3", "os"),
    # The interfaces reach the data only through the services.
    "web": ("job_tracker.storage", "job_tracker.server", *_STARTUP, "mcp", "sqlite3"),
    "server.py": ("job_tracker.storage", "job_tracker.web", *_STARTUP, "sqlite3"),
    "files.py": ("job_tracker", "mcp", "sqlite3"),
    "settings.py": (
        "job_tracker.storage",
        "job_tracker.services",
        *_INTERFACES,
        "job_tracker.demo",
        "mcp",
        "sqlite3",
    ),
    "demo.py": (*_INTERFACES, "job_tracker.settings", "mcp", "sqlite3"),
}
# May import anything: it wires the parts together.
COMPOSITION_ROOT = {"__main__.py", "__init__.py"}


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


def _modules(part: str) -> list[Path]:
    target = PACKAGE / part
    return sorted(target.rglob("*.py")) if target.is_dir() else [target]


@pytest.mark.parametrize("part", sorted(FORBIDDEN))
def test_layer_does_not_reach_upwards(part: str) -> None:
    modules = _modules(part)
    assert modules and all(m.exists() for m in modules), f"nothing found for {part}"
    violations = [
        f"{path.relative_to(PACKAGE)} imports {name}"
        for path in modules
        for name in sorted(_imports(path))
        if any(name == bad or name.startswith(f"{bad}.") for bad in FORBIDDEN[part])
    ]
    assert violations == []


def test_every_module_has_rules() -> None:
    known = set(FORBIDDEN) | COMPOSITION_ROOT
    parts = {p.name for p in PACKAGE.iterdir() if p.suffix == ".py" or (p / "__init__.py").exists()}
    assert parts - known == set(), "give the new module its rules in FORBIDDEN"


def test_the_relative_import_resolver_sees_upward_imports() -> None:
    # Guards the test itself: services do import storage, so it must be resolved as such.
    assert "job_tracker.storage" in _imports(PACKAGE / "services" / "context.py")
