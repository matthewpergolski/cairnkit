"""At a stop: keep the behavior stories true to the code that this session changed.

A story asks for an agent's words only at the stop of a session whose own code changes reach its
subject (`docs_asks`). The owner's switch `docs_stories` in config.toml decides what happens:

- auto: ask lines for the agent. A moved story may block a stop by itself, once. A seed only
  rides on a block that runs for another reason, else the next prompt says it (`hookrun`).
- board: no ask. A card with a `docs` field for each subject, which the tool moves to done when
  the story's fingerprint matches the shape again.
- off: nothing.

What counts as this session's change: each Python file that differs from what it was when the
session started. Its compare base is, in this order:

1. the commit after the last HEAD move that the session did not make and that changed the file
   (a pull, merge, switch, reset or rebase; the reflog tells them from a commit or an amend);
2. its content at the session start, when it was dirty or untracked then (`code_at_start` keeps
   it as a git blob);
3. the start commit.

The session state keeps what this session looked at and asked (`docs` in the state file):

    {"seen": "<sha1 of the session's code files>", "retry": "<sha1>", "asked": ["<key>", ...],
     "seeded": true, "busy": false, "head": "<sha>", "bases": {"<path>": "<sha>"},
     "waiting": {"key": "<subject key>", "line": "<seed line>"}}

So a stop with no new code change reads no shape, and each subject is asked once. A look that
git cut short keeps no `seen`, so the next stop looks again, once. A look that ran out of time
sets `busy`, and the step is off for the rest of the session. This module imports no shape
module. Each step fails quiet: a missed ask costs less than a stop that fails.
"""

from __future__ import annotations

import ast
import contextlib
import hashlib
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from cairnkit import cards, deadline, plainfile
from cairnkit.memory import Memory
from cairnkit.paths import run_git
from cairnkit.session import is_junk_path, is_memory_path, load_state, save_state

AUTO, BOARD, OFF = "auto", "board", "off"
# Each subject comes from Python code today, so only a Python change can reach one.
CODE_GLOB = "*.py"
CODE_SUFFIX = ".py"
# Files read from git at one stop to tell a code change from a format or comment change.
SHOWS = 20
# Dirty files kept as blobs at a session start, and reflog lines read at a stop.
START_FILES = 200
REFLOG = 50
# Commits that a HEAD move from elsewhere left as compare bases. More gives no ask.
BASES = 8
# Reflog subjects of a HEAD move that the session made. A merge commit is not one of them.
OWN_MOVES = ("commit:", "commit (amend):", "commit (initial):")
STOP_BY = "tool:docs-stop"
SAVE_BY = "tool:docs-save"
MATCHES = "the story's fingerprint matches the shape again"


@dataclass(frozen=True)
class Said:
    """What a stop asks. A refresh may block by itself; a seed may not."""

    refresh: str | None = None
    seed: str | None = None
    seed_key: str | None = None


@dataclass(frozen=True)
class Work:
    """The session's code at a stop: each changed file and the git object it is compared with."""

    head: str
    bases: dict[str, str]
    seen: str
    olds: dict[str, str]


def mode(memory: Memory) -> str:
    return memory.config.get("docs_stories", AUTO)


def code_at_start(root: Path, paths: list[str]) -> dict[str, str]:
    """The Python files among the dirty and untracked paths of a session start, each as the id
    of a git blob with its content then. An empty id is a file whose content is not known."""
    if any('"' in p or "\\" in p for p in paths):
        # Git quotes a name with other than ASCII letters in these lists; ask again with -z.
        tracked = run_git(root, "diff", "--name-only", "-z", "HEAD", "--", CODE_GLOB, timeout=2.0)
        others = run_git(
            root, "ls-files", "-z", "--others", "--exclude-standard", "--", CODE_GLOB, timeout=2.0
        )
        listed = f"{tracked or ''}\0{others or ''}".split("\0")
        paths = [p for p in listed if p and not is_junk_path(p)]
    found = sorted(p for p in paths if p.endswith(CODE_SUFFIX) and (root / p).is_file())
    if not found:
        return {}
    kept, rest = found[:START_FILES], found[START_FILES:]
    ids = (run_git(root, "hash-object", "-w", "--", *kept, timeout=2.0) or "").split()
    if len(ids) != len(kept):
        ids = [""] * len(kept)
    return {**dict(zip(kept, ids, strict=True)), **dict.fromkeys(rest, "")}


