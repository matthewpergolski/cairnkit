"""Session state for hooks: what changed since the session started.

The state lives in `<memory>/.sessions/<id>.json`. It is local, small and safe
to delete.
"""

from __future__ import annotations

import contextlib
import hashlib
import itertools
import json
import os
import re
import tempfile
import time
from pathlib import Path, PurePosixPath

from cairnkit import deadline, plainfile
from cairnkit.autotidy import WRITER as AUTO_TIDY_WRITER
from cairnkit.clock import now, stamp
from cairnkit.install_source import SKIP_DIRS, SKIP_SUFFIXES
from cairnkit.load import changed_paths
from cairnkit.memory import Memory
from cairnkit.paths import current_branch, run_git, writer_name
from cairnkit.reading import note_files
from cairnkit.secretscan import mask
from cairnkit.selection import areas_for_paths, name

KEEP_DAYS = 7
OTHERS_LIMIT = 2000
KEY_LIMIT = 80
# Reflog actions that make a new commit in this checkout. A merge, a pull or a switch brings
# the commits of other people, so it is not here. Nor is a merge that a person finished by hand.
OWN_COMMIT = re.compile(r"^(?!commit \(merge\))(commit|revert|cherry-pick)\b")
REFLOG_LIMIT = "500"
# Owner prompts between two blocks for work, when the agent answers each one with a fact. An agent
# that always writes then sees at most 3 blocks in 20 turns, the limit of tests/test_stop_replay.py.
WORK_GAP = 6
# Helper checkouts read at one stop. Each costs about five git calls inside the stop's budget.
HELPER_LIMIT = 8
WORK_CHANGED = "The work changed in this session, and no fact records it."
OWNER_SAID = "The owner stated something that only this conversation holds, and no fact records it."
BOTH_CHANGED = (
    "The owner stated something that only this conversation holds, and the work changed. No fact "
    "records either."
)
# The memory folder is outside the work, so a capture check names the notes that changed there.
NOTE_FOLDERS = ("notes", "branches")
NOTES_SHOWN = 5
JUNK_DIRS = frozenset(SKIP_DIRS) | {
    ".venv",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".tox",
    ".eggs",
    "coverage",
    ".idea",
    ".vscode",
}
JUNK_SUFFIXES = (*SKIP_SUFFIXES, ".orig", ".rej")
JUNK_NAMES = frozenset({".DS_Store", "Thumbs.db"})
SOURCE_NAMES = frozenset(
    {"Makefile", "Dockerfile", "Containerfile", "justfile", "Rakefile", "Gemfile"}
)
SOURCE_SUFFIXES = frozenset(
    {
        ".py",
        ".pyi",
        ".toml",
        ".md",
        ".rst",
        ".txt",
        ".js",
        ".jsx",
        ".ts",
        ".tsx",
        ".mjs",
        ".cjs",
        ".go",
        ".rs",
        ".java",
        ".kt",
        ".rb",
        ".php",
        ".c",
        ".h",
        ".cc",
        ".cpp",
        ".hpp",
        ".sql",
        ".sh",
        ".bash",
        ".zsh",
        ".yml",
        ".yaml",
        ".json",
        ".css",
        ".html",
        ".vue",
        ".svelte",
        ".gradle",
        ".cs",
        ".fs",
        ".swift",
    }
)


def state_path(memory: Memory, session_id: str) -> Path:
    key = session_id or "default"
    safe = re.sub(r"[^A-Za-z0-9._-]", "-", key)
    if safe != key or len(safe) > KEY_LIMIT:
        # Pi keys are long paths with one prefix. A cut or a replaced character must not join two.
        safe = f"{safe[:KEY_LIMIT]}-{hashlib.sha256(key.encode()).hexdigest()[:16]}"
    return memory.dir / ".sessions" / f"{safe}.json"


def _inside_repo(root: Path, folder: Path | None) -> str | None:
    if folder is None:
        return None
    try:
        rel = Path(folder).resolve().relative_to(Path(root).resolve())
    except ValueError:
        return None
    text = rel.as_posix()
    if text in ("", "."):
        return None
    return text


