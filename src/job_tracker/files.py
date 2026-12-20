"""Files written for the user to open elsewhere, such as CSV exports.

An interface concern, like the MCP server and the dashboard that use it: the services make
the text, the interface decides where it goes. Not part of ``storage``, which is the
database only.
"""

from collections.abc import Mapping
from pathlib import Path


def write_text_files(folder: Path, files: Mapping[str, str]) -> list[Path]:
    """Write each name -> text pair into ``folder``; returns the paths written.

    UTF-8 with a byte order mark: without it Excel misreads non-Latin text.
    """
    folder.mkdir(parents=True, exist_ok=True)
    written = []
    for name, text in files.items():
        if Path(name).name != name:
            raise ValueError(f"not a plain file name: {name!r}")
        path = folder / name
        path.write_text(text, encoding="utf-8-sig", newline="")
        written.append(path)
    return written