def at_stop(memory: Memory, session: str) -> Said | None:
    """What this stop asks in auto mode. In board mode it posts cards and says nothing."""
    current = mode(memory)
    if current == OFF:
        return None
    state = load_state(memory, session)
    if state is None:
        return None
    docs = state.get("docs") or {}
    if docs.get("busy"):
        return None
    work = session_code(memory.project.root, memory.dir, state, docs)
    if work is None:
        return None
    waiting = docs.get("waiting") or {}
    held = Said(seed=waiting.get("line"), seed_key=waiting.get("key")) if waiting else None
    moved = {"head": work.head, "bases": work.bases}
    if work.seen == docs.get("seen"):
        if work.head != docs.get("head"):
            remember(memory, session, **moved)
        return held
    if not work.olds:
        remember(memory, session, seen=work.seen, **moved)
        return held
    from cairnkit import docs_asks

    remember(memory, session, busy=True, **moved)
    changes = CodeChanges(memory.project.root, work.olds)
    try:
        said, keys, seeded = docs_asks.run(
            memory,
            changes,
            asked=set(docs.get("asked") or ()),
            seeded=bool(docs.get("seeded")),
            board=current == BOARD,
        )
    except Exception:
        remember(memory, session, seen=work.seen, busy=False)
        return None
    partial = changes.partial and docs.get("retry") != work.seen
    remember(
        memory,
        session,
        seen=docs.get("seen") if partial else work.seen,
        retry=work.seen if partial else None,
        busy=deadline.git_stuck(),
        keys=keys,
        seeded=seeded,
        waiting={"key": said.seed_key, "line": said.seed} if said.seed else None,
    )
    return said if said.refresh or said.seed else None


def mark_said(memory: Memory, session: str, key: str) -> None:
    """The seed of this key was said or held for the next prompt: no more seeds this session."""
    remember(memory, session, keys=[key], seeded=True, waiting=None)


def remember(memory: Memory, session: str, keys: Iterable[str] = (), **fields: object) -> None:
    state = load_state(memory, session)
    if state is None:
        return
    docs = state.get("docs") or {}
    asked = list(docs.get("asked") or [])
    asked += [key for key in keys if key not in asked]
    fields["seeded"] = bool(fields.get("seeded")) or bool(docs.get("seeded"))
    state["docs"] = {**docs, **fields, "asked": asked}
    save_state(memory, session, state)


def _own(subject: str) -> bool:
    return subject.startswith(OWN_MOVES)


def foreign_moves(root: Path, last: str, head: str) -> list[tuple[str, str]] | None:
    """Each run of HEAD moves from `last` to `head` that the session did not make, as the commit
    before it and the commit after it. With no reflog that reaches `last`, the whole move counts.
    None when git gave no answer."""
    cuts = deadline.git_cuts()
    listed = run_git(root, "reflog", "-n", str(REFLOG), "--format=%H %gs", timeout=2.0)
    if listed is None and deadline.git_cuts() != cuts:
        return None
    entries = [line.partition(" ")[::2] for line in (listed or "").splitlines()]
    at = next((n for n, (sha, _) in enumerate(entries) if sha == last), None)
    if at is None:
        return [(last, head)]
    spans: list[tuple[str, str]] = []
    before = last
    for sha, subject in reversed(entries[:at]):
        if not _own(subject):
            if spans and spans[-1][1] == before:
                spans[-1] = (spans[-1][0], sha)
            else:
                spans.append((before, sha))
        before = sha
    return spans


def _names(listed: str | None, root: Path, memdir: Path) -> set[str]:
    return {
        path
        for path in (listed or "").split("\0")
        if path and not is_junk_path(path) and not is_memory_path(path, root, memdir)
    }


def session_code(root: Path, memdir: Path, state: dict, docs: dict) -> Work | None:
    """The session's code files at this stop and the base of each (see the module docstring).
    None when git gave no answer or the session has too many bases."""
    cuts = deadline.git_cuts()
    head = run_git(root, "rev-parse", "HEAD", timeout=2.0)
    if not head:
        return None
    start = state.get("start_head") or head
    last = docs.get("head") or start
    bases = dict(docs.get("bases") or {})
    if head != last:
        for old, new in foreign_moves(root, last, head) or []:
            args = ("diff", "--name-only", "-z", old, new, "--", CODE_GLOB)
            moved = run_git(root, *args, timeout=2.0)
            bases.update(dict.fromkeys(_names(moved, root, memdir), new))
    if len(set(bases.values())) > BASES:
        return None
    tracked = run_git(root, "diff", "--name-only", "-z", start, "--", CODE_GLOB, timeout=2.0)
    others = run_git(
        root, "ls-files", "-z", "--others", "--exclude-standard", "--", CODE_GLOB, timeout=2.0
    )
    found = (_names(tracked, root, memdir) - set(bases)) | _names(others, root, memdir)
    for sha in sorted(set(bases.values())):
        differ = run_git(root, "diff", "--name-only", "-z", sha, "--", CODE_GLOB, timeout=2.0)
        found |= {path for path in _names(differ, root, memdir) if bases.get(path) == sha}
    if deadline.git_cuts() != cuts:
        return None
    paths = sorted(found)
    olds = {}
    start_code = state.get("code_start") or {}
    for path in paths:
        if path in bases:
            olds[path] = f"{bases[path]}:{path}"
        elif path not in start_code:
            olds[path] = f"{start}:{path}"
        elif start_code[path]:
            olds[path] = start_code[path]
    return Work(head, bases, digest(root, start, bases, paths), olds)