def _pathspecs(root: Path, memory_dir: Path | None) -> list[str]:
    specs = [".", ":(exclude)memory-bank", ":(exclude).memory-path"]
    rel = _inside_repo(root, memory_dir)
    if rel:
        specs.append(f":(exclude){rel}")
    return specs


def is_memory_path(path: str, root: Path, memory_dir: Path | None) -> bool:
    norm = path.replace("\\", "/")
    if norm in ("memory-bank", ".memory-path") or norm.startswith(
        ("memory-bank/", ".memory-path/")
    ):
        return True
    rel = _inside_repo(root, memory_dir)
    return bool(rel and (norm == rel or norm.startswith(rel + "/")))


def _untracked_paths(root: Path) -> list[str]:
    out = run_git(root, "status", "--porcelain", "--untracked-files=all", timeout=2.0) or ""
    found = []
    for line in out.splitlines():
        if len(line) < 4 or line[:2] != "??":
            continue
        raw = line[3:]
        if len(raw) >= 2 and raw[0] == '"' and raw[-1] == '"':
            raw = raw[1:-1].replace('\\"', '"').replace("\\\\", "\\")
        if raw:
            found.append(raw)
    return found


def is_junk_path(path: str) -> bool:
    """True when a path is filler (.log, caches, editor debris), tracked or not."""
    parts = PurePosixPath(path).parts
    if not parts or any(part in JUNK_DIRS for part in parts):
        return True
    name = parts[-1]
    return name in JUNK_NAMES or name.endswith(JUNK_SUFFIXES)


def durable_untracked(path: str) -> bool:
    """True when an untracked path is source worth a capture check."""
    if is_junk_path(path):
        return False
    name = PurePosixPath(path).name
    if name in SOURCE_NAMES:
        return True
    return PurePosixPath(name).suffix.lower() in SOURCE_SUFFIXES


def _durable_tracked_paths(root: Path, memory_dir: Path | None) -> list[str]:
    """Tracked paths that changed under HEAD, minus memory and junk."""
    specs = _pathspecs(root, memory_dir)
    listed = run_git(root, "diff", "--name-only", "HEAD", "--", *specs, timeout=2.0) or ""
    paths = []
    for path in listed.splitlines():
        if not path or is_memory_path(path, root, memory_dir) or is_junk_path(path):
            continue
        if path not in paths:
            paths.append(path)
    return paths


def _work_paths(root: Path, memory_dir: Path | None) -> tuple[list[str], list[str]]:
    """The durable tracked paths that changed under HEAD, and the durable untracked paths."""
    durable = _durable_tracked_paths(root, memory_dir)
    untracked = sorted(
        path
        for path in _untracked_paths(root)
        if durable_untracked(path) and not is_memory_path(path, root, memory_dir)
    )
    return durable, untracked


def _work(
    root: Path, memory_dir: Path | None, paths: tuple[list[str], list[str]] | None = None
) -> tuple[str, str, list[str]]:
    """HEAD, the diff of durable tracked paths, and the durable untracked paths. No junk."""
    durable, untracked = paths or _work_paths(root, memory_dir)
    head = run_git(root, "rev-parse", "HEAD", timeout=2.0) or ""
    diff = (run_git(root, "diff", "HEAD", "--", *durable, timeout=2.0) or "") if durable else ""
    return head, diff, untracked


def _digest(head: str, diff: str, untracked: list[str]) -> str:
    return hashlib.sha1("\0".join(("durable-v1", head, diff, *untracked)).encode()).hexdigest()


def fingerprint(root: Path, memory_dir: Path | None = None) -> str:
    """A hash of the work that a later session could need a fact about. Junk does not count."""
    return _digest(*_work(root, memory_dir))


