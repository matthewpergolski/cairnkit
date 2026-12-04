"""Each to-do names its item and what ends it, on each surface that counts it.

The field case: a session start said "memory check: 1 to do in X (from link)", the next line was
the item, and nothing tied them. `memory check` said ok, so the agent never learned what it was.
"""

from __future__ import annotations

import io
import json
import re
import sys

import pytest
from conftest import git, make_fact, write_facts

from cairnkit import githook, hookrun, migrate_refs, refresh
from cairnkit.cli import main
from cairnkit.selection import FRAME_FOOTER, FRAME_HEADER

OLD_BUILD = "41ef977" + "1" * 33
NEW_BUILD = "c1cb3f7" + "2" * 33
GONE = "/no/such/python3"
TODO_LABEL = "to do: "
POINTER = "`memory check` lists each one with its fix."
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


def pending_migration(repo, mem, monkeypatch) -> None:
    task = mem / migrate_refs.TASK
    task.parent.mkdir(parents=True, exist_ok=True)
    task.write_text(f"{migrate_refs.PENDING}: 1 item(s)\n")


def gone_python(repo, mem, monkeypatch) -> None:
    for path in (repo / ".git" / "hooks").iterdir():
        if not path.name.endswith(".sample"):
            path.write_text(path.read_text().replace(sys.executable, GONE))


def no_git_hooks(repo, mem, monkeypatch) -> None:
    assert main(["hooks", "uninstall"]) == 0


KINDS = {
    other_build: "memory init --refresh",
    hooks_hidden: "core.hooksPath",
    stray_notes: "outside notes/",
    rule_cap: "f-20261001-0001",
    pending_migration: "memory migrate --yes",
    gone_python: GONE,
    no_git_hooks: "memory hooks install",
}


def tracked_pointer(repo, mem, monkeypatch) -> None:
    (repo / ".memory-path").write_text("elsewhere\n")
    git(repo, "add", "-f", ".memory-path")


def hooks_path_on_old_git(repo, mem, monkeypatch) -> None:
    monkeypatch.setattr(githook, "git_runs_config_hooks", lambda: False)
    hooks_hidden(repo, mem, monkeypatch)


# States that no agent can end: the owner's commit or the owner's git must change.
OWNER_NOTES = {
    tracked_pointer: ".memory-path, so the tool does not use it",
    hooks_path_on_old_git: "core.hooksPath",
}


def out_of(capsys, *argv: str) -> list[str]:
    capsys.readouterr()
    main(list(argv))
    return capsys.readouterr().out.splitlines()


def session_start(capsys, monkeypatch, session: str = "t") -> list[str]:
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"session_id": session})))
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
    assert len(answers) <= 1, lines
    found = re.search(r"(\d+) to do\b", answers[0]) if answers else None
    return int(found.group(1)) if found else 0


def todos(lines: list[str]) -> list[str]:
    return [line for line in lines if line.startswith(TODO_LABEL)]


@pytest.mark.parametrize("setup", KINDS, ids=lambda setup: setup.__name__)
def test_each_surface_names_each_to_do_it_counts(setup, repo, monkeypatch, capsys):
    init(monkeypatch)
    setup(repo, repo.parent / "proj.memory", monkeypatch)
    for surface, lines in surfaces(capsys, monkeypatch).items():
        todo = todos(lines)
        assert todo_count(lines) == len(todo) == 1, (surface, lines)
        assert KINDS[setup] in todo[0], (surface, todo)
        assert not re.match(r"to do: [a-z ]+: ", todo[0]), ("one label", todo[0])
        item = todo[0].removeprefix(TODO_LABEL)
        assert sum(item in line for line in lines) == 1, (surface, "the item shows once")
    capsys.readouterr()
    assert main(["check", "--strict"]) == 0, "a to-do must not stop a commit"


def test_each_surface_counts_and_names_several_to_dos(repo, monkeypatch, capsys):
    init(monkeypatch)
    mem = repo.parent / "proj.memory"
    together = (other_build, stray_notes, rule_cap, pending_migration)
    for setup in together:
        setup(repo, mem, monkeypatch)
    for surface, lines in surfaces(capsys, monkeypatch).items():
        todo = todos(lines)
        assert todo_count(lines) == len(todo) == len(together), (surface, lines)
        for setup in together:
            assert sum(KINDS[setup] in line for line in todo) == 1, (surface, setup.__name__)
    capsys.readouterr()
    assert main(["check", "--strict"]) == 0


