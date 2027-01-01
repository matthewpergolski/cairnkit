"""A tidy that ran out of time is not recorded as done, and the steps after it still get a turn."""

from __future__ import annotations

import io
import json

import pytest
from conftest import write_facts
from test_kept_answers import git_log, land, note, start, work

from cairnkit import hookrun
from cairnkit.autotidy import STATE_NAME
from cairnkit.cli import main

DAY1, LATER = "2026-10-20T12:00:00+00:00", "2026-10-22T12:00:00+00:00"
SOON, NEXT_HOUR = "2026-10-22T12:30:00+00:00", "2026-10-22T13:01:00+00:00"
CUT = 0.06  # seconds for each git call: the 4 seconds of a tidy are about 65 calls
LATE = "f-20261001-ffff"


@pytest.fixture
def long_list(repo, mem):
    """Eight notes on open branches, then one whose branch landed."""
    rows = []
    for number in range(8):
        work(repo, f"open{number}")
        rows.append(note(number, f"open{number}"))
    work(repo, "finished")
    land(repo, "finished")
    write_facts(mem, [*rows, note(LATE, "finished")])
    (mem / "config.toml").write_text('auto_tidy = "on"\n')
    return mem


def state(mem):
    return json.loads((mem / STATE_NAME).read_text())


def write_state(mem, **values):
    (mem / STATE_NAME).write_text(json.dumps({"started_at": DAY1, "sessions": 1, **values}))


def stop(monkeypatch, capsys, when):
    monkeypatch.setenv("MEMORY_NOW", when)
    monkeypatch.setattr("sys.stdin", io.StringIO("{}"))
    capsys.readouterr()
    assert main(["hook", "stop", "--agent", "claude"]) == 0


def compared(calls):
    return [call for call in calls if call[0] == "merge-tree"]


def test_a_cut_tidy_at_a_start_is_not_recorded_as_done(long_list, capsys, monkeypatch):
    write_state(long_list, last_tidy_at=DAY1)
    monkeypatch.setenv("MEMORY_NOW", LATER)
    git_log(monkeypatch, cost=CUT)
    start(monkeypatch, capsys)
    assert state(long_list)["last_tidy_at"] == DAY1
    for _ in range(3):
        start(monkeypatch, capsys)
    assert state(long_list)["last_tidy_at"] == LATER


def test_a_turn_end_goes_on_with_a_cut_tidy_once_in_an_hour(long_list, capsys, monkeypatch):
    write_state(long_list, last_tidy_at=DAY1)
    monkeypatch.setenv("MEMORY_NOW", LATER)
    calls = git_log(monkeypatch, cost=CUT)
    start(monkeypatch, capsys)
    asked = []
    for when in (SOON, NEXT_HOUR, NEXT_HOUR):
        calls.clear()
        stop(monkeypatch, capsys, when)
        asked.append(len(compared(calls)))
    assert asked[0] == 0 < asked[1]
    assert asked[2] == 0


def test_a_tidy_at_a_turn_end_has_the_time_of_a_start(long_list, capsys, monkeypatch):
    write_state(long_list, last_tidy_at=DAY1)
    calls = git_log(monkeypatch, cost=0.25)  # a tidy gets 16 calls, and the whole stop gets 80
    stop(monkeypatch, capsys, LATER)
    assert len(compared(calls)) <= 1
    assert state(long_list)["last_tidy_at"] == DAY1
    assert state(long_list)["tidy_cut_at"] == LATER  # it ran, and the time was over


def test_a_turn_end_goes_on_when_no_tidy_was_ever_whole(long_list, capsys, monkeypatch):
    (long_list / STATE_NAME).unlink(missing_ok=True)  # "on" records no first session
    monkeypatch.setenv("MEMORY_NOW", LATER)
    calls = git_log(monkeypatch, cost=CUT)
    start(monkeypatch, capsys)
    assert state(long_list) == {"tidy_cut_at": LATER}
    calls.clear()
    stop(monkeypatch, capsys, NEXT_HOUR)
    assert compared(calls)


def test_the_steps_after_a_cut_tidy_get_their_turn(long_list, capsys, monkeypatch):
    ran = []
    names = ("skills_note", "_native_note", "_older_instructions_note", "compact_usage")
    for name in (*names, "landed_note", "refresh_followups"):
        real = getattr(hookrun, name)
        monkeypatch.setattr(
            hookrun, name, lambda *args, name=name, real=real: ran.append(name) or real(*args)
        )
    git_log(monkeypatch, cost=CUT)
    start(monkeypatch, capsys)
    assert "landed_note" not in ran, "the list is too short to test a cut"
    assert set(names) <= set(ran)
    for _ in range(3):
        start(monkeypatch, capsys)
    assert {"landed_note", "refresh_followups"} <= set(ran)
