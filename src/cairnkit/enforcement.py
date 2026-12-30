"""Is the check that a rule names really there? `enforced_by` is only a claim."""

from __future__ import annotations

import ast
import os
import re
import warnings
from collections import deque
from pathlib import Path

from cairnkit import detect, githook, plainfile
from cairnkit.paths import Project


def _has_word(text: str, word: str) -> bool:
    return bool(re.search(rf"(?<![\w-]){re.escape(word)}(?![\w-])", text))


def _names_word(paths: list[Path], word: str) -> bool:
    for path in paths:
        try:
            if _has_word(plainfile.read_text(path, encoding="utf-8", errors="replace"), word):
                return True
        except OSError:
            continue
    return False


def _git_hook(project: Project, name: str) -> bool:
    if githook.is_running(project, name):
        return name != "commit-msg" or githook.guard_installed(project)
    folder = githook.git_folder(project) if project.is_git else None
    return bool(folder) and os.access(folder / name, os.X_OK)


_DEFS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
_STAR = "*"


def _bound(body: list[ast.stmt]) -> dict[str, ast.AST]:
    """Each name that this level of the code binds, with its last binding. Not what a function or
    a class holds. `from x import *` binds `*`."""
    found: dict[str, ast.AST] = {}
    queue: deque[ast.AST] = deque(body)
    while queue:
        node = queue.popleft()
        if isinstance(node, _DEFS):
            found[node.name] = node
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            found |= {item.asname or item.name.partition(".")[0]: node for item in node.names}
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            found[node.id] = node
        else:
            queue.extend(ast.iter_child_nodes(node))
    return found


def _holds_no_test(base: ast.expr, top: dict[str, ast.AST]) -> bool:
    """`object`, or a class of `unittest`: these give a class no test."""
    if isinstance(base, ast.Attribute):
        return isinstance(base.value, ast.Name) and base.value.id == "unittest"
    if not isinstance(base, ast.Name):
        return False
    made = top.get(base.id)
    if made is None:
        return base.id == "object"
    return isinstance(made, ast.ImportFrom) and made.module == "unittest"


def _member(
    cls: ast.ClassDef, name: str, top: dict[str, ast.AST], seen: tuple[ast.AST, ...] = ()
) -> ast.AST | bool | None:
    """What defines this name in the class or in a parent in the same file. False when nothing
    does, and None when a parent from another file, a decorator or other code can give it."""
    own = _bound(cls.body)
    if name in own:
        return own[name]
    unsure = bool(cls.decorator_list or cls.keywords) or _STAR in own
    for base in cls.bases:
        if _holds_no_test(base, top):
            continue
        parent = top.get(base.id) if isinstance(base, ast.Name) else None
        if parent in seen:
            continue
        known = isinstance(parent, ast.ClassDef)
        found = _member(parent, name, top, (*seen, cls)) if known else None
        if found:
            return found
        unsure = unsure or found is None
    return None if unsure else False


def _python_test(text: str, names: list[str]) -> bool | None:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            top = _bound(ast.parse(text).body)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None
    first, *rest = names
    found = top.get(first, None if _STAR in top else False)
    if found is False and not rest:  # a short form: the test without its class
        classes = [node for node in top.values() if isinstance(node, ast.ClassDef)]
        found = next((own[first] for cls in classes if first in (own := _bound(cls.body))), False)
    for name in rest:
        if not isinstance(found, ast.ClassDef):
            break
        found = _member(found, name, top)
    else:
        return isinstance(found, _DEFS) or (False if found is False else None)
    return False if found is False or isinstance(found, _DEFS) else None


# A whole line of comment in most languages, and what can be a comment beside code.
_COMMENT_LINE = re.compile(r"^[ \t]*(?://|/\*|\*[ \t]|#(?!\[)|--|<!--).*$", re.MULTILINE)
_COMMENT_PART = re.compile(r"/\*.*?\*/|[ \t](?://|#|--[ \t]).*?$", re.MULTILINE | re.DOTALL)


def _other_test(text: str, names: list[str]) -> bool | None:
    """In another language, a test often has its name in a text, so only a comment is left out."""
    code = _COMMENT_LINE.sub("", text)
    if not _has_word(code, names[-1]):
        # A class can take the test from a parent, and nothing here reads that language.
        return None if names[:-1] and _has_word(code, names[-2]) else False
    return _has_word(_COMMENT_PART.sub("", code), names[-1]) or None


def _test(root: Path, value: str) -> bool | None:
    """`FILE`, or `FILE::NAME` and `FILE::Class::name[case]` as pytest writes one test."""
    file, _, test = value.partition("::")
    names = test.partition("[")[0].split("::")
    if not test or not os.path.isfile(root / file):
        return not test and os.path.exists(root / file)
    try:
        text = plainfile.read_text(root / file, encoding="utf-8", errors="replace")
    except OSError:
        return None
    return (_python_test if file.endswith(".py") else _other_test)(text, names)


def check_exists(project: Project, ref: str) -> bool | None:
    """True or False when a script can look. None for a type that it cannot look at."""
    kind, _, value = ref.partition(":")
    root = project.root
    if kind == "githook":
        return _git_hook(project, value)
    if kind == "test":
        return _test(root, value)
    if kind == "ci":
        ci = [p for glob in detect.CI_GLOBS for p in sorted(root.glob(glob))]
        return _names_word(ci, value)
    if kind == "lint":
        return _names_word(detect.entries(root)[0], value.partition(":")[0])
    return None


def is_false(project: Project, state: dict) -> bool:
    """True when the rule names a check that is not there. A failed look claims nothing."""
    return _look(project, state) is False


def is_unsure(project: Project, state: dict) -> bool:
    """True when the rule names one test and nobody can say that the test is there."""
    ref = str(state.get("enforced_by") or "")
    return ref.startswith("test:") and _look(project, state) is None


def _look(project: Project, state: dict) -> bool | None:
    ref = state.get("enforced_by")
    try:
        return check_exists(project, ref) if ref else None
    except Exception:
        return None
