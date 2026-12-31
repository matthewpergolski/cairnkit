"""After a rename or a move, a load finds the right notes, or it stops and names each candidate."""

from __future__ import annotations

import re
import shlex
import shutil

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


def rename(repo, stored, name="renamed"):
    """Both folders get the new name. Returns them."""
    return repo.rename(repo.parent / name), stored.rename(repo.parent / f"{name}.memory")


def commands(out):
    """The folder of each printed `memory init --path`, in order."""
    return [shlex.split(c)[-1] for c in re.findall(r"`(memory init --path [^`]*)`", out)]


def entry(folder, owner, count):
    return f"`memory init --path {folder}` (owner: {owner}; notes written: {count})"


def stops(capsys, *candidates, command=True):
    """Each command stops, names these candidates and no other, and changes nothing."""
    for name in ("load", "check", "init", "add"):
        code, out = run(capsys, name, *(["A new note."] if name == "add" else []))
        assert "not loaded" in out or code == 1, out
        assert sorted(commands(out)) == sorted(map(str, candidates if command else ())), out
        assert all(str(c) in out for c in candidates)
        assert "To start a new memory" not in out and "mv " not in out and "&&" not in out
    return run(capsys, "load")[1]


def later_project(folder, capsys, monkeypatch):
    """A different project at a path that another one had, with one note of its own."""
    new_repo(folder)
    monkeypatch.chdir(folder)
    assert init(capsys)[0] == 0
    assert main(["add", "A note of the later project"]) == 0
    assert main(["load"]) == 0
    return folder.parent / f"{folder.name}.memory"


# --- a worktree that its repo does not know any more --------------------------------


@pytest.mark.parametrize("worktree", ["beside", "inside"], indirect=True)
def test_a_worktree_names_its_project_and_the_notes(repo, stored, worktree, capsys, monkeypatch):
    new, memory = rename(repo, stored)
    if worktree.is_relative_to(repo):
        worktree = new / worktree.relative_to(repo)
    monkeypatch.chdir(worktree)
    out = stops(capsys, memory, command=False)
    assert f"Git lists it in: {new}." in out and "After a rename or a move" in out
    assert f"{memory} (owner: {repo}; notes written: 1)" in out
    start = run(capsys, "hook", "session-start", "--agent", "pi")[1]
    assert str(memory) in start and "To start a new memory" not in start

    git(new, "worktree", "repair", str(worktree))  # the steps of the README
    for folder in (new, worktree):
        monkeypatch.chdir(folder)
        assert init(capsys)[0] == 0
        assert FACT in run(capsys, "load")[1]
        assert (folder / "memory-bank").resolve() == memory.resolve()


@pytest.mark.parametrize("worktree", ["beside"], indirect=True)
def test_a_worktree_names_each_folder_that_lists_it(repo, stored, worktree, capsys, monkeypatch):
    backup = repo.parent / "backup"
    shutil.copytree(repo, backup, symlinks=True)
    new, memory = rename(repo, stored)
    monkeypatch.chdir(worktree)
    out = stops(capsys, memory, command=False)
    assert f"Git lists it in: {backup}, {new}." in out and "worktree repair" not in out


@pytest.mark.parametrize("worktree", ["beside"], indirect=True)
@pytest.mark.parametrize("linked", [True, False], ids=["linked", "no link"])
def test_a_worktree_names_the_memory_of_a_later_project_and_its_own(
    repo, stored, worktree, linked, capsys, monkeypatch
):
    if not linked:
        (worktree / "memory-bank").unlink()
    _, memory = rename(repo, stored)
    later = later_project(repo, capsys, monkeypatch)
    monkeypatch.chdir(worktree)
    stops(capsys, memory, later, command=False)


@pytest.mark.parametrize("worktree", ["beside"], indirect=True)
def test_a_worktree_names_an_old_copy_and_whose_it_is(
    repo, stored, worktree, tmp_path, capsys, monkeypatch
):
    assert init(capsys, "--path", str(stored))[0] == 0  # with a .memory-path
    copy = tmp_path / "old-backup.memory"
    shutil.copytree(stored, copy)
    assert main(["add", NEWER]) == 0
    repo.rename(tmp_path / "renamed")
    far = tmp_path / "x" / "y"
    far.mkdir(parents=True)
    stored.rename(far / "real.memory")
    monkeypatch.chdir(worktree)
    out = stops(capsys, copy, command=False)
    assert "each can be an old copy" in out


