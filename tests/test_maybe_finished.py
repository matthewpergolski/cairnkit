"""An open card that nobody works on may be finished. Its line says so, and the card stays."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import timedelta

import pytest
from conftest import add_worktree, git

from cairnkit import board, cards, helpers, live, load
from cairnkit.cli import main
from cairnkit.clock import now, stamp
from cairnkit.memory import Memory
from cairnkit.paths import find_project

TITLE = "Sort the harbour photos"


def aged(repo, hours, helper=False, state="doing", session="gone", **more):
    """A card whose last move was `hours` ago, held by a session or by a helper that ended."""
    memory = Memory.open(find_project(repo))
    call = "toolu_1" if helper else None
    holder = {"tool": "claude", "session": session, "helper": "h1" if helper else None}
    holder |= {"kind": "", "call": call}
    place = {"checkout": str(repo), **more}
    made = cards.create(memory, TITLE, state, by="test", agent=holder, **place)
    at = stamp(now() - timedelta(hours=hours))

    def age(card):
        if helper:
            card = cards.noted(card, "hook:subagent-start", cards.HELPER_STARTED)
            card = cards.noted(card, "hook:helper-result", cards.HELPER_ENDED)
        return {**card, "history": [{**line, "at": at} for line in card["history"]]}

    cards.update(memory, made["id"], age)
    path = memory.dir / "board" / f"{made['id']}.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "updated_at": at}))
    return memory, cards.short(made["id"])


def section(memory, session="reader"):
    """The board of a load that read this checkout and found no uncommitted changes."""
    return board.section(memory, session, changes={memory.project.root.resolve(): False})


def load_line(memory, short, session="reader"):
    lines = [line for line in section(memory, session)[0] if short in line]
    assert len(lines) == 1, lines
    return lines[0]


def board_text(capsys):
    capsys.readouterr()
    assert main(["board"]) == 0
    return capsys.readouterr().out


def views(capsys, short):
    """The line of a card in `memory load`, and the text of `memory board`."""
    capsys.readouterr()
    assert main(["load"]) == 0
    lines = [line for line in capsys.readouterr().out.splitlines() if short in line]
    assert len(lines) == 1 and lines[0].startswith(f"- [doing] {short}"), lines
    return lines[0], board_text(capsys)


@pytest.mark.parametrize(("hours", "helper"), [(100, False), (20, True)])
def test_a_quiet_card_keeps_its_place_and_says_maybe_finished(repo, mem, capsys, hours, helper):
    memory, short = aged(repo, hours, helper)
    line = load_line(memory, short)
    assert line.startswith(f"- [doing] {short}") and "maybe finished" in line
    assert f"maybe finished; `memory card done {short}` closes it" in board_text(capsys)
    assert cards.scan(memory).cards[0]["state"] == "doing"
    assert main(["card", "done", short]) == 0
    assert section(memory) == ([], set())


@pytest.mark.parametrize(
    ("hours", "helper", "state"),
    [(20, False, "doing"), (2, True, "doing"), (100, False, "blocked")],
    ids=["a-night", "helper-just-ended", "blocked"],
)
def test_a_card_that_waits_or_moved_lately_says_nothing(repo, mem, hours, helper, state):
    memory, short = aged(repo, hours, helper, state)
    assert "maybe finished" not in load_line(memory, short)


def test_a_session_in_one_long_command_keeps_its_line_before_newer_cards(repo, mem, capsys):
    """Its marker is older than the limit, as in a command of 31 minutes."""
    memory, short = aged(repo, 80)
    for hours in (76, 77, 78):
        aged(repo, hours, session=f"gone{hours}")
    lines = section(memory)[0]
    assert sum(line.startswith("- [doing]") for line in lines) == 4, lines
    assert any(line.startswith(f"- [doing] {short}") for line in lines)
    assert short in board_text(capsys)


def test_the_guess_takes_no_line_from_another_card(repo, mem, monkeypatch):
    for hours in range(74, 82):
        memory, _ = aged(repo, hours, session=f"gone{hours}")
    shown = len(section(memory)[1])
    monkeypatch.setattr(cards, "maybe_finished", lambda *args, **more: False)
    assert shown >= len(section(memory)[1])


def test_the_reader_s_own_card_is_not_finished(repo, mem, capsys, monkeypatch):
    memory, short = aged(repo, 100, session="mine")
    assert "maybe finished" not in load_line(memory, short, "mine")
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "mine")
    assert "maybe finished" not in board_text(capsys)


@pytest.mark.parametrize("helper", [False, True])
def test_a_card_of_a_session_at_work_is_not_finished(repo, mem, capsys, helper):
    """A helper can end long before its lead is done with what it brought."""
    memory, short = aged(repo, 100, helper, session="busy")
    assert "maybe finished" in load_line(memory, short)
    live.note_working(memory, "busy")
    for reader in ("reader", "busy", None):
        assert "maybe finished" not in load_line(memory, short, reader)
    assert "maybe finished" not in board_text(capsys)


@pytest.mark.parametrize("helper", [False, True])
def test_a_new_line_on_a_card_says_that_it_moved(repo, mem, capsys, helper):
    memory, short = aged(repo, 100, helper)
    card = cards.scan(memory).cards[0]
    cards.update(memory, card["id"], lambda card: cards.noted(card, "agent:claude", "two to go"))
    assert "maybe finished" not in load_line(memory, short)
    assert "maybe finished" not in board_text(capsys)


@pytest.mark.parametrize("helper", [False, True])
@pytest.mark.parametrize("own", [False, True], ids=["another-checkout", "this-checkout"])
def test_a_checkout_with_changes_holds_work(repo, mem, capsys, helper, own):
    tree = repo if own else add_worktree(repo, "quay")
    (tree / "list.txt").write_text("one\n")
    git(tree, "add", "list.txt")
    git(tree, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "list")
    _, short = aged(repo, 100, helper, checkout=str(tree))
    assert all("maybe finished" in view for view in views(capsys, short))
    (tree / "list.txt").write_text("two\n")
    assert not any("maybe finished" in view for view in views(capsys, short))


@pytest.mark.parametrize("why", ["one-too-many", "git-too-slow"])
def test_a_checkout_that_was_not_read_is_unknown(repo, mem, capsys, monkeypatch, why):
    tree = add_worktree(repo, "quay")
    _, short = aged(repo, 100, checkout=str(tree))
    assert all("maybe finished" in view for view in views(capsys, short))
    if why == "one-too-many":
        monkeypatch.setattr(live, "MAX_CHECKOUTS", 0)
    else:
        monkeypatch.setattr(live, "_read_status", lambda path: None)
    assert not any("maybe finished" in view for view in views(capsys, short))


def test_this_checkout_is_unknown_when_git_gives_no_answer(repo, mem, capsys, monkeypatch):
    _, short = aged(repo, 100)
    real = load.run_git
    monkeypatch.setattr(
        load, "run_git", lambda root, *a, **k: None if "HEAD" in a else real(root, *a, **k)
    )
    monkeypatch.setattr(live, "_read_status", lambda path: None)
    assert not any("maybe finished" in view for view in views(capsys, short))


@pytest.mark.parametrize("disk", [True, False], ids=["removed", "disk-away"])
def test_a_removed_checkout_holds_no_changes(repo, mem, capsys, disk):
    """A folder whose parent is missing too can be on a disk that is away, so it is unknown."""
    gone = repo.parent / "quay" if disk else repo.parent / "disk" / "quay"
    _, short = aged(repo, 100, checkout=str(gone))
    assert all(("maybe finished" in view) is disk for view in views(capsys, short))


@pytest.mark.parametrize("known", ["base", "record", "no-folder", "start-not-heard"])
def test_a_helper_that_may_have_its_own_checkout_is_not_finished(repo, mem, known):
    """A start whose git call failed leaves no base, and that checkout can still hold work."""
    more = {"base": {"base": "a" * 40}, "no-folder": {"checkout": str(repo / "gone")}}
    memory, short = aged(repo, 20, True, **more.get(known, {}))
    if known == "record":
        record = helpers.Helper("toolu_1", "k", "", "", "", 0.0, str(repo), "h1", str(repo))
        helpers._update(memory, lambda found: [*found, replace(record, ended=True)])
    if known == "start-not-heard":
        card = cards.scan(memory).cards[0]
        kept = [line for line in card["history"] if line["why"] != cards.HELPER_STARTED]
        card = {**card, "history": kept}
        assert not cards.maybe_finished(memory, card, set(), {repo.resolve(): False})
        return
    assert "maybe finished" not in load_line(memory, short)


def test_the_guess_runs_no_program(repo, mem, monkeypatch):
    memory, short = aged(repo, 20, True)
    monkeypatch.setattr("subprocess.run", lambda *a, **k: pytest.fail("a program ran"))
    monkeypatch.setattr("subprocess.Popen", lambda *a, **k: pytest.fail("a program ran"))
    assert "maybe finished" in load_line(memory, short)