def digest(root: Path, base: str, bases: dict[str, str], paths: list[str]) -> str:
    """What the session's code looks like now, from file stats. An edit changes it, and a
    commit of the same edit does not."""
    parts = [base, *(f"{path}\0{sha}" for path, sha in sorted(bases.items()))]
    for path in paths:
        try:
            stat = (root / path).stat()
            parts.append(f"{path}\0{stat.st_mtime_ns}\0{stat.st_size}")
        except OSError:
            parts.append(f"{path}\0gone")
    return hashlib.sha1("\n".join(parts).encode()).hexdigest()


def blob_id(data: bytes) -> str:
    """The id that git gives a blob of these bytes, with no filter."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def _without_docstrings(tree: ast.AST) -> ast.AST:
    kinds = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if (
            isinstance(node, kinds)
            and body
            and isinstance(body[0], ast.Expr)
            and isinstance(body[0].value, ast.Constant)
            and isinstance(body[0].value.value, str)
        ):
            node.body = body[1:] or [ast.Pass()]
    return tree


def _bound(node: ast.AST) -> list[str]:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return [node.name]
    targets = (
        node.targets
        if isinstance(node, ast.Assign)
        else [node.target]
        if isinstance(node, ast.AnnAssign)
        else []
    )
    return [target.id for target in targets if isinstance(target, ast.Name)]


def definitions(text: str) -> dict[str, str] | None:
    """Each definition of a module by its name there (`ask`, `Party`, `Party.reply_to`,
    `Party.save`), as an AST dump with no docstrings, so format and comments do not count. The
    key "" holds the module statements that define no name. Imports count for nothing. None
    when the text does not parse."""
    try:
        tree = _without_docstrings(ast.parse(text))
    except (SyntaxError, ValueError, RecursionError):
        return None
    found: dict[str, str] = {}
    rest: list[ast.AST] = []
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        if isinstance(node, ast.ClassDef):
            outer: list[ast.AST] = [*node.bases, *node.keywords, *node.decorator_list]
            for item in node.body:
                names = _bound(item)
                found.update({f"{node.name}.{name}": ast.dump(item) for name in names})
                outer += [] if names else [item]
            found[node.name] = "\n".join(ast.dump(item) for item in outer)
            continue
        names = _bound(node)
        found.update({name: ast.dump(node) for name in names})
        rest += [] if names else [node]
    found[""] = "\n".join(ast.dump(node) for node in rest)
    return found


def changed_names(old: str | None, new: str | None) -> frozenset[str] | None:
    """The definitions that differ between two texts of a file; a side that is None is a file
    that is not there. None means the whole file: a side does not parse, or a statement that
    defines no name changed."""
    before = definitions(old) if old is not None else {"": ""}
    after = definitions(new) if new is not None else {"": ""}
    if before is None or after is None:
        return None
    found = frozenset(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
    return None if "" in found else found


def _names_match(name: str, changed: frozenset[str] | None) -> bool:
    return changed is None or any(name == q or name.endswith("." + q) for q in changed)


class CodeChanges:
    """What this session changed in the code itself, in each of its files, read once each and
    at most SHOWS from git. `olds` gives the git object that each file is compared with. A file
    that git could not read counts as no change, and sets `partial`."""

    def __init__(self, root: Path, olds: dict[str, str]):
        self.root, self.olds = root, olds
        self.paths = set(olds)
        self.partial = False
        self._known: dict[str, frozenset[str] | None] = {}
        self._shows = 0

    def in_parts(self, parts: list[tuple[str, str]]) -> bool:
        """True when one of these parts, a dotted name and its file, changed."""
        return any(
            path in self.paths and _names_match(name, self._changed(path)) for name, path in parts
        )

    def _changed(self, path: str) -> frozenset[str] | None:
        if path not in self._known:
            self._known[path] = self._read(path)
        return self._known[path]

    def _read(self, path: str) -> frozenset[str] | None:
        try:
            data = plainfile.read_bytes(self.root / path)
        except OSError:
            data = None
        old = self.olds[path]
        if data is not None and blob_id(data) == old:
            return frozenset()
        if self._shows >= SHOWS:
            self.partial = True
            return frozenset()
        self._shows += 1
        cuts = deadline.git_cuts()
        before = run_git(self.root, "show", old, timeout=2.0)
        if deadline.git_cuts() != cuts:
            self.partial = True
            return frozenset()
        new = None if data is None else data.decode("utf-8", errors="replace")
        return changed_names(before, new)


def docs_of(card: dict) -> dict:
    """The subject fields of a card that this module made, else an empty dict."""
    found = card.get("docs")
    return found if isinstance(found, dict) else {}


def close_cards(memory: Memory, keys: set[str], by: str) -> list[str]:
    """Move each open card that the tool made for one of these subjects to done."""
    moved = []
    for card in cards.read_all(memory):
        if docs_of(card).get("subject") not in keys:
            continue

        def finish(card: dict) -> dict | None:
            if card["state"] not in cards.OPEN or not docs_of(card):
                return None
            card = cards.moved(card, "done", by, MATCHES)
            card["done_by"] = {"kind": "said", "ref": MATCHES}
            return card

        with contextlib.suppress(cards.CardBusy):
            if cards.update(memory, card["id"], finish):
                moved.append(card["id"])
    return moved