@pytest.mark.parametrize("worktree", ["beside"], indirect=True)
@pytest.mark.parametrize("linked", [True, False], ids=["linked", "no link"])
def test_a_worktree_with_no_project_near_can_be_set_up(
    repo, stored, worktree, linked, tmp_path, capsys, monkeypatch
):
    shutil.rmtree(repo)
    (worktree / "memory-bank").unlink()
    far = stored.rename(tmp_path / "kept")
    if linked:
        (worktree / "memory-bank").symlink_to(far)
    else:
        far.rename(tmp_path / "x").joinpath(".identity").unlink()
    monkeypatch.chdir(worktree)
    assert init(capsys)[0] == 0
    assert (FACT in run(capsys, "load")[1]) == linked
    assert (tmp_path / "side.memory").exists() != linked


@pytest.mark.parametrize("worktree", ["beside"], indirect=True)
def test_a_worktree_that_git_pruned_loads_through_its_link(
    repo, stored, worktree, capsys, monkeypatch
):
    away = worktree.rename(repo.parent / "away")
    git(repo, "worktree", "prune")
    away.rename(worktree)
    monkeypatch.chdir(worktree)
    assert FACT in run(capsys, "load")[1]
    assert init(capsys)[0] == 0


@pytest.mark.parametrize("worktree", ["beside"], indirect=True)
def test_init_waits_for_the_project_when_only_its_folder_moved(
    repo, stored, worktree, capsys, monkeypatch
):
    new = repo.rename(repo.parent / "renamed")
    monkeypatch.chdir(worktree)
    assert FACT in run(capsys, "load")[1]
    code, out = init(capsys)
    assert code == 1 and str(new) in out
    monkeypatch.chdir(new)
    assert init(capsys)[0] == 0 and FACT in run(capsys, "load")[1]


def test_a_worktree_of_a_moved_bare_repo_names_the_notes(repo, tmp_path, capsys, monkeypatch):
    bare, tree = tmp_path / "store.git", tmp_path / "tree"
    git(tmp_path, "clone", "-q", "--bare", str(repo), str(bare))
    git(bare, "worktree", "add", "-q", str(tree), "main")
    monkeypatch.chdir(tree)
    assert init(capsys)[0] == 0 and main(["add", FACT]) == 0
    other = bare.rename(tmp_path / "other.git")
    memory = (tmp_path / "store.memory").rename(tmp_path / "other.memory")
    out = stops(capsys, memory, command=False)
    assert f"Git lists it in: {other}." in out
    git(other, "worktree", "repair", str(tree))
    assert init(capsys)[0] == 0 and FACT in run(capsys, "load")[1]


# --- the project folder -------------------------------------------------------------


@pytest.mark.parametrize("worktree", ["beside"], indirect=True)
def test_the_project_does_not_take_the_memory_of_a_worktree(
    repo, stored, worktree, tmp_path, capsys, monkeypatch
):
    new, memory = rename(repo, stored)
    monkeypatch.chdir(worktree)
    other = tmp_path / "side.memory"
    assert init(capsys, "--path", str(other))[0] == 0
    git(new, "worktree", "repair", str(worktree))
    monkeypatch.chdir(new)
    out = stops(capsys, memory, other)
    assert entry(memory, repo, 1) in out and entry(other, worktree, 0) in out
    assert f"run its command in the folder {new}. An agent asks the person first." in out
    assert not (new / "memory-bank").exists()
    assert init(capsys, "--path", str(memory))[0] == 0
    for folder in (worktree, new):
        monkeypatch.chdir(folder)
        assert FACT in run(capsys, "load")[1]


@pytest.mark.parametrize("worktree", ["beside"], indirect=True)
def test_the_project_keeps_its_memory_that_is_in_place(repo, stored, worktree, tmp_path, capsys):
    shutil.copytree(stored, tmp_path / "other")
    (tmp_path / "other" / ".identity").write_text("another-id\n")
    for folder in (repo, worktree):
        (folder / "memory-bank").unlink()
    (worktree / "memory-bank").symlink_to(tmp_path / "other")
    assert main(["add", NEWER]) == 0
    assert NEWER in run(capsys, "load")[1]
    assert (repo / "memory-bank").resolve() == stored.resolve()


