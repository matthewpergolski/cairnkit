"""After a rename or a move, each message names the right notes, and its command works."""

from __future__ import annotations

import re
import shutil
import subprocess

import pytest
from conftest import git

from cairnkit.cli import main

FACT = "Trap: billing webhook retries forever"
NEWER = "Trap: the invoice job needs a lock"
NEW_MEMORY = "To start a new memory"


def run(capsys, *args):
    capsys.readouterr()
    code = main(list(args))
    captured = capsys.readouterr()
    return code, captured.out + captured.err


def init(capsys, *args):
    return run(capsys, "init", "--no-default-rules", *args)


def new_repo(folder):
    folder.mkdir()
    git(folder, "init", "-q", "-b", "main")
    git(folder, "config", "user.name", "Test")
    git(folder, "config", "user.email", "test@example.invalid")
    (folder / "b.txt").write_text(folder.name)
    git(folder, "add", "b.txt")
    git(folder, "commit", "-q", "-m", f"first of {folder.name}")
    return folder


@pytest.fixture
def stored(repo, mem, capsys):
    """The project `proj` with one note in `proj.memory`."""
    assert main(["add", FACT, "--kind", "trap"]) == 0
    assert main(["load"]) == 0
    return mem


@pytest.fixture
def worktree(request, repo, stored, capsys):
    """A linked worktree of `proj`, beside it or inside it."""
    place = repo / ".worktrees" / "side" if request.param == "inside" else repo.parent / "side"
    git(repo, "worktree", "add", "-q", "-b", "side", str(place))
    assert init(capsys)[0] == 0
    return place


def rename(repo, stored):
    """Both folders get the new name. Returns them."""
    new = repo.rename(repo.parent / "renamed")
    return new, stored.rename(repo.parent / "renamed.memory")


def run_printed(command, cwd, capsys):
    """Run a printed command as the reader would, with `memory` as this version."""
    for part in command.split(" && "):
        if part.startswith("memory init"):
            code, out = init(capsys, *part.split()[2:])
            assert code == 0, out
        else:
            subprocess.run(part, shell=True, cwd=cwd, check=True, capture_output=True)


# --- a worktree whose link and whose git folder lead to the old name ----------------


@pytest.mark.parametrize("worktree", ["beside", "inside"], indirect=True)
@pytest.mark.parametrize("linked", [True, False], ids=["linked", "no link"])
def test_a_worktree_names_the_notes_and_the_command_that_connects_it(
    repo, stored, worktree, linked, capsys, monkeypatch
):
    if not linked:
        (worktree / "memory-bank").unlink()
        (repo / "memory-bank").unlink()
    new, memory = rename(repo, stored)
    if worktree.is_relative_to(repo):
        worktree = new / worktree.relative_to(repo)
    monkeypatch.chdir(worktree)
    for command in ("load", "check", "init"):
        out = run(capsys, command)[1]
        assert f"{memory} (1 note written)" in out and str(new) in out
        assert NEW_MEMORY not in out
    start = run(capsys, "hook", "session-start", "--agent", "pi")[1]
    assert str(memory) in start and NEW_MEMORY not in start
    assert not (worktree / "memory-bank").exists()

    printed = re.search(r"`(git [^`]*)`", run(capsys, "load")[1]).group(1)
    assert printed == f"git -C {new} worktree repair {worktree} && memory init"
    run_printed(printed, worktree, capsys)
    for folder in (worktree, new):
        monkeypatch.chdir(folder)
        assert FACT in run(capsys, "load")[1]
        assert (folder / "memory-bank").resolve() == memory.resolve()


@pytest.mark.parametrize("worktree", ["beside"], indirect=True)
def test_the_command_also_renews_a_path_file(repo, stored, worktree, capsys, monkeypatch):
    assert init(capsys, "--path", str(stored))[0] == 0
    new, memory = rename(repo, stored)
    monkeypatch.chdir(worktree)
    printed = re.search(r"`(git [^`]*)`", run(capsys, "load")[1]).group(1)
    run_printed(printed, worktree, capsys)
    assert (new / ".memory-path").read_text() == "../renamed.memory\n"
    assert (worktree / "memory-bank").resolve() == memory.resolve()


@pytest.mark.parametrize("worktree", ["beside"], indirect=True)
def test_a_worktree_names_the_notes_when_the_project_is_out_of_reach(
    repo, stored, worktree, tmp_path, capsys, monkeypatch
):
    far = tmp_path / "x" / "y" / "far"
    far.parent.mkdir(parents=True)
    repo.rename(far)
    memory = stored.rename(tmp_path / "far.memory")
    monkeypatch.chdir(worktree)
    out = run(capsys, "load")[1]
    assert str(memory) in out and f"`git worktree repair {worktree}`" in out
    assert NEW_MEMORY not in out


@pytest.mark.parametrize("worktree", ["beside"], indirect=True)
def test_a_worktree_with_no_project_and_no_notes_can_still_start_a_memory(
    repo, stored, worktree, capsys, monkeypatch
):
    shutil.rmtree(repo)
    shutil.rmtree(stored)
    monkeypatch.chdir(worktree)
    out = run(capsys, "load")[1]
    assert f"{NEW_MEMORY} instead: `memory init --path {worktree}.memory`" in out
    assert init(capsys, "--path", f"{worktree}.memory")[0] == 0


