"""A task file or a fact line with bad bytes costs only itself. The load and its facts stay."""

from __future__ import annotations

import io
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from conftest import make_fact, write_facts

from cairnkit import plainfile
from cairnkit.cli import main
from cairnkit.config import repair_config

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


@pytest.mark.parametrize("name", [TIDY, "config.toml"])
def test_a_copy_never_lands_on_one_that_another_program_just_made(mem, monkeypatch, name):
    """The other program takes the free name after this one looked, so only the write can know."""
    path = mem / name
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(b"bogus = 1 # caf\xe9\n")
    first = path.with_name(f"{path.name}.bad")
    first.write_bytes(b"The copy of the other program.\n")
    monkeypatch.setattr("os.path.lexists", lambda _: False)
    with monkeypatch.context() as blind:
        real = Path.exists
        blind.setattr(Path, "exists", lambda p, **kw: ".bad" not in p.name and real(p, **kw))
        if name == TIDY:
            assert "is now tidy-followups.md.bad.2 in" in plainfile.set_aside(path, name)
        else:
            assert "The old file is config.toml.bad.2." in repair_config(mem)[-1]
    assert first.read_bytes() == b"The copy of the other program.\n"
    assert path.with_name(f"{path.name}.bad.2").read_bytes() == b"bogus = 1 # caf\xe9\n"


def test_two_programs_that_set_the_same_file_aside_lose_no_byte(tmp_path):
    raw = b"My note: caf\xe9\n" * 1000
    for turn in range(20):
        path = tmp_path / f"task-{turn}.md"
        path.write_bytes(raw)
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(lambda _, path=path: plainfile.set_aside(path, "task"), range(4)))
        assert not path.exists()
        assert raw in [copy.read_bytes() for copy in tmp_path.glob(f"{path.name}.bad*")]


def test_a_purge_names_an_old_copy_that_can_hold_the_text(mem, capsys):
    pair(mem)
    damage(mem, TIDY)
    assert run(capsys, "tidy")[0] == 0
    code, out, _ = run(capsys, "purge", A, "--reason", "r", "--yes")
    assert code == 0 and "proposals/tidy-followups.md.bad: an old copy" in out
    (mem / f"{TIDY}.bad").unlink()
    assert "old copy" not in run(capsys, "purge", B, "--reason", "r", "--yes")[1]


def test_the_check_reads_an_old_copy(mem, capsys):
    pair(mem)
    path = mem / TIDY
    path.write_bytes(b"caf\xe9\nDB_PASSWORD=correcthorse\n")
    assert run(capsys, "tidy")[0] == 0
    _, out, _ = run(capsys, "check")
    assert "proposals/tidy-followups.md.bad:2" in out
    assert "correcthorse" not in out
