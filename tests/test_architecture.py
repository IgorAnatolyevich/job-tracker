"""The layers only depend downwards, checked from the source.

    interfaces: server/ (MCP), web/ (dashboard), files.py (files for the user)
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
    "server": ("job_tracker.storage", "job_tracker.web", *_STARTUP, "sqlite3"),
    "files.py": ("job_tracker", "mcp", "sqlite3"),
    "settings.py": (
        "job_tracker.storage",
        "job_tracker.services",
        *_INTERFACES,
        "job_tracker.demo",
        "mcp",
        "sqlite3",
    ),
    "demo": (*_INTERFACES, "job_tracker.settings", "mcp", "sqlite3"),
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


def _raised(path: Path) -> set[str]:
    """Names of the exceptions the module raises."""
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call):
            func = node.exc.func
            if isinstance(func, ast.Name):
                found.add(func.id)
    return found


# Breaking a business rule is decided in the domain. The layers above may refuse a bad
# argument of their own API (InvalidInputError), but never decide what is allowed.
RULE_ERRORS = {"NotAllowedError", "InvalidTransitionError", "DuplicateApplicationError"}
RULE_ERRORS_ALLOWED_IN = {
    # Finding the duplicate takes a query, so the service asks storage and refuses.
    ("services", "applications.py"): {"DuplicateApplicationError"},
}


def test_only_the_domain_decides_what_is_allowed() -> None:
    violations = []
    for path in sorted(PACKAGE.rglob("*.py")):
        layer = path.relative_to(PACKAGE).parts[0]
        if layer == "domain":
            continue
        allowed = RULE_ERRORS_ALLOWED_IN.get((layer, path.name), set())
        for name in sorted((_raised(path) & RULE_ERRORS) - allowed):
            violations.append(f"{path.relative_to(PACKAGE)} raises {name}")
    assert violations == []


# Domain modules with nothing to test on their own: the error types and the limits.
UNTESTED_DOMAIN = {"__init__", "errors", "limits"}


def test_every_domain_module_has_its_own_tests() -> None:
    tests = PACKAGE.parent.parent / "tests" / "domain"
    modules = {p.stem for p in (PACKAGE / "domain").glob("*.py")} - UNTESTED_DOMAIN
    missing = sorted(m for m in modules if not (tests / f"test_{m}.py").exists())
    assert missing == [], "the rules are tested where they live, not only through services"


# Data, not logic: the demo search is one long literal.
LONG_ALLOWED = {("demo", "script.py", "script")}
MAX_FUNCTION_LINES = 40


def test_every_module_and_class_says_what_it_is_for() -> None:
    missing = []
    for path in sorted(PACKAGE.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        name = path.relative_to(PACKAGE)
        if tree.body and not ast.get_docstring(tree):
            missing.append(str(name))
        missing += [
            f"{name}: {node.name}"
            for node in ast.walk(tree)
            if isinstance(node, ast.ClassDef) and not ast.get_docstring(node)
        ]
    assert missing == []


def test_functions_are_short_enough_to_read_at_once() -> None:
    long = []
    for path in sorted(PACKAGE.rglob("*.py")):
        parts = path.relative_to(PACKAGE).parts
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            body_lines = (node.end_lineno or node.lineno) - node.body[0].lineno + 1
            if body_lines > MAX_FUNCTION_LINES and (parts[0], path.name, node.name) not in (
                LONG_ALLOWED
            ):
                long.append(f"{path.relative_to(PACKAGE)}: {node.name} ({body_lines} lines)")
    assert long == []


# pylint's limit for a class's public methods; a class past it does too many things.
MAX_PUBLIC_METHODS = 20


def test_no_class_does_too_many_things() -> None:
    crowded = []
    for path in sorted(PACKAGE.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ClassDef):
                public = [
                    item.name
                    for item in node.body
                    if isinstance(item, ast.FunctionDef) and not item.name.startswith("_")
                ]
                if len(public) > MAX_PUBLIC_METHODS:
                    crowded.append(f"{path.relative_to(PACKAGE)}: {node.name} ({len(public)})")
    assert crowded == []


def test_no_private_name_is_imported_from_another_module() -> None:
    found = [
        f"{path.relative_to(PACKAGE)} imports {alias.name} from {node.module}"
        for path in sorted(PACKAGE.rglob("*.py"))
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
        if alias.name.startswith("_") and not alias.name.startswith("__")
    ]
    assert found == []


def test_the_relative_import_resolver_sees_upward_imports() -> None:
    # Guards the test itself: services do import storage, so it must be resolved as such.
    assert "job_tracker.storage" in _imports(PACKAGE / "services" / "context.py")
