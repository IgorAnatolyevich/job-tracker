"""Files written for the user."""

from pathlib import Path

import pytest

from job_tracker.files import write_text_files


def test_files_are_written_as_utf8_that_excel_reads(tmp_path: Path) -> None:
    (path,) = write_text_files(tmp_path / "exports", {"a.csv": "Ёлка\n"})
    assert path == tmp_path / "exports" / "a.csv"
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")  # BOM: Excel then reads UTF-8
    assert path.read_text(encoding="utf-8-sig") == "Ёлка\n"


def test_only_plain_file_names_are_written(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="plain file name"):
        write_text_files(tmp_path, {"../escape.csv": "x"})
