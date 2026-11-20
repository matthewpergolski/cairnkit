"""At a stop: keep the behavior stories true to the code that this session changed.

A story asks for an agent's words only at the stop of a session whose own code changes reach its
subject (`docs_asks`). The owner's switch `docs_stories` in config.toml decides what happens:

- auto: one ask line for the agent in the stop's block. A stop with no other block blocks once.
- board: no ask. A card with `source: docs` for each subject, which the tool moves to done when
  the story's fingerprint matches the shape again.
- off: nothing.

The session state keeps what this session looked at and asked (`docs` in the state file):

    {"seen": "<sha1 of the session's code files>", "asked": ["<subject key>", ...],
     "seeded": true, "busy": false}

So a stop with no new code change costs three or four git calls and reads no shape, and each
subject is asked once. This module imports no shape module. Each step fails quiet: a missed ask
costs less than a stop that fails.
"""

from __future__ import annotations

import ast
import contextlib
import hashlib
from pathlib import Path

from cairnkit import cards, deadline
from cairnkit.memory import Memory
from cairnkit.paths import run_git
from cairnkit.session import is_junk_path, is_memory_path, load_state, save_state

AUTO, BOARD, OFF = "auto", "board", "off"
# Each subject comes from Python code today, so only a Python change can reach one.
CODE_GLOB = "*.py"
# Files read from git at one stop to tell a code change from a format or comment change.
SHOWS = 20
SOURCE = "docs"
STOP_BY = "tool:docs-stop"
SAVE_BY = "tool:docs-save"
MATCHES = "the story's fingerprint matches the shape again"


def mode(memory: Memory) -> str:
    return memory.config.get("docs_stories", AUTO)


def at_stop(memory: Memory, session: str) -> str | None:
    """The ask line for this stop in auto mode. In board mode it posts cards and says nothing."""
    current = mode(memory)
    if current == OFF:
        return None
    state = load_state(memory, session)
    if state is None:
        return None
    docs = state.get("docs") or {}
    if docs.get("busy"):
        return None
    root = memory.project.root
    work = session_code(root, memory.dir, state.get("start_head") or "")
    if work is None:
        return None
    base, paths = work
    seen = digest(root, base, paths)
    if seen == docs.get("seen"):
        return None
    line, keys, seeded = None, [], False
    if paths:
        from cairnkit import docs_asks

        # A look that the time budget or an error ends leaves `busy`, so a project too large
        # for the budget costs it once in a session, not at each stop.
        remember(memory, session, seen, [], False, busy=True)
        line, keys, seeded = docs_asks.run(
            memory,
            CodeChanges(root, base, paths),
            asked=set(docs.get("asked") or ()),
            seeded=bool(docs.get("seeded")),
            board=current == BOARD,
        )
    remember(memory, session, seen, keys, seeded)
    return line


def remember(
    memory: Memory, session: str, seen: str, keys: list[str], seeded: bool, busy: bool = False
) -> None:
    state = load_state(memory, session)
    if state is None:
        return
    docs = state.get("docs") or {}
    asked = list(docs.get("asked") or [])
    asked += [key for key in keys if key not in asked]
    seeded = seeded or bool(docs.get("seeded"))
    state["docs"] = {"seen": seen, "asked": asked, "seeded": seeded, "busy": busy}
    save_state(memory, session, state)


def session_code(root: Path, memdir: Path, start_head: str) -> tuple[str, list[str]] | None:
    """The commit that the session started from, and the code files that differ from it now:
    in its commits, in the worktree, or new and untracked. After a switch or a rebase, the
    start commit is not under HEAD, so only the worktree counts. None when git gave no answer."""
    head = run_git(root, "rev-parse", "HEAD", timeout=2.0)
    if not head:
        return None
    base = start_head or head
    if base != head and run_git(root, "merge-base", "--is-ancestor", base, "HEAD") is None:
        base = head
    cuts = deadline.git_cuts()
    tracked = run_git(root, "diff", "--name-only", "-z", base, "--", CODE_GLOB, timeout=2.0)
    others = run_git(
        root, "ls-files", "-z", "--others", "--exclude-standard", "--", CODE_GLOB, timeout=2.0
    )
    if tracked is None or others is None or deadline.git_cuts() != cuts:
        return None
    found = {
        path
        for path in [*tracked.split("\0"), *others.split("\0")]
        if path and not is_junk_path(path) and not is_memory_path(path, root, memdir)
    }
    return base, sorted(found)


def digest(root: Path, base: str, paths: list[str]) -> str:
    """What the session's code looks like now, from file stats. An edit changes it, and a
    commit of the same edit does not."""
    parts = [base]
    for path in paths:
        try:
            stat = (root / path).stat()
            parts.append(f"{path}\0{stat.st_mtime_ns}\0{stat.st_size}")
        except OSError:
            parts.append(f"{path}\0gone")
    return hashlib.sha1("\n".join(parts).encode()).hexdigest()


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
    at most SHOWS from git. A file that git could not read in time counts as no change."""

    def __init__(self, root: Path, base: str, paths: list[str]):
        self.root, self.base, self.paths = root, base, set(paths)
        self._known: dict[str, frozenset[str] | None] = {}
        self._shows = 0

    def in_files(self, paths: tuple[str, ...]) -> bool:
        """True when a definition changed in one of these files."""
        return any(self._changed(path) != frozenset() for path in sorted(self.paths & set(paths)))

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
            new = (self.root / path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            new = None
        if self._shows >= SHOWS:
            return frozenset()
        self._shows += 1
        cuts = deadline.git_cuts()
        old = run_git(self.root, "show", f"{self.base}:{path}", timeout=2.0)
        if deadline.git_cuts() != cuts:
            return frozenset()
        return changed_names(old, new)


def docs_of(card: dict) -> dict:
    """The subject fields of a card that this module made, else an empty dict."""
    found = card.get("docs")
    return found if card.get("source") == SOURCE and isinstance(found, dict) else {}


def close_cards(memory: Memory, keys: set[str], by: str) -> list[str]:
    """Move each open card that the tool made for one of these subjects to done."""
    moved = []
    for card in cards.read_all(memory):
        if docs_of(card).get("subject") not in keys:
            continue

        def finish(card: dict) -> dict | None:
            if card["state"] not in cards.OPEN:
                return None
            card = cards.moved(card, "done", by, MATCHES)
            card["done_by"] = {"kind": "said", "ref": MATCHES}
            return card

        with contextlib.suppress(cards.CardBusy):
            if cards.update(memory, card["id"], finish):
                moved.append(card["id"])
    return moved