@pytest.mark.parametrize("setup", OWNER_NOTES, ids=lambda setup: setup.__name__)
def test_a_state_only_the_owner_can_end_is_named_once_at_the_start(
    setup, repo, monkeypatch, capsys
):
    """A to-do that no agent can end came back in each session, so agents learned to skip it."""
    init(monkeypatch)
    setup(repo, repo.parent / "proj.memory", monkeypatch)
    words = OWNER_NOTES[setup]
    first, again = session_start(capsys, monkeypatch), session_start(capsys, monkeypatch)
    later = session_start(capsys, monkeypatch, "next")
    named = [line for line in first if words in line]
    assert len(named) == 1 and "owner" in named[0], first
    assert [line for line in again if words in line] == named, "a resume or a compact shows it"
    assert not any(words in line for line in later), later
    assert todo_count(first) == todo_count(later) == 0, (first, later)
    for command in ("check", "status", "check"):
        lines = out_of(capsys, command)
        notes = [line for line in lines if words in line]
        assert len(notes) == 1 and notes[0].startswith("note: ") and "owner" in notes[0], lines
        assert todo_count(lines) == 0, lines
    assert "memory check: ok" in "\n".join(out_of(capsys, "check"))
    capsys.readouterr()
    assert main(["check", "--strict"]) == 0


def test_the_count_names_where_the_folder_came_from_not_the_to_do(repo, monkeypatch, capsys):
    init(monkeypatch)
    hooks_hidden(repo, repo.parent / "proj.memory", monkeypatch)
    answer = next(line for line in out_of(capsys, "check") if line.startswith("memory check:"))
    assert answer.endswith("(folder from the memory-bank link)")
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
    assert todos(check) == todos(start)


def test_a_compare_that_fails_names_a_command_that_shows_why(repo, monkeypatch, capsys):
    """A refresh fails for the reason the compare failed, so the to-do must not ask for one."""
    init(monkeypatch)
    (repo / ".claude").mkdir(exist_ok=True)
    assert main(["hooks", "install", "--agent", "claude"]) == 0
    settings = repo / ".claude" / "settings.local.json"
    settings.write_text(settings.read_text() + "\n}\n")
    monkeypatch.setattr(refresh, "build_commit", lambda: NEW_BUILD)
    start, check = session_start(capsys, monkeypatch), out_of(capsys, "check")
    for lines in (start, check):
        todo = todos(lines)
        assert todo_count(lines) == len(todo) == 1, lines
        assert "could not compare" in todo[0], todo
        assert "`memory init --refresh --dry-run` shows why" in todo[0], todo
        assert "Run `memory init --refresh` now" not in todo[0], todo
    shown = "\n".join(out_of(capsys, "init", "--refresh", "--dry-run"))
    assert "settings.local.json is not valid JSON" in shown


def test_a_cut_load_keeps_the_count_and_its_pointer_before_the_to_dos(repo, monkeypatch, capsys):
    init(monkeypatch)
    mem = repo.parent / "proj.memory"
    for setup in (other_build, stray_notes, rule_cap, pending_migration):
        setup(repo, mem, monkeypatch)
    text = "\n".join(out_of(capsys, "load"))
    assert len(todos(text.splitlines())) == 4
    for room in range(len(text) + len(hookrun.CUT_NOTE), len(text) // 2, -40):
        lines = hookrun._cut(text, room).splitlines()
        if todos(lines):
            assert todo_count(lines) == 4, (room, lines[:8])


def test_a_cut_drops_the_to_dos_before_the_error_count_and_its_pointer():
    answer = "memory check: 1 error(s), 2 to do in /m (folder from the default place)"
    lines = [
        "# Project memory (/m)",
        answer,
        POINTER,
        "to do: " + "a" * 60,
        "to do: " + "b" * 60,
        "## Advisory rules",
        "- [f-20261001-0001] Keep it short.",
        FRAME_HEADER,
        FRAME_FOOTER,
        "1 fact(s) shown.",
    ]
    text = "\n".join(lines)
    out = hookrun._cut(text, len(text) + len(hookrun.CUT_NOTE) - 59).splitlines()
    assert hookrun.CUT_NOTE in out and answer in out and POINTER in out
    assert todos(out) == [lines[3]], "the last to-do goes first"