def note_helpers(memory: Memory, session_id: str, paths: list[str]) -> None:
    """Keep the other checkouts where a helper of this session worked. Only a main stop calls it.

    A Claude Code helper with `isolation: "worktree"` works in its own worktree, with the session
    key of its parent. Its changes are not in this checkout, so the capture check reads them there.
    Only the live markers of this session name a checkout, so the work of another session never
    counts. The value is the work seen at the last look, empty before the first.
    """
    root = memory.project.root.resolve()
    state = load_state(memory, session_id)
    if state is None:
        return
    helpers = state.setdefault("helper_checkouts", {})
    new = [path for path in paths if path not in helpers and Path(path).resolve() != root]
    if new:
        helpers.update(dict.fromkeys(new, ""))
        save_state(memory, session_id, state)


def _helper_work(memory: Memory, seen: dict[str, str]) -> dict[str, str]:
    """The work of each helper checkout that holds changes or commits that this checkout lacks.

    A checkout that is gone, or that git could not read in time, is left out, so it is no change.
    """
    project = memory.project
    present = {path.resolve() for path in project.checkouts} - {project.root.resolve()}
    wanted = [path for path in seen if Path(path).resolve() in present][:HELPER_LIMIT]
    if not wanted:
        return {}
    base = run_git(project.root, "rev-parse", "HEAD", timeout=2.0) or ""
    found = {}
    for path in wanted:
        cuts = deadline.git_cuts()
        head, diff, untracked = _work(Path(path), memory.dir)
        args = ("merge-base", "--is-ancestor", head, base)
        merged = bool(head and base) and run_git(project.root, *args, timeout=2.0) is not None
        if deadline.git_cuts() == cuts and (diff or untracked or not merged):
            found[path] = _digest(head, diff, untracked)
    return found


def files_outside_git(root: Path, memory_dir: Path | None) -> list[str]:
    """Files that git does not hold and could not bring back, such as an ignored .env.local.

    A folder that git does not know at all counts as one entry, and it is left out. Most of those
    are build output, and a stop must not ask about each `rm -rf .next`.
    """
    listed = run_git(root, "ls-files", "-z", "--others", "--directory", timeout=2.0) or ""
    found = [
        path
        for path in listed.split("\0")
        if path
        and not path.endswith("/")
        and not is_junk_path(path)
        and not is_memory_path(path, root, memory_dir)
    ]
    return found[:OTHERS_LIMIT]


def _deleted(root: Path, *commits: str) -> set[str]:
    args = ("diff", "--name-only", "--diff-filter=D", "-M", *commits)
    return set((run_git(root, *args, timeout=2.0) or "").splitlines())


def _deleted_here(root: Path, head: str) -> set[str]:
    """What this checkout deleted since `head`: in the worktree, or in a commit that it made.

    The HEAD reflog says which moves made a commit here. With no entry for `head`, the reflog is
    off or too old to say, so only the worktree counts. A missed question costs less than a false
    one.
    """
    found = _deleted(root, "HEAD")
    log = run_git(root, "log", "-g", "-n", REFLOG_LIMIT, "--format=%H%x00%gs", "HEAD", timeout=2.0)
    moves = [line.split("\0", 1) for line in (log or "").splitlines()]
    if head not in (move[0] for move in moves):
        return found
    for (new, action), (old, _) in itertools.pairwise(moves):
        if new == head:
            break
        if OWN_COMMIT.match(action):
            found |= _deleted(root, old, new)
    return found


def tracked_files_gone(root: Path, memory_dir: Path | None, head: str) -> list[str]:
    """Files that the start commit held and this session deleted. A rename is not a deletion.

    A file removed by commits from elsewhere (pull, merge, rebase, switch) is not in the list.
    """
    # After a switch or a rebase, a file can be missing only because its branch is not here.
    if run_git(root, "merge-base", "--is-ancestor", head, "HEAD", timeout=2.0) is None:
        return []
    specs = _pathspecs(root, memory_dir)
    args = ("diff", "--name-only", "--diff-filter=D", "-M", head, "--", *specs)
    listed = run_git(root, *args, timeout=2.0) or ""
    gone = [path for path in listed.splitlines() if path and not is_junk_path(path)]
    if not gone:
        return []
    here = _deleted_here(root, head)
    return [path for path in gone if path in here]


