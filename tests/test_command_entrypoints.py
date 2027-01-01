"""Command names and execution from a checkout with the project installed."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = [path for root in (ROOT, ROOT / "tools") for path in root.glob("*.py")]
COMMANDS = [
    "diff_bill.py",
    "diff_pdf.py",
    "tools/fetch_bills.py",
    "tools/fetch_bill_text_archives.py",
]


def test_command_names_and_permissions():
    # The checkout and tools/ share a module namespace.
    names = [path.stem for path in SCRIPTS]
    # The bulk metadata fetcher ignores arguments and starts downloads even for --help.
    for command in [*COMMANDS, "tools/fetch_bill_archives.py"]:
        path = ROOT / command
        assert path.is_file() and names.count(path.stem) == 1, command
        if os.name == "posix":
            assert path.stat().st_mode & 0o111, command


@pytest.mark.parametrize("command", COMMANDS)
def test_command_help(command, tmp_path):
    path = ROOT / command
    result = subprocess.run(
        [sys.executable, str(path), "--help"], cwd=tmp_path, capture_output=True, text=True, check=True
    )
    assert "usage:" in result.stdout.lower()