@pytest.mark.parametrize("linked", [True, False], ids=["linked", "no link"])
def test_a_moved_project_does_not_take_the_memory_of_a_later_one(
    repo, stored, linked, capsys, monkeypatch
):
    if not linked:
        (repo / "memory-bank").unlink()
    new = repo.rename(repo.parent / "renamed")
    outer = repo.parent / "renamed.memory"
    outer.mkdir()
    inner = stored.rename(outer / stored.name)
    later = later_project(repo, capsys, monkeypatch)
    monkeypatch.chdir(new)
    stops(capsys, inner, later)
    assert init(capsys, "--path", str(inner))[0] == 0
    out = run(capsys, "load")[1]
    assert FACT in out and "later project" not in out


@pytest.mark.parametrize("there", ["empty", "other project", "old copy"])
def test_a_memory_one_level_inside_is_named(repo, stored, there, capsys, monkeypatch):
    outer, expected = repo.parent / "renamed.memory", []
    if there == "empty":
        outer.mkdir()
    elif there == "old copy":
        shutil.copytree(stored, outer)
        expected = [outer]
    else:
        later_project(repo.parent / "renamed", capsys, monkeypatch)
        shutil.rmtree(repo.parent / "renamed")
        monkeypatch.chdir(repo)
        expected = [outer]
    assert main(["add", NEWER, "--kind", "trap"]) == 0
    new = repo.rename(repo.parent / "renamed")
    inner = stored.rename(outer / stored.name)
    monkeypatch.chdir(new)
    assert entry(inner, repo, 2) in stops(capsys, inner, *expected)
    assert init(capsys, "--path", str(inner))[0] == 0
    out = run(capsys, "load")[1]
    assert FACT in out and NEWER in out


@pytest.mark.parametrize("worktree", ["beside"], indirect=True)
def test_a_worktree_names_a_memory_one_level_inside(repo, stored, worktree, capsys, monkeypatch):
    new = repo.rename(repo.parent / "renamed")
    (repo.parent / "renamed.memory").mkdir()
    inner = stored.rename(repo.parent / "renamed.memory" / stored.name)
    monkeypatch.chdir(worktree)
    stops(capsys, inner, command=False)
    git(new, "worktree", "repair", str(worktree))
    monkeypatch.chdir(new)
    assert init(capsys, "--path", commands(stops(capsys, inner))[0])[0] == 0
    for folder in (new, worktree):
        monkeypatch.chdir(folder)
        assert FACT in run(capsys, "load")[1]


def test_a_renamed_plain_folder_hears_that_its_link_leads_to_a_later_project(
    tmp_path, monkeypatch, capsys
):
    plain = tmp_path / "plain"
    plain.mkdir()
    monkeypatch.chdir(plain)
    assert init(capsys)[0] == 0
    new, _ = rename(plain, tmp_path / "plain.memory")
    plain.mkdir()
    monkeypatch.chdir(plain)
    assert init(capsys)[0] == 0
    monkeypatch.chdir(new)
    assert f"belongs to another project ({plain})" in run(capsys, "load")[1]


@pytest.mark.parametrize("real", ["beside", "expected name"])
@pytest.mark.parametrize("copy", ["inside", "beside"])
def test_an_old_copy_and_the_real_memory_are_both_named(
    repo, stored, real, copy, tmp_path, capsys, monkeypatch
):
    outer = tmp_path / "renamed.memory"
    old = tmp_path / "saved"
    shutil.copytree(stored, old)
    assert main(["add", NEWER]) == 0
    new = repo.rename(tmp_path / "renamed")
    place = stored.rename(outer if real == "expected name" else tmp_path / "notes-2026.memory")
    if copy == "inside":
        outer.mkdir(exist_ok=True)
        old = old.rename(outer / "proj.memory")
    monkeypatch.chdir(new)
    out = stops(capsys, place, old)
    assert entry(place, repo, 2) in out and entry(old, repo, 1) in out


def test_a_name_that_cannot_be_shown_gets_no_command(repo, stored, tmp_path, capsys):
    odd = stored.rename(tmp_path / "first\npart.memory")
    code, out = run(capsys, "load")
    assert code == 0 and commands(out) == []
    assert f"{tmp_path / 'first part.memory'} (owner: {repo}; notes written: 1)" in out
    quoted = odd.rename(tmp_path / "- it's one.memory")
    assert commands(run(capsys, "load")[1]) == [str(quoted)]