def mark_loaded(memory: Memory, session_id: str, text: str) -> None:
    """Record what this session has read, so that later news repeats none of it."""
    state = load_state(memory, session_id) or {}
    if "start" not in state:
        start_session(memory, session_id)
        state = load_state(memory, session_id) or {}
    state["loaded_at"] = stamp(now())
    state["shown"] = sorted(fact_id for fact_id in memory.states if f"[{fact_id}]" in text)
    root = memory.project.root
    state["writers"] = sorted({*state.get("writers", []), writer_name(root)})
    paths = changed_paths(root, current_branch(root))
    state["areas"] = sorted(areas_for_paths(paths, memory.config["areas"]))
    save_state(memory, session_id, state)


def hold_load(memory: Memory, session_id: str, text: str) -> None:
    """Keep the load for a tool that cannot add context at session start."""
    state = load_state(memory, session_id) or {}
    state["held_load"] = text
    save_state(memory, session_id, state)


def take_load(memory: Memory, session_id: str) -> str | None:
    state = load_state(memory, session_id)
    if not state or not state.get("held_load"):
        return None
    text = state.pop("held_load")
    save_state(memory, session_id, state)
    return text


def load_state(memory: Memory, session_id: str) -> dict | None:
    try:
        return json.loads(plainfile.read_text(state_path(memory, session_id)))
    except (OSError, ValueError):
        return None


def save_state(memory: Memory, session_id: str, state: dict) -> None:
    write_state(memory, state_path(memory, session_id), state)


def write_state(memory: Memory, path: Path, state: dict) -> None:
    """Write a JSON file in the sessions folder. Old session files go."""
    plainfile.inside(memory.dir, path.parent).mkdir(exist_ok=True)
    # Another hook of the same session may read it now. A rename gives it all or nothing.
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".state-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(state))
        os.replace(tmp, path)
    except BaseException:  # a hook's time budget can end it here
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    _prune(memory.dir, path.parent)


# A temp file of a write that a kill ended. A live write holds its file for far less.
STALE_TEMP = 3600


def _prune(memdir: Path, folder: Path) -> None:
    now_s = time.time()
    old_files = [(p, KEEP_DAYS * 86400) for p in plainfile.files_in(memdir, folder, "*.json")]
    old_files += [(p, STALE_TEMP) for p in plainfile.files_in(memdir, folder, ".state-*.tmp")]
    for old, age in old_files:
        if old.name == "asks.json":
            continue  # the pending asks of the memory, kept by their own days (pending_asks)
        try:
            if old.stat().st_mtime < now_s - age:
                old.unlink()
        except OSError:
            pass


def start_session(memory: Memory, session_id: str) -> None:
    root = memory.project.root
    head = run_git(root, "rev-parse", "HEAD", timeout=2.0) or ""
    paths = _work_paths(root, memory.dir)
    code: dict[str, str] = {}
    if memory.config.get("docs_stories") != "off":
        from cairnkit.docs_stop import code_at_start

        with contextlib.suppress(Exception):
            code = code_at_start(root, [*paths[0], *paths[1]])
    save_state(
        memory,
        session_id,
        {
            # The real clock, to compare with a file time. `started_at` follows MEMORY_NOW.
            "clock": time.time(),
            "started_at": stamp(now()),
            "start": _digest(*_work(root, memory.dir, paths)),
            "start_head": head,
            "others": files_outside_git(root, memory.dir),
            "writes": agent_writes(memory),
            # Work that was here before the session is not its change (`docs_stop`).
            "code_start": code,
        },
    )


def agent_writes(memory: Memory) -> int:
    """How many records anyone but auto-tidy has written. A rise means that a fact was written.

    A count has no tie, where a time has one-second steps.
    """
    return sum(record.get("writer") != AUTO_TIDY_WRITER for record in memory.records)


