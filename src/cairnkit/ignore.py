"""Keep local files out of git with .git/info/exclude (shared by all worktrees)."""

from __future__ import annotations

import os
from pathlib import Path

from cairnkit import plainfile
from cairnkit.paths import (
    Project,
    disk_spelling,
    enclosing_trees,
    holds_project,
    run_git,
    tree_env,
)
from cairnkit.selection import clean_path, shell_word
from cairnkit.store import changing

HEADER = "# Private project memory (a link to a folder outside the repo)"


def _lines(path: Path) -> list[str]:
    return plainfile.read_text(path, errors=plainfile.KEEP_BYTES).splitlines()


def _write(path: Path, lines: list[str]) -> None:
    plainfile.write_text(path, "\n".join(lines) + "\n", errors=plainfile.KEEP_BYTES)


def missing_lines(path: Path, lines: list[str]) -> list[str]:
    have = set(_lines(path)) if path.is_file() else set()
    return [line for line in lines if line not in have]


def append_lines(path: Path, lines: list[str], header: str = HEADER) -> None:
    """Add lines under one header. Older versions wrote the header again with each new line."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with changing(path):
        old = _lines(path) if path.is_file() else []
        lines = [line for line in lines if line not in old]  # another command can have added one
        if not lines:
            return
        first = old.index(header) if header in old else len(old)
        kept = old[: first + 1] + [line for line in old[first + 1 :] if line != header]
        head = [] if header in old else [header]
        _write(path, [*kept, *head, *lines])


def exclude_file(project: Project) -> Path | None:
    if project.common_dir is None:
        return None
    return project.common_dir / "info" / "exclude"


def drop_lines(project: Project, lines: list[str]) -> list[str]:
    """Take lines that the tool wrote back out of .git/info/exclude. Return the steps.

    A line above the header is the person's own, and it stays."""
    target = exclude_file(project)
    if target is None or not target.is_file():
        return []
    with changing(target):
        old = _lines(target)
        first = old.index(HEADER) if HEADER in old else len(old)
        found = [line for line in lines if line in old[first:]]
        if found:
            _write(target, old[:first] + [line for line in old[first:] if line not in found])
            return [f"remove {', '.join(found)} from {target}"]
    return []


def remove_file(path: Path, checkout: Path) -> None:
    """Remove a file the tool wrote, and each folder that this leaves empty, up to the checkout.

    Nothing behind a link goes: the file there is not one that the tool wrote."""
    if plainfile.through_link(checkout, path):
        return
    path.unlink()
    for folder in path.parents:
        if folder == checkout or any(folder.iterdir()):
            return
        folder.rmdir()


NO_ANSWER = "git gave no answer, so nobody can tell whether it tracks this file"


def is_tracked(project: Project, rel: str, checkout: Path | None = None) -> bool:
    """True when git tracks rel in checkout, or cannot say: never risk a write to a tracked file."""
    return git_tracks(project, rel, checkout) is not False


def git_tracks(project: Project, rel: str, checkout: Path | None = None) -> bool | None:
    """Whether git tracks rel in checkout (default: the discovery root). None when it cannot say."""
    if not project.is_git:
        return False
    listed = run_git(checkout or project.root, "ls-files", "--", rel)
    return None if listed is None else bool(listed)


def tracked_where_it_is(path: Path) -> bool | None:
    """Whether a repo tracks the file that path leads to. A link can leave the checkout. None when
    git cannot say, so leave the file as it is."""
    real = Path(os.path.realpath(path))
    folder = next(parent for parent in real.parents if parent.is_dir())
    name = disk_spelling(folder, real.relative_to(folder).as_posix())
    listed = run_git(folder, "ls-files", "--", name, env=tree_env())
    if listed is None:  # no repo there, or git cannot say
        return None if any(os.path.lexists(p / ".git") for p in real.parents) else False
    return bool(listed)


def keep_out_of_git(project: Project, memdir: Path) -> list[str]:
    """Exclude memdir in each work tree that holds it and the project, then prove it with git.

    Return one problem for each work tree where git can still commit the memory. Another repo,
    such as one that backs up the memory folder, is the owner's own history: it stays as it is.
    """
    problems = []
    real = memdir.resolve()
    for tree in enclosing_trees(real):
        if not holds_project(project, tree):
            continue
        rel = real.relative_to(tree).as_posix()
        env = tree_env()
        common = run_git(tree, "rev-parse", "--path-format=absolute", "--git-common-dir", env=env)
        if common:
            target = Path(common) / "info" / "exclude"
            line = f"/{rel}"
            if missing_lines(target, [line]):
                append_lines(target, [line])
        if run_git(tree, "ls-files", "--", rel, env=env):
            problems.append(
                f"git in {clean_path(tree)} tracks files in the memory folder "
                f"{clean_path(memdir)}. "
                f"Remove them from its index: git -C {shell_word(tree)} rm -r --cached -- "
                f"{shell_word(rel)}"
            )
        elif run_git(tree, "check-ignore", "-q", rel, env=env) is None:
            problems.append(
                f"git in {clean_path(tree)} does not ignore the memory folder "
                f"{clean_path(memdir)}, "
                "so `git add -A` "
                "there can commit it. A .gitignore rule there overrides the exclude. "
                "Move the memory out of that work tree."
            )
    return problems


def exclude(project: Project, lines: list[str], dry_run: bool = False) -> list[str]:
    """Add lines to .git/info/exclude. Return the steps (done or planned)."""
    target = exclude_file(project)
    if target is None:
        return []
    missing = missing_lines(target, lines)
    if not missing:
        return []
    if not dry_run:
        append_lines(target, missing)
    return [f"add {', '.join(missing)} to {target}"]
