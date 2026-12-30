"""The answers that slow test files keep are always the answers that git gives now."""

import shutil
import subprocess

import pytest
from conftest import add_worktree, git
from git_answers import CONFIG_READS, QUESTIONS, kept_answers

from cairnkit import paths

ASKED = [*sorted(QUESTIONS), *((*read, r"core\.hookspath") for read in sorted(CONFIG_READS))]


def answers(folder):
    return {ask: paths.run_git(folder, *ask) for ask in ASKED}


def include(repo):
    (repo / "more.cfg").write_text("[core]\n\thooksPath = one\n")
    git(repo, "config", "include.path", "../more.cfg")


CHANGES = {
    "hooks path": lambda repo: git(repo, "config", "core.hooksPath", "other"),
    "branch": lambda repo: git(repo, "switch", "-qc", "next"),
    "detached": lambda repo: git(repo, "checkout", "-q", "--detach"),
    "remote head": lambda repo: git(
        repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main"
    ),
    "worktree config": lambda repo: (
        git(repo, "config", "extensions.worktreeConfig", "true"),
        git(repo, "config", "--worktree", "core.hooksPath", "mine"),
    ),
    "a repo inside": lambda repo: git(repo / "sub", "init", "-q", "-b", "inner"),
    "damaged": lambda repo: (repo / ".git" / "HEAD").unlink(),
    "no repo": lambda repo: shutil.rmtree(repo / ".git"),
}


@pytest.mark.parametrize("change", CHANGES)
def test_a_kept_answer_is_never_older_than_the_repo(repo, change):
    (repo / "sub").mkdir()
    with kept_answers():
        before = [answers(repo), answers(repo / "sub")]
        CHANGES[change](repo)
        kept = [answers(repo), answers(repo / "sub")]
    asked = [answers(repo), answers(repo / "sub")]
    assert kept == asked
    assert asked != before, "the change changes an answer"


def _next(folder):
    git(folder, "switch", "-qc", "next")


def _hooks_path(file, value):
    file.write_text(f"[core]\n\thooksPath = {value}\n")


def _through_a_link(repo, other, _patch):
    (other / "link").symlink_to(repo / "sub")
    return other / "link", lambda: _next(repo)


def _git_dir(repo, other, patch):
    patch.setenv("GIT_DIR", str(other / ".git"))
    return repo, lambda: _next(other)


def _damaged_inside(repo, _other, _patch):
    (repo / "sub" / ".git").mkdir()
    return repo / "sub", lambda: _next(repo)


def _damaged_head_inside(repo, _other, _patch):
    git(repo / "sub", "init", "-q")
    (repo / "sub" / ".git" / "HEAD").write_text("no branch\n")
    return repo / "sub", lambda: _next(repo)


def _worktree_include(repo, other, _patch):
    _hooks_path(other / "more.cfg", "one")
    git(repo, "config", "extensions.worktreeConfig", "true")
    git(repo, "config", "--worktree", "include.path", str(other / "more.cfg"))
    return repo, lambda: _hooks_path(other / "more.cfg", "two")


def _include_by_variable(repo, other, patch):
    _hooks_path(other / "more.cfg", "one")
    patch.setenv("GIT_CONFIG_COUNT", "1")
    patch.setenv("GIT_CONFIG_KEY_0", "include.path")
    patch.setenv("GIT_CONFIG_VALUE_0", str(other / "more.cfg"))
    return repo, lambda: _hooks_path(other / "more.cfg", "two")


def _config_by_variable(repo, other, patch):
    _hooks_path(other / "more.cfg", "one")
    patch.setenv("GIT_CONFIG", str(other / "more.cfg"))
    return repo, lambda: _hooks_path(other / "more.cfg", "two")


def _system_config(repo, other, patch):
    _hooks_path(other / "more.cfg", "one")
    patch.delenv("GIT_CONFIG_NOSYSTEM")
    patch.setenv("GIT_CONFIG_SYSTEM", str(other / "more.cfg"))
    return repo, lambda: _hooks_path(other / "more.cfg", "two")


def _common_folder(repo, other, _patch):
    (repo / ".git" / "commondir").write_text(f"{other / '.git'}\n")
    return repo, lambda: git(other, "config", "core.hooksPath", "two")


def _folder_gone(repo, _other, _patch):
    return repo / "sub", lambda: (repo / "sub").rmdir()


def _git_gone(repo, other, patch):
    program = other / "bin" / "git"
    program.parent.mkdir()
    program.write_text(f'#!/bin/sh\nexec "{shutil.which("git")}" "$@"\n')
    program.chmod(0o755)
    patch.setenv("PATH", str(program.parent))
    return repo, program.unlink


@pytest.mark.parametrize(
    "setup",
    [
        _through_a_link,
        _git_dir,
        _damaged_inside,
        _damaged_head_inside,
        _worktree_include,
        _include_by_variable,
        _config_by_variable,
        _system_config,
        _common_folder,
        _folder_gone,
        _git_gone,
    ],
)
def test_a_setup_that_reads_other_files_gets_no_old_answer(repo, tmp_path, monkeypatch, setup):
    (repo / "sub").mkdir()
    other = tmp_path / "other"
    other.mkdir()
    git(other, "init", "-q", "-b", "main")
    folder, change = setup(repo, other, monkeypatch)
    with kept_answers():
        before = answers(folder)
        change()
        kept = answers(folder)
    asked = answers(folder)
    assert kept == asked
    assert asked != before, "the change changes an answer"


def test_a_change_in_an_included_config_file_is_seen(repo):
    include(repo)
    with kept_answers():
        assert paths.run_git(repo, "config", "--get", "core.hooksPath") == "one"
        (repo / "more.cfg").write_text("[core]\n\thooksPath = two\n")
        assert paths.run_git(repo, "config", "--get", "core.hooksPath") == "two"


def test_a_linked_worktree_keeps_its_own_answers(repo):
    path = add_worktree(repo, "wip")
    with kept_answers():
        kept = [answers(repo), answers(path)]
    assert kept == [answers(repo), answers(path)] and kept[0] != kept[1]


def test_git_starts_once_for_the_same_question_and_a_test_keeps_its_own_run(repo, monkeypatch):
    starts = []
    real = subprocess.Popen.__init__
    monkeypatch.setattr(
        subprocess.Popen, "__init__", lambda self, *a, **k: starts.append(a) or real(self, *a, **k)
    )
    with kept_answers():
        first, starts_once = answers(repo), len(starts)
        assert answers(repo) == first and starts_once == len(starts) == len(ASKED)

        def no_git(*_args, **_kwargs):
            raise FileNotFoundError("git")

        monkeypatch.setattr(subprocess, "run", no_git)
        assert set(answers(repo).values()) == {None}