@pytest.mark.parametrize("worktree", ["beside"], indirect=True)
def test_the_main_folder_names_both_its_memory_and_the_one_a_worktree_uses(
    repo, stored, worktree, tmp_path, capsys, monkeypatch
):
    new, memory = rename(repo, stored)
    monkeypatch.chdir(worktree)
    other = tmp_path / "side.memory"
    assert init(capsys, "--path", str(other))[0] == 0
    git(new, "worktree", "repair", str(worktree))
    monkeypatch.chdir(new)
    for command in (["load"], ["check"], ["init"], ["add", "A new note."]):
        out = run(capsys, *command)[1]
        assert f"{other} (0 notes written)" in out
        assert f"`memory init --path {memory}` (1 note written)" in out
        assert NEW_MEMORY not in out
    assert not (new / "memory-bank").exists()
    code, out = init(capsys, "--path", str(memory))
    assert code == 0, out
    for folder in (worktree, new):
        monkeypatch.chdir(folder)
        assert FACT in run(capsys, "load")[1]


# --- a memory one level inside the folder with the project's name -------------------


@pytest.mark.parametrize("there", ["empty", "other project", "old copy"])
def test_a_memory_inside_the_expected_folder_is_named(repo, stored, there, capsys, monkeypatch):
    outer = repo.parent / "renamed.memory"
    if there == "empty":
        outer.mkdir()
    elif there == "old copy":
        shutil.copytree(stored, outer)
    else:
        other = new_repo(repo.parent / "renamed")
        monkeypatch.chdir(other)
        assert init(capsys)[0] == 0
        shutil.rmtree(other)
        monkeypatch.chdir(repo)
    assert main(["add", NEWER, "--kind", "trap"]) == 0
    new = repo.rename(repo.parent / "renamed")
    inner = outer / stored.name
    shutil.move(stored, outer)
    monkeypatch.chdir(new)
    before = sorted(outer.rglob("*"))
    for command in ("load", "check", "init"):
        out = run(capsys, command)[1]
        assert f"{inner} (2 notes written)" in out and "it is not there" in out
        assert NEW_MEMORY not in out and "memory migrate" not in out
    assert sorted(outer.rglob("*")) == before
    assert not (new / "memory-bank").exists()

    run_printed(re.search(r"`(mv [^`]*)`", run(capsys, "load")[1]).group(1), new, capsys)
    out = run(capsys, "load")[1]
    assert FACT in out and NEWER in out


def test_a_memory_inside_the_memory_in_use_is_named(repo, stored, tmp_path, capsys):
    inner = stored / "earlier.memory"
    shutil.copytree(stored, tmp_path / "copy")
    shutil.move(tmp_path / "copy", inner)
    for command in ("load", "check"):
        code, out = run(capsys, command)
        assert code == 0 and f"{inner} (1 note written)" in out
        assert "memory migrate" not in out
    printed = re.search(r"`(mv [^`]*)`", out).group(1)
    assert printed.endswith(f"&& memory init --path {tmp_path / 'earlier.memory'}")


# --- the folder `<name>.memory-old` of another project ------------------------------


@pytest.mark.parametrize("first", ["renamed", "gone"])
@pytest.mark.parametrize("commits", [True, False], ids=["commits", "no commit"])
def test_a_new_project_under_an_old_name_hears_whose_the_old_copy_is(
    repo, stored, first, commits, capsys, monkeypatch
):
    old_copy = repo.parent / "proj.memory-old"
    shutil.copytree(stored, old_copy)
    new, _ = rename(repo, stored)
    monkeypatch.chdir(new)
    assert init(capsys)[0] == 0
    if first == "gone":
        shutil.rmtree(new)
    if commits:
        new_repo(repo)
    else:
        repo.mkdir()
        git(repo, "init", "-q", "-b", "main")
    monkeypatch.chdir(repo)
    code, out = init(capsys)
    assert code == 0, out
    whose = f"another project ({new})" if first == "renamed" else "another project"
    assert f"{old_copy} (1 note written) belongs to {whose}" in out
    assert "memory migrate" not in out
    assert (repo / "memory-bank").resolve() == stored.resolve()
    assert FACT not in run(capsys, "load")[1]

    code, out = run(capsys, "migrate", "--yes")
    assert whose in out and not (stored / "notes" / "README.md").exists()


def test_the_projects_own_old_copy_keeps_the_advice(repo, stored, capsys):
    shutil.copytree(stored, repo.parent / "proj.memory-old")
    code, out = init(capsys)
    assert code == 1 and "memory migrate" in out


# --- a folder with no git -----------------------------------------------------------


def test_a_renamed_plain_folder_names_the_memory_under_its_new_name(tmp_path, monkeypatch, capsys):
    plain = tmp_path / "plain"
    plain.mkdir()
    monkeypatch.chdir(plain)
    assert init(capsys)[0] == 0
    assert main(["add", FACT]) == 0
    new, memory = rename(plain, tmp_path / "plain.memory")
    monkeypatch.chdir(new)
    out = run(capsys, "load")[1]
    assert f"`memory init --path {memory}` (1 note written)" in out and NEW_MEMORY not in out
    assert init(capsys, "--path", str(memory))[0] == 0
    assert FACT in run(capsys, "load")[1]
