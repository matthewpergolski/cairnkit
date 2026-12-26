"""The `repo` fixture copies one repository, so no test may see what another test did."""

from __future__ import annotations

from conftest import copy_repo, git


def state(root):
    return {
        # First, because `git status` repairs a stale index.
        "stale": git(root, "diff-files").splitlines(),
        "commits": git(root, "log", "--all", "--format=%an <%ae> %s").splitlines(),
        "branches": git(root, "branch", "--format=%(refname:short)").splitlines(),
        "changes": git(root, "status", "--porcelain", "--ignored").splitlines(),
        "topic": git(root, "config", "--default", "", "test.topic").strip(),
        "files": {p.name: p.read_text() for p in root.iterdir() if p.is_file()},
        "hook": (root / ".git" / "hooks" / "pre-commit").exists(),
    }


NEW = {
    "commits": ["Test <test@example.invalid> init"],
    "branches": ["main"],
    "changes": [],
    "stale": [],
    "topic": "",
    "files": {"README.md": "test\n", ".gitignore": ".worktrees/\n"},
    "hook": False,
}


def test_a_copy_does_not_show_what_another_test_did(repo, repo_template, tmp_path):
    assert state(repo) == NEW

    with (repo / "README.md").open("a") as fh:  # the same file, so a link would show it
        fh.write("changed\n")
    git(repo, "checkout", "-q", "-b", "other")
    git(repo, "commit", "-q", "-am", "change")
    git(repo, "config", "test.topic", "changed")
    (repo / ".git" / "hooks" / "pre-commit").write_text("#!/bin/sh\nexit 1\n")
    (repo / "left.txt").write_text("left\n")
    assert all(state(repo)[key] != NEW[key] for key in NEW if key != "stale")

    assert state(copy_repo(repo_template, tmp_path / "next" / "proj")) == NEW
