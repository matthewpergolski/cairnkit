"""Git quotes a file name such as `café.py`. The tool still sees the work in that file."""

from __future__ import annotations

import io
import json

import pytest
from conftest import git

from cairnkit import load, paths, session
from cairnkit.cli import main

NAMES = ["café.py", 'with "quotes".py', "日本.py", "plain.py"]


@pytest.fixture(params=NAMES)
def held(repo, mem, request):
    path = repo / "src" / request.param
    path.parent.mkdir()
    path.write_text("x = 1\n", encoding="utf-8")
    git(repo, "add", "src")
    git(repo, "commit", "-qm", "a file")
    return path


def test_an_edit_changes_the_work_of_the_session(repo, mem, held):
    seen = {session.fingerprint(repo, mem)}
    for text in ("x = 2\n", "x = 3\n"):
        held.write_text(text, encoding="utf-8")
        seen.add(session.fingerprint(repo, mem))
    assert len(seen) == 3
    assert load.changed_paths(repo, "main") == [f"src/{held.name}"]


def test_a_new_file_is_named_as_it_is(repo, mem, held):
    new = held.with_name(f"new {held.name}")
    new.write_text("y = 1\n", encoding="utf-8")
    assert session._untracked_paths(repo) == [f"src/{new.name}"]


def test_a_filler_file_counts_as_no_work(repo, mem, held):
    log = held.with_suffix(".log")
    log.write_text("1\n")
    git(repo, "add", "-f", "src")
    git(repo, "commit", "-qm", "a log")
    before = session.fingerprint(repo, mem)
    log.write_text("2\n")
    assert session.fingerprint(repo, mem) == before


def test_a_deleted_file_is_named(repo, mem, held, capsys, monkeypatch):
    def hook(event):
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"session_id": "s"})))
        capsys.readouterr()
        main(["hook", event, "--agent", "claude"])
        return capsys.readouterr().out

    hook("session-start")
    held.unlink()
    assert "when this session started" in hook("stop")
    assert session.tracked_files_gone(repo, mem, git(repo, "rev-parse", "HEAD").strip()) == [
        f"src/{held.name}"
    ]


def test_a_squash_of_a_branch_is_found(repo, mem, held):
    git(repo, "checkout", "-qb", "side")
    held.write_text("x = 5\n", encoding="utf-8")
    git(repo, "commit", "-qam", "five")
    git(repo, "checkout", "-q", "main")
    held.write_text("x = 5\n", encoding="utf-8")
    git(repo, "commit", "-qam", "squash")
    fork = git(repo, "merge-base", "main", "side").strip()
    assert paths._same_change(repo, fork, "side", "main")
