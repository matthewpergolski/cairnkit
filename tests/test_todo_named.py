"""Each to-do names its item and its command, on each surface that counts it.

The field case: a session start said "memory check: 1 to do in X (from link)", the next line was
the item, and nothing tied them. `memory check` said ok, so the agent never learned what it was.
"""

from __future__ import annotations

import io
import json
import re

import pytest
from conftest import git, make_fact, write_facts

from cairnkit import refresh
from cairnkit.cli import main

OLD_BUILD = "41ef977" + "1" * 33
NEW_BUILD = "c1cb3f7" + "2" * 33
TODO_LABEL = "to do: "
LONG_RULE = (
    "Follow this long rule about the way that work is done in this project, every day, "
    "for each change, with care, in each part of the code and the docs."
)


def init(monkeypatch) -> None:
    monkeypatch.setattr(refresh, "build_commit", lambda: OLD_BUILD)
    assert main(["init", "--no-default-rules"]) == 0
    assert main(["hooks", "install"]) == 0


def other_build(repo, mem, monkeypatch) -> None:
    """The repo files come from another build of this version, and this build writes them
    differently. Only a compare of the files can tell."""
    monkeypatch.setattr(refresh, "build_commit", lambda: NEW_BUILD)
    monkeypatch.setattr(refresh, "_writes_other_files", lambda *args: True)


def hooks_hidden(repo, mem, monkeypatch) -> None:
    (repo / ".githooks").mkdir()
    git(repo, "config", "core.hooksPath", ".githooks")


def stray_notes(repo, mem, monkeypatch) -> None:
    (mem / "todo.md").write_text("a note\n")
    (mem / "plan.md").write_text("a plan\n")


def rule_cap(repo, mem, monkeypatch) -> None:
    rules = [
        make_fact(f"f-20261001-{i:04x}", f"{LONG_RULE} Number {i}.", kind="rule")
        for i in range(1, 22)
    ]
    write_facts(mem, rules)


KINDS = {
    other_build: "memory init --refresh",
    hooks_hidden: "core.hooksPath",
    stray_notes: "memory migrate",
    rule_cap: "f-20261001-0001",
}


def out_of(capsys, *argv: str) -> list[str]:
    capsys.readouterr()
    main(list(argv))
    return capsys.readouterr().out.splitlines()


def session_start(capsys, monkeypatch) -> list[str]:
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"session_id": "t"})))
    return out_of(capsys, "hook", "session-start", "--agent", "claude")


def surfaces(capsys, monkeypatch) -> dict[str, list[str]]:
    return {
        "session start": session_start(capsys, monkeypatch),
        "load": out_of(capsys, "load"),
        "check": out_of(capsys, "check"),
        "status": out_of(capsys, "status"),
    }


def todo_count(lines: list[str]) -> int:
    answers = [line for line in lines if line.startswith("memory check:")]
    assert len(answers) == 1, lines
    found = re.search(r"(\d+) to do\b", answers[0])
    return int(found.group(1)) if found else 0


@pytest.mark.parametrize("setup", KINDS, ids=lambda setup: setup.__name__)
def test_each_surface_names_each_to_do_it_counts(setup, repo, monkeypatch, capsys):
    init(monkeypatch)
    setup(repo, repo.parent / "proj.memory", monkeypatch)
    for surface, lines in surfaces(capsys, monkeypatch).items():
        todo = [line for line in lines if line.startswith(TODO_LABEL)]
        assert todo_count(lines) == len(todo) == 1, (surface, lines)
        assert KINDS[setup] in todo[0], (surface, todo)
        item = todo[0].removeprefix(TODO_LABEL)
        assert sum(item in line for line in lines) == 1, (surface, "the item shows once")


def test_the_count_names_where_the_folder_came_from_not_the_to_do(repo, monkeypatch, capsys):
    init(monkeypatch)
    hooks_hidden(repo, repo.parent / "proj.memory", monkeypatch)
    answer = next(line for line in out_of(capsys, "check") if line.startswith("memory check:"))
    assert answer.endswith("(folder found by link)")
    assert "(from link)" not in answer


def test_check_gives_the_answer_of_the_session_start(repo, monkeypatch, capsys):
    """After the start counted a to-do, `memory check` said ok, so the agent never saw it."""
    init(monkeypatch)
    other_build(repo, repo.parent / "proj.memory", monkeypatch)
    start = session_start(capsys, monkeypatch)
    check = out_of(capsys, "check")
    answers = [
        [line for line in lines if line.startswith("memory check:")] for lines in (start, check)
    ]
    assert answers[0] == answers[1]
    assert [line for line in check if line.startswith(TODO_LABEL)] == [
        line for line in start if line.startswith(TODO_LABEL)
    ]
