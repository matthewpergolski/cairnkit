"""A card that no agent holds any more is no open work at a start. Nothing closes it by itself."""

from __future__ import annotations

from datetime import timedelta

import pytest

from cairnkit import board, cards
from cairnkit.clock import now, stamp
from cairnkit.memory import Memory
from cairnkit.paths import find_project


def aged(repo, title, hours, helper=False, state="doing", **more):
    """A card whose last move was `hours` ago, held by a session or by a helper that ended."""
    memory = Memory.open(find_project(repo))
    call = "toolu_1" if helper else None
    holder = {"tool": "claude", "session": "gone", "helper": None, "kind": "", "call": call}
    made = cards.create(memory, title, state, by="test", agent=holder, **more)
    at = stamp(now() - timedelta(hours=hours))

    def age(card):
        card = cards.noted(card, "hook:helper-result", cards.HELPER_ENDED) if helper else card
        history = [{**line, "at": at} for line in card["history"]]
        return {**card, "history": history}

    cards.update(memory, made["id"], age)
    path = memory.dir / "board" / f"{made['id']}.json"
    path.write_text(path.read_text().replace(cards.scan(memory).cards[-1]["updated_at"], at))
    return memory, cards.short(made["id"])


@pytest.mark.parametrize(("hours", "helper"), [(100, False), (20, True)])
def test_a_quiet_card_looks_finished_and_one_command_closes_it(repo, mem, capsys, hours, helper):
    from cairnkit.cli import main

    memory, short = aged(repo, "Count the exports", hours, helper)
    lines, ids = board.section(memory, "s1")
    assert not any("[doing]" in line for line in lines)
    assert any(short in x and "looks finished" in x and "memory card done ID" in x for x in lines)
    assert len(ids) == 1
    capsys.readouterr()
    assert main(["board"]) == 0
    assert f"looks finished; `memory card done {short}` closes it" in capsys.readouterr().out
    assert cards.scan(memory).cards[0]["state"] == "doing"
    assert main(["card", "done", short]) == 0
    assert board.section(memory, "s1") == ([], set())


@pytest.mark.parametrize(
    ("hours", "helper", "state", "session"),
    [(20, False, "doing", "s1"), (2, True, "doing", "s1"), (100, False, "doing", "gone"),
     (100, False, "blocked", "s1")],
    ids=["a-night", "helper-just-ended", "own-card", "blocked"],
)  # fmt: skip
def test_a_card_that_can_be_open_stays_open(repo, mem, hours, helper, state, session):
    memory, short = aged(repo, "Count the exports", hours, helper, state)
    lines, _ = board.section(memory, session)
    assert any(line.startswith(f"- [{state}] {short}") for line in lines), lines


def test_a_start_asks_git_nothing_about_such_a_card(repo, mem, monkeypatch):
    memory, _ = aged(repo, "Count the exports", 100)
    monkeypatch.setattr("subprocess.run", lambda *a, **k: pytest.fail("a program ran"))
    monkeypatch.setattr("subprocess.Popen", lambda *a, **k: pytest.fail("a program ran"))
    assert board.section(memory, "s1")[0]