def test_a_name_that_cannot_be_shown_asks_for_the_exact_folder(repo, stored, tmp_path, capsys):
    odd = stored.rename(tmp_path / "first\npart.memory")
    out = run(capsys, "load")[1]
    assert "run its command" not in out
    exact = f"run `memory init` in the folder {repo}, with `--path` and the exact folder."
    assert exact in out
    backup = tmp_path / "backup.memory"
    shutil.copytree(odd, backup)
    out = run(capsys, "load")[1]
    assert commands(out) == [str(backup)]
    assert "run its command" in out and exact in out
    assert init(capsys, "--path", str(odd))[0] == 0
    assert FACT in run(capsys, "load")[1]


def test_a_renamed_plain_folder_names_its_memory(tmp_path, monkeypatch, capsys):
    plain = tmp_path / "plain"
    plain.mkdir()
    monkeypatch.chdir(plain)
    assert init(capsys)[0] == 0
    assert main(["add", FACT]) == 0
    new, memory = rename(plain, tmp_path / "plain.memory")
    monkeypatch.chdir(new)
    stops(capsys, memory)
    assert init(capsys, "--path", str(memory))[0] == 0
    assert FACT in run(capsys, "load")[1]


@pytest.mark.parametrize("then", ["renamed", "link lost"])
def test_a_copied_project_keeps_the_memory_that_init_gave_it(
    repo, stored, then, capsys, monkeypatch
):
    before = (stored / "facts" / "main.jsonl").read_bytes()
    twin = repo.parent / "twin"
    shutil.copytree(repo, twin, symlinks=True)
    monkeypatch.chdir(twin)
    assert init(capsys)[0] == 0
    assert main(["add", NEWER]) == 0
    memory = twin.parent / "twin.memory"
    if then == "renamed":
        twin, memory = rename(twin, memory, "twin2")
        monkeypatch.chdir(twin)
    else:
        (twin / "memory-bank").unlink()
    assert main(["add", "A third note of the copy"]) == 0
    out = run(capsys, "load")[1]
    assert NEWER in out and "A third note" in out and FACT not in out
    assert (twin / "memory-bank").resolve() == memory.resolve()
    assert (stored / "facts" / "main.jsonl").read_bytes() == before


# --- the folder `<name>.memory-old` -------------------------------------------------


def test_a_new_project_under_an_old_name_hears_whose_the_old_copy_is(
    repo, stored, capsys, monkeypatch
):
    old_copy = repo.parent / "proj.memory-old"
    shutil.copytree(stored, old_copy)
    rename(repo, stored)
    new_repo(repo)
    monkeypatch.chdir(repo)
    code, out = init(capsys)
    assert code == 0, out
    said = f"{old_copy} (owner: {repo}; notes written: 1) is a memory of another project."
    assert said in out and "memory migrate" not in out and commands(out) == []
    assert FACT not in run(capsys, "load")[1]
    code, out = run(capsys, "migrate", "--yes")
    assert code == 1 and said in out and not (stored / "notes" / "README.md").exists()


@pytest.mark.parametrize("kind", ["no commit", "no git"])
def test_setup_stops_when_nothing_shows_whose_the_old_copy_is(tmp_path, kind, monkeypatch, capsys):
    folder = tmp_path / "plain"
    folder.mkdir()
    monkeypatch.chdir(folder)
    assert init(capsys)[0] == 0
    assert main(["add", FACT]) == 0
    (tmp_path / "plain.memory").rename(tmp_path / "plain.memory-old")
    (folder / "memory-bank").unlink()
    if kind == "no commit":
        git(folder, "init", "-q", "-b", "main")
    code, out = init(capsys)
    assert code == 1 and "run `memory migrate --yes`" in out
    assert not (tmp_path / "plain.memory").exists()


@pytest.mark.parametrize("record", [True, False], ids=["record", "no record"])
def test_the_projects_own_old_copy_keeps_the_advice(repo, stored, record, capsys):
    shutil.copytree(repo, repo.parent / "copy", symlinks=True)
    if record:
        shutil.copytree(stored, repo.parent / "proj.memory-old")
    else:
        stored.rename(repo.parent / "proj.memory-old")
        (repo / "memory-bank").unlink()
        (repo / ".git" / "cairnkit-memory").unlink()
    code, out = init(capsys)
    assert code == 1 and "run `memory migrate --yes`" in out
