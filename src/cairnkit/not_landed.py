"""The answers "this commit is not in that commit", which the tidy keeps for its next run.

The tidy asks git about the branch of each short-term note. For a branch that is still open, the
answer is the same until the branch or a main line moves, and it is the slowest one to find.

Only this "no" is kept, with the two full commit ids. So the file can make a note wait, but it can
never end one: each end still comes from git. A file that cannot be read holds no answers.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
from collections.abc import Iterator
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path

from cairnkit import plainfile

FOLDER = "not-landed"
MOST = 1000  # pairs in one file, about 85 KB. A note needs one for each main line, 4 at most.
_PAIR = re.compile(r"([0-9a-f]{40}|[0-9a-f]{64}) ([0-9a-f]{40}|[0-9a-f]{64})")


@dataclass
class _Run:
    old: dict[str, None]
    used: dict[str, None] = field(default_factory=dict)  # in the order of use
    asked: bool = False


_run: ContextVar[_Run | None] = ContextVar("not_landed", default=None)


def _read(path: Path, repo: str) -> dict[str, None]:
    with contextlib.suppress(OSError, ValueError, LookupError, TypeError, RecursionError):
        data = json.loads(plainfile.read_text(path, encoding="utf-8"))
        if data["repo"] == repo and isinstance(data["pairs"], list):
            found = [p for p in data["pairs"] if isinstance(p, str) and _PAIR.fullmatch(p)]
            return dict.fromkeys(found[-MOST:])
    return {}


@contextlib.contextmanager
def kept(folder: Path, common_dir: Path) -> Iterator[None]:
    """In this block, `known` reads the answers of earlier runs, and `keep` adds to them.

    All worktrees of a repo share one file. Another program can write it at the same time. So the
    end reads it again and replaces it whole. An answer that is lost is asked again.
    """
    repo = str(common_dir)
    path = folder / f"{hashlib.sha1(repo.encode()).hexdigest()[:16]}.json"
    run = _Run(_read(path, repo))
    token = _run.set(run)
    try:
        yield
    finally:  # also when a time limit ends the block, so that the next run goes on from here
        _run.reset(token)
        if run.asked:
            older = [pair for pair in _read(path, repo) if pair not in run.used]
            text = json.dumps({"repo": repo, "pairs": [*older, *run.used][-MOST:]}) + "\n"
            with contextlib.suppress(OSError):
                path.parent.mkdir(parents=True, exist_ok=True)
                plainfile.write_text(path, text, encoding="utf-8")


def known(tip: str, base: str) -> bool:
    """True when an earlier answer says that `tip` is not in `base`."""
    run, pair = _run.get(), f"{tip} {base}"
    if run is None or (pair not in run.old and pair not in run.used):
        return False
    run.used.pop(pair, None)
    run.used[pair] = None
    return True


def keep(tip: str, base: str) -> None:
    run, pair = _run.get(), f"{tip} {base}"
    if run is not None and _PAIR.fullmatch(pair):
        run.used[pair] = None
        run.asked = True