def capture_reasons(memory: Memory, session_id: str) -> list[str]:
    """At a stop: why this stop must ask for a fact. Each reason is given once.

    A statement is due when no fact followed it. Work is due when it changed since the last look,
    unless the agent already answered a block for work with no fact: only a later fact opens that
    again, and then only after WORK_GAP prompts. The work includes the checkouts of this session's
    helpers (see `note_helpers`). A session from an older tool starts here.
    """
    state = load_state(memory, session_id)
    if state is None or "writes" not in state:
        start_session(memory, session_id)
        return []
    root, wrote, prompts = memory.project.root, agent_writes(memory), state.get("prompts", 0)
    looked, wrote_before = time.time(), state["writes"]
    seen = state.get("helper_checkouts") or {}
    reasons = []
    said = state.pop("said", None)
    if said is not None and wrote <= said:
        reasons.append(OWNER_SAID)
    if wrote > state["writes"]:
        state.update(
            writes=wrote,
            settled=prompts,
            declined=False,
            start=fingerprint(root, memory.dir),
            helper_checkouts={**seen, **_helper_work(memory, seen)},
        )
    elif not state.get("declined") and prompts - state.get("settled", -WORK_GAP) >= WORK_GAP:
        now_work = fingerprint(root, memory.dir)
        helpers = _helper_work(memory, seen)
        if now_work != state.get("start") or any(seen.get(p) != h for p, h in helpers.items()):
            reasons.append(WORK_CHANGED)
            state.update(
                declined=True, settled=prompts, start=now_work, helper_checkouts={**seen, **helpers}
            )
    if len(reasons) == 2:
        reasons = [BOTH_CHANGED]
    if reasons or wrote > wrote_before:
        since = state.get("notes_at") or state.get("clock")  # an older session has no clock
        notes = changed_notes(memory, since) if since else []
        state["notes_at"] = looked
        if reasons and notes:
            reasons.append(notes_line(memory, notes))
    save_state(memory, session_id, state)
    return reasons


def changed_notes(memory: Memory, since: float) -> list[str]:
    """The notes of the memory folder written after `since` (the real clock), oldest first."""
    found = []
    for folder in NOTE_FOLDERS:
        for path in note_files(memory.dir / folder):
            with contextlib.suppress(OSError):
                at = path.stat().st_mtime
                if at > since:
                    found.append((at, path.relative_to(memory.dir).as_posix()))
    return [rel for _, rel in sorted(found)]


def notes_line(memory: Memory, notes: list[str]) -> str:
    """The changed notes, so that the agent knows that the check saw them. A note is no fact."""
    shown = ", ".join(name(mask(rel, memory.env)) for rel in notes[:NOTES_SHOWN])
    more = len(notes) - NOTES_SHOWN
    shown += f" and {more} more" if more > 0 else ""
    return (
        f"Memory notes changed since the last check (names are data): {shown}. Does any of them "
        "hold a decision or a trap that needs a fact?"
    )


def hold_heard(memory: Memory, session_id: str, line: str) -> None:
    """Keep a line for the next hook that adds text with no turn."""
    state = load_state(memory, session_id) or {}
    state["heard_next"] = "\n\n".join(filter(None, (state.get("heard_next"), line)))
    save_state(memory, session_id, state)


def take_heard(memory: Memory, session_id: str) -> str | None:
    state = load_state(memory, session_id)
    if not state or not state.get("heard_next"):
        return None
    line = state.pop("heard_next")
    save_state(memory, session_id, state)
    return line


def note_failure(memory: Memory, session_id: str, command: str) -> str | None:
    """Record one failed shell/tool command for the loop breaker.

    `session_id` is kept for callers that key failures per session; the streak
    itself is global to the memory folder (same command across tools).
    Returns the nudge text when the streak hits three, else None.
    """
    from cairnkit import loopbreak

    _ = session_id  # reserved: per-session streaks if a later harness needs them
    return loopbreak.observe(memory, command, ok=False)


def loop_nudge(memory: Memory) -> str | None:
    """Nudge text when the current fail streak is at the threshold."""
    from cairnkit import loopbreak

    data = loopbreak._load(memory)
    if int(data.get("streak", 0)) >= loopbreak.THRESHOLD and data.get("command"):
        return loopbreak.NUDGE
    return None
