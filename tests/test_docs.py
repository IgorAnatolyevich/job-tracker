"""The reference page matches the code: every tool, option, setting and module is described,
and the numbers it quotes are the ones the code uses."""

import asyncio
from pathlib import Path

import pytest

from job_tracker import settings
from job_tracker.__main__ import build_parser
from job_tracker.domain.reminders import DEFAULT_FOLLOW_UP_DAYS
from job_tracker.server import build_server
from job_tracker.services import Tracker
from job_tracker.services.limits import MAX_IMPORT_ITEMS
from job_tracker.storage import Storage
from job_tracker.web import DEFAULT_PORT

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "src" / "job_tracker"
REFERENCE = (ROOT / "docs" / "HOW-IT-WORKS.md").read_text(encoding="utf-8")


def _tool_names() -> list[str]:
    with Storage() as storage:
        server = build_server(Tracker.create(storage), export_dir=ROOT)
        return sorted(tool.name for tool in asyncio.run(server.list_tools()))


def test_every_tool_is_in_the_reference() -> None:
    missing = [name for name in _tool_names() if f"`{name}`" not in REFERENCE]
    assert missing == []


def test_every_option_and_setting_is_in_the_reference() -> None:
    options = [flag for action in build_parser()._actions for flag in action.option_strings]
    names = [*options, settings.ENV_DB, settings.ENV_FOLLOW_UP_DAYS]
    missing = [
        name for name in names if name not in {"-h", "--help"} and f"`{name}`" not in REFERENCE
    ]
    assert missing == []


@pytest.mark.parametrize(
    "quoted",
    [
        f"(up to {MAX_IMPORT_ITEMS})",
        f"| `{DEFAULT_FOLLOW_UP_DAYS}` |",
        f"default {DEFAULT_PORT}",
    ],
)
def test_numbers_in_the_reference_are_the_codes(quoted: str) -> None:
    assert quoted in REFERENCE


def _module_tree() -> set[str]:
    """The paths the tree in the reference names, read from its indentation."""
    block = REFERENCE.split("```\njob_tracker/\n", 1)[1].split("```", 1)[0]
    parents: list[str] = []
    paths = set()
    for line in block.splitlines():
        name = line.strip().split(" ", 1)[0]
        if not name.endswith((".py", "/")):
            continue  # a description carried over to the next line
        depth = (len(line) - len(line.lstrip())) // 2 - 1
        del parents[depth:]
        paths.add("/".join([*parents, name]).rstrip("/"))
        if name.endswith("/"):
            parents.append(name.rstrip("/"))
    return paths


def test_every_module_is_in_the_module_tree() -> None:
    modules = {
        p.relative_to(PACKAGE).as_posix() for p in PACKAGE.rglob("*.py") if p.name != "__init__.py"
    }
    tree = _module_tree()
    assert sorted(modules - tree) == []
    assert sorted(p for p in tree - modules if p.endswith(".py")) == []  # nothing stale
