"""A total time budget for one command, so that a slow git cannot outlast a hook timeout.

Without a total, each git call has its own timeout, and many calls add up past the agent's hook
timeout. The agent then starts with no memory. Each budget is under the shortest timeout of any
adapter for that event (see `adapters.py`). A test holds them to that.
"""

from __future__ import annotations

import contextlib
import math
import time
from collections.abc import Iterator

COMMAND_BUDGET = {
    "session-start": 7.0,  # timeout 10
    "pre-invocation": 3.0,  # timeout 10, but it runs before every model call
    "subagent-start": 7.0,  # timeout 10
    "load": 7.0,
    "before-shell": 3.0,  # timeout 5
    "helper-call": 3.0,  # timeout 5
    "subagent-stop": 3.0,  # timeout 5
    "after-shell": 3.0,  # timeout 5
    "post-tool": 3.0,  # timeout 5
    "prompt": 3.0,  # timeout 5
    "pre-compact": 3.0,  # timeout 5
    "stop": 20.0,  # timeout 30
    # No hook runs it. An owner waits at a terminal, but never for a stuck git.
    "board": 5.0,
    # No hook runs these, but a tool that runs one should get an answer as fast as its shortest
    # hook. With the wait for the write lock (`store.WRITE_LOCK_FLOOR`), they stay under 5.
    "add": 3.0,
    "card": 3.0,
    "change": 3.0,
    "keep": 3.0,
    "purge": 3.0,
}

_end: float | None = None
_git_stuck = False
_build_stuck = False
_build_cuts = 0
_git_cuts = 0
_git_failures = 0
_cuts_at_start = 0
_command_start = (0, 0)


def left() -> float:
    """The seconds left in the budget. With no budget, there is no limit."""
    return math.inf if _end is None else _end - time.monotonic()


def has_time() -> bool:
    return left() > 0 and not git_stuck()


def git_stuck() -> bool:
    """True after a git call used its whole timeout. Inside a budget, git is not called again."""
    return _end is not None and _git_stuck


def git_cuts() -> int:
    """How many git calls of this process got no answer. Compare two reads, one before a step.

    A failed exit is an answer: git said no. A timeout, a call past the budget and a git that does
    not run are not. A caller must not read those as "no repo" or as "no branch".
    """
    return _git_cuts


def git_cuts_in_budget() -> int:
    """How many git calls got no answer since the outermost budget with a limit began, as in the
    project discovery of a command (COMMAND_BUDGET)."""
    return _git_cuts - _cuts_at_start


def note_git_cut() -> None:
    global _git_cuts
    _git_cuts += 1


def git_unsure() -> int:
    """How many git calls of this process gave no sure answer: the cuts, and the calls that ended
    with an error (`paths.run_git`). No note ends, and none is left out, on such an answer."""
    return _git_cuts + _git_failures


def note_git_failure() -> None:
    global _git_failures
    _git_failures += 1


def note_git_timeout() -> None:
    global _git_stuck
    _git_stuck = _end is not None


def build_stuck() -> bool:
    """True after a lookup of the running build used its whole timeout. It asks the folder of an
    editable install, so one that hangs must not cost its time again in the same command."""
    return _build_stuck


def build_cuts() -> int:
    """How many lookups of the running build got no answer. Git in the project can still answer."""
    return _build_cuts


def note_build_cut(hung: bool) -> None:
    global _build_cuts, _build_stuck
    _build_cuts += 1
    _build_stuck = _build_stuck or hung


def new_command() -> None:
    """A command starts. It counts its own cuts, and it asks for the running build again.

    Only `cli.main` calls this. `memory mcp` runs for long after it, and looks up no build."""
    global _build_stuck, _command_start
    _build_stuck = False
    _command_start = _git_cuts, _build_cuts


def command_cuts() -> tuple[int, int]:
    """The git calls, and the lookups of the running build, with no answer in this command."""
    return _git_cuts - _command_start[0], _build_cuts - _command_start[1]


@contextlib.contextmanager
def within(seconds: float | None) -> Iterator[None]:
    """Run the block with at most this many seconds left. None adds no limit."""
    global _end, _git_stuck, _cuts_at_start
    before = _end
    if seconds is not None:
        if before is None:
            _cuts_at_start = _git_cuts
        end = time.monotonic() + seconds
        _end = end if before is None else min(before, end)
    try:
        yield
    finally:
        _end = before
        if before is None:
            _git_stuck = False
