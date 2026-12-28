"""A task file or a fact line with bad bytes costs only itself. The load and its facts stay."""

from __future__ import annotations

import io
import json

import pytest
from conftest import make_fact, write_facts

from cairnkit.cli import main

A, B = "f-20261001-0001", "f-20261002-0002"
TIDY, MIGRATE = "proposals/tidy-followups.md", "proposals/migrate-followups.md"


def pair(mem):
    write_facts(
        mem,
        [
            make_fact(A, "The cache must be warmed before the release job runs."),
            make_fact(B, "The cache must be warmed before the release job runs now."),
        ],
    )
    assert main(["tidy"]) == 0


def damage(mem, rel):
    path = mem / rel
    path.write_bytes(path.read_bytes() + b"My note: caf\xe9\n")
    return path.read_bytes()


def run(capsys, *args):
    capsys.readouterr()
    code = main(list(args))
    done = capsys.readouterr()
    return code, done.out, done.err


@pytest.mark.parametrize("rel", [TIDY, MIGRATE])
def test_a_task_file_that_is_not_utf8_does_not_stop_the_load(mem, capsys, rel):
    pair(mem)
    if rel == MIGRATE:
        (mem / rel).write_text("# Migration follow-up (pending): 2 item(s)\n")
    damage(mem, rel)
    code, out, _ = run(capsys, "load")
    assert code == 0
    assert "The cache must be warmed" in out
    assert "Tidy follow-up pending: 1 pairs" in out
    assert ("Migration follow-up pending (2 item(s))" in out) == (rel == MIGRATE)


def test_tidy_keeps_a_damaged_task_file_beside_the_new_one_and_says_so(mem, capsys):
    pair(mem)
    good = (mem / TIDY).read_bytes()
    first = damage(mem, TIDY)
    code, _, err = run(capsys, "tidy")
    assert code == 0 and "is now tidy-followups.md.bad in" in err
    assert (mem / TIDY).read_bytes() == good
    second = damage(mem, TIDY) + b"\xff"
    (mem / TIDY).write_bytes(second)
    assert "is now tidy-followups.md.bad.2 in" in run(capsys, "tidy")[2]
    assert (mem / f"{TIDY}.bad").read_bytes() == first
    assert (mem / f"{TIDY}.bad.2").read_bytes() == second
    assert run(capsys, "tidy")[2] == ""


def test_a_damaged_task_file_with_nothing_open_is_kept_too(mem, capsys):
    pair(mem)
    raw = damage(mem, TIDY)
    assert run(capsys, "change", B, "--status", "wrong", "--reason", "r")[0] == 0
    assert not (mem / TIDY).exists()
    assert (mem / f"{TIDY}.bad").read_bytes() == raw


def test_a_session_start_says_where_the_damaged_task_file_is(mem, capsys, monkeypatch):
    pair(mem)
    damage(mem, TIDY)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"session_id": "s1"})))
    code, out, _ = run(capsys, "hook", "session-start", "--agent", "claude")
    assert code == 0
    assert "The cache must be warmed" in out and "is now tidy-followups.md.bad in" in out
