"""Ask git once, not hundreds of times, for an answer that cannot have changed.

A replay of 20 turns starts git about 1,300 times in one process. Most of these calls ask where
the repo and its hooks are, what its config holds and which branch is out. `kept_answers` keeps
such an answer for one test, next to the text of each file that git reads for it. When a file
changes, git is asked again. Each other question goes to git. So does each question in a setup
where git can read more files than these, such as a linked worktree or an included config.
"""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

QUESTIONS = {
    ("rev-parse", "--show-toplevel"),
    ("rev-parse", "--path-format=absolute", "--git-common-dir"),
    ("rev-parse", "--path-format=absolute", "--git-path", "hooks"),
    ("symbolic-ref", "--quiet", "--short", "HEAD"),
    ("symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD"),
    ("config", "--get", "core.hooksPath"),
}
CONFIG_READS = {("config", "--local", "--get"), ("config", "--local", "--get-regexp")}
READ = ("HEAD", "config", "config.worktree", "refs/remotes/origin/HEAD")
# With one of these, git takes its repo or its config from a place that `_state` does not read.
ELSEWHERE = re.compile(r"GIT_(DIR|COMMON_DIR|WORK_TREE|CONFIG(?!_GLOBAL$|_NOSYSTEM$).*)")
GOOD_HEAD = re.compile(rb"ref: refs/\S+\s*|[0-9a-f]{40,64}\s*")
REAL_RUN = subprocess.run


def _text(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except OSError:
        return None


def _plain(env: dict[str, str]) -> bool:
    """True when git reads no config but that of the repo, and finds the repo from the folder."""
    return (
        env.get("GIT_CONFIG_GLOBAL") == os.devnull
        and env.get("GIT_CONFIG_NOSYSTEM") == "1"
        and not any(ELSEWHERE.fullmatch(name) for name in env)
    )


def _state(cwd: Path) -> tuple | None:
    """What git reads for each question in QUESTIONS, or None when only git can tell. `cwd` has
    no links, because git looks for the repo from the real folder."""
    if not cwd.is_dir():
        return None
    for folder in (cwd, *cwd.parents):
        found = folder / ".git"
        if (folder / "HEAD").exists() or found.is_file():  # a git folder, or a linked worktree
            return None
        if found.is_dir():
            texts = [_text(found / name) for name in READ]
            # Git passes by a damaged `.git` and reads the repo around it.
            whole = GOOD_HEAD.fullmatch(texts[0] or b"") and all(
                (found / name).is_dir() for name in ("objects", "refs")
            )
            more = any((found / name).exists() for name in ("reftable", "commondir"))
            if not whole or more or any(b"include" in (text or b"").lower() for text in texts[1:3]):
                return None
            return (os.path.realpath(found), *texts)
    return None


class _Subprocess:
    """The `subprocess` module as `cairnkit.paths` sees it, with a `run` that keeps answers."""

    def __init__(self) -> None:
        self.kept: dict[tuple, subprocess.CompletedProcess] = {}

    def __getattr__(self, name: str):
        return getattr(subprocess, name)

    def run(self, argv, **options):
        ask, env = tuple(argv[1:]), options.get("env") or {}
        known = ask in QUESTIONS or (len(ask) == 4 and ask[:3] in CONFIG_READS)
        # A test that puts its own `run` in place, or its own git config, always gets it.
        if not known or subprocess.run is not REAL_RUN or not _plain(env):
            return subprocess.run(argv, **options)
        cwd = Path(options["cwd"]).absolute()
        real = Path(os.path.realpath(cwd))
        state, program = _state(real), shutil.which(argv[0], path=env.get("PATH"))
        if state is None or program is None:
            return subprocess.run(argv, **options)
        key = (ask, str(cwd), real, state, program, frozenset(env.items()))
        if key not in self.kept:
            self.kept[key] = subprocess.run(argv, **options)
        return self.kept[key]


@contextlib.contextmanager
def kept_answers() -> Iterator[None]:
    """Keep answers inside the block. It has its own patch, so `monkeypatch.undo()` keeps it."""
    from cairnkit import paths

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(paths, "subprocess", _Subprocess())
        yield
