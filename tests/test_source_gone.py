"""A fact loses its source only when the file or the commit is really gone."""

from __future__ import annotations

import os
import shutil

import pytest
from conftest import git, make_fact, write_facts

from cairnkit.cli import main

A, B = "f-20261001-0001", "f-20261002-0002"
GONE = "Source gone"


def load(capsys):
    capsys.readouterr()
    assert main(["load"]) == 0
    return capsys.readouterr().out


@pytest.mark.parametrize("end", [":1", ":12-14", ":12:5", "#L12", "#L12-L14"])
def test_a_line_number_after_the_path_is_no_part_of_the_name(repo, mem, capsys, end):
    (repo / "a.txt").write_text("x\n")
    write_facts(
        mem,
        [
            make_fact(A, "Note on a file.", scope="short", source=f"file:a.txt{end}"),
            make_fact(B, "Note on a lost file.", scope="short", source=f"file:b.txt{end}"),
        ],
    )
    [line] = [x for x in load(capsys).splitlines() if x.startswith(GONE)]
    assert B in line and A not in line
    assert main(["tidy", "--auto"]) == 0
    ended = capsys.readouterr().out
    assert B in ended and A not in ended


def test_a_file_whose_name_ends_in_a_number_is_found(repo, mem, capsys):
    (repo / "log:1").write_text("x\n")
    write_facts(mem, [make_fact(A, "Note on a file.", scope="short", source="file:log:1")])
    assert GONE not in load(capsys)


@pytest.mark.alone  # git has one second to answer
def test_a_commit_that_git_could_not_look_up_is_not_gone(repo, mem, capsys, monkeypatch, tmp_path):
    """No answer in time is no answer. A commit that git says it does not have is gone."""
    here = git(repo, "rev-parse", "HEAD").strip()
    write_facts(
        mem,
        [
            make_fact(A, "Note on a commit.", source=f"commit:{here}"),
            make_fact(B, "Note on a lost commit.", source=f"commit:{'0' * 39}1"),
        ],
    )
    [line] = [x for x in load(capsys).splitlines() if x.startswith(GONE)]
    assert B in line and A not in line
    fake = tmp_path / "bin" / "git"
    fake.parent.mkdir()
    real = shutil.which("git")
    fake.write_text(
        f'#!/bin/sh\ncase "$*" in *--verify*commit*) sleep 5;; esac\nexec "{real}" "$@"\n'
    )
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake.parent}{os.pathsep}{os.environ['PATH']}")
    out = load(capsys)
    assert GONE not in out
    assert "git did not answer" in out
