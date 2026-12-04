"""A project with no card loads the same text, byte for byte, as before the board had cards.

The snapshot in `fixtures/load-no-cards.txt` was made by this test on the build before phase 2
of the board (dev at 14d451a), with CAIRNKIT_WRITE_SNAPSHOT=1 and that build first on the path.
It holds the plain load and the session-start load of a hook, with the paths of the test and the
random part of each fact id made the same each run.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

from cairnkit.cli import main

SNAPSHOT = Path(__file__).parent / "fixtures" / "load-no-cards.txt"
NOW = "2026-11-10T09:00:00+00:00"


def run(repo, *args, stdin=""):
    done = subprocess.run(
        [sys.executable, "-m", "cairnkit", *args],
        cwd=repo,
        input=stdin,
        capture_output=True,
        text=True,
        timeout=60,
        env={**os.environ, "MEMORY_NOW": NOW},
    )
    assert done.returncode == 0, done.stderr
    return done.stdout


def test_a_load_with_no_cards_is_the_same_as_before_the_board(repo, mem, tmp_path):
    (mem / "notes" / "status.md").write_text("# Status\n\n- Ship the release notes.\n")
    run(repo, "add", "Run the tests with uv run pytest.", "--area", "general")
    run(repo, "add", "The API lives in src/api.", "--area", "src", "--short")
    assert main(["hooks", "install", "--agent", "claude"]) == 0
    start = {"session_id": "s1", "hook_event_name": "SessionStart", "cwd": str(repo)}
    hook = run(repo, "hook", "session-start", "--agent", "claude", stdin=json.dumps(start))
    text = (
        "\n".join(
            [
                "== memory load ==",
                run(repo, "load"),
                "== hook session-start ==",
                hook,
                "",
            ]
        )
        .replace(str(tmp_path.resolve()), "<tmp>")
        .replace(str(tmp_path), "<tmp>")
    )
    ids: dict[str, str] = {}
    text = re.sub(
        r"f-\d{8}-[0-9a-f]{4}",
        lambda found: ids.setdefault(found.group(0), f"f-ID{len(ids) + 1}"),
        text,
    )
    if os.environ.get("CAIRNKIT_WRITE_SNAPSHOT"):
        SNAPSHOT.write_text(text, encoding="utf-8")
    assert not (mem / "board").exists()
    assert text == SNAPSHOT.read_text(encoding="utf-8")
