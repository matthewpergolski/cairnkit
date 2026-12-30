"""When git gives no answer in time, the project and its memory are still the same ones."""

from __future__ import annotations

import pytest
from conftest import add_worktree, git
from test_bare_worktrees import worktrees_of_a_bare_repo

from cairnkit import deadline, paths
from cairnkit.cli import main
from cairnkit.paths import find_project, project_key, resolve_memory_dir

COMMON, TREES, TOP = "--git-common-dir", "worktree", "--show-toplevel"


@pytest.fixture
def silent(monkeypatch):
    """Git gives no answer to these questions."""

    def use(*questions):
        real = paths.run_git

        def run_git(cwd, *args, **more):
            if any(question in args for question in questions):
                deadline.note_git_cut()
                return None
            return real(cwd, *args, **more)

        monkeypatch.setattr(paths, "run_git", run_git)

    return use


def places(tmp_path, repo, kind):
    if kind == "main":
        return repo
    if kind == "linked":
        return add_worktree(repo, "feat")
    if kind in ("bare", "bare in .git"):
        folder = "b.git" if kind == "bare" else "hub/.git"
        return worktrees_of_a_bare_repo(tmp_path / "b", folder)[0]
    source = tmp_path / "part"
    source.mkdir()
    git(source, "init", "-q")
    git(source, "-c", "user.name=T", "-c", "user.email=t@example.invalid",
        "commit", "-q", "--allow-empty", "-m", "first")  # fmt: skip
    git(repo, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(source), "part")
    return repo / "part"


@pytest.mark.parametrize("kind", ["main", "linked", "bare", "bare in .git", "submodule"])
@pytest.mark.parametrize("lost", [(COMMON,), (TREES,), (COMMON, TREES), (TOP,)])
def test_the_project_is_the_same_without_an_answer(tmp_path, repo, silent, kind, lost):
    place = places(tmp_path, repo, kind)
    known = find_project(place)
    silent(*lost)
    found = find_project(place)
    assert found.is_git
    assert project_key(found) == project_key(known)
    for name in ("root", "main_root", "home"):
        assert getattr(found, name).resolve() == getattr(known, name).resolve(), name
    assert {c.resolve() for c in found.checkouts} <= {c.resolve() for c in known.checkouts}


def test_a_worktree_with_no_answer_reads_the_memory_of_its_repo(repo, mem, silent, monkeypatch):
    other = add_worktree(repo, "feat")
    (other / "memory-bank").unlink(missing_ok=True)
    (repo / ".git" / "cairnkit-memory").unlink(missing_ok=True)
    monkeypatch.chdir(other)
    silent(COMMON, TREES)
    assert resolve_memory_dir(find_project(other))[0].resolve() == mem.resolve()
    assert main(["load"]) == 0
    assert not (other / "cairnkit-memory").exists() and not (other.parent / "feat.memory").exists()
