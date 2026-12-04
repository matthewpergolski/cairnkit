"""The behavior shape of a project for `memory docs`: what can happen and what can change a thing.

No model, no network. The shape is a list of items of a closed set of kinds. Each item is one
fact that the code states in a literal. The shape says what can happen. It does not say in what
order, or under which conditions.

Names are full dotted import paths (`shop.models.Item`, `shop.views.close`), so two apps with
the same names stay apart. A line number is not part of an item's identity, so an edit that
moves code but does not change what it does leaves the shape the same.
"""

from __future__ import annotations

import ast
import json
import posixpath
import re
from collections import deque
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, fields
from enum import StrEnum
from functools import cached_property
from pathlib import Path

from cairnkit import docs_python as py
from cairnkit.docs_inventory import (
    PARSE_ERRORS,
    Language,
    ProjectInventory,
    first_sentence,
    read_file,
    read_json,
)


@dataclass(frozen=True, order=True)
class Source:
    """The file an item comes from. The line is for a reader who wants to open the code. It
    does not take part in equality or order, and the canonical JSON leaves it out."""

    path: str
    line: int = field(default=1, compare=False)


class FieldKind(StrEnum):
    CHOICES = "choices"
    BOOL = "bool"
    NULLABLE = "nullable"


@dataclass(frozen=True)
class Route:
    """An API route from a Django Ninja or FastAPI decorator.

    `before` names what the framework runs before the handler, outermost first: `auth=` for
    Django Ninja, and `dependencies=` and `Depends(...)` parameters for FastAPI. An empty
    `before` with `before_unknown` False means the code shows that nothing runs.
    `before_unknown` is True when more can run than the code shows, such as through a router
    that is mounted where the tool cannot see. `mounted` is False when the prefix that the route
    is served under is not known; `path` is then the route's own path."""

    method: str
    path: str
    mounted: bool
    handler: str
    before: tuple[str, ...]
    before_unknown: bool
    outcomes: tuple[int, ...]
    calls: tuple[str, ...]  # the project functions that the handler itself calls
    summary: str | None
    source: Source


@dataclass(frozen=True)
class CallSite:
    """A literal path in TypeScript or JavaScript that names a mounted Route."""

    route_path: str
    source: Source


@dataclass(frozen=True)
class Schedule:
    when: str  # as the config writes it, such as a cron line
    target: str  # the path or command that runs
    source: Source


@dataclass(frozen=True)
class Command:
    """A Django management command (`<app>/management/commands/<name>.py`)."""

    name: str
    summary: str | None
    calls: tuple[str, ...]
    source: Source


@dataclass(frozen=True)
class Model:
    name: str
    source: Source


@dataclass(frozen=True)
class StateField:
    model: str
    field: str
    kind: FieldKind
    values: tuple[str, ...]  # the stored values of a field with choices
    source: Source


@dataclass(frozen=True)
class Write:
    """One statement that sets state fields of a model. Each value is "set", "None", or the
    literal that the code writes."""

    model: str
    fields: tuple[tuple[str, str], ...]
    function: str
    source: Source


@dataclass(frozen=True)
class VariableWrite:
    """A module that writes rows of a model through a variable field name, and holds the name
    of one of its state fields as a string literal. It may not write that field."""

    model: str
    field: str
    source: Source


@dataclass(frozen=True)
class StateFunc:
    """A function whose return annotation is a union of the project's classes, or a Literal."""

    function: str
    returns: tuple[str, ...]
    source: Source


Item = (
    Route | CallSite | Schedule | Command | Model | StateField | Write | VariableWrite | StateFunc
)
Shape = tuple[Item, ...]


def _plain(value: object) -> object:
    if isinstance(value, Source):
        return value.path
    if isinstance(value, tuple):
        return [_plain(part) for part in value]
    return value


def item_json(item: Item) -> str:
    data = {"kind": type(item).__name__}
    data.update({spec.name: _plain(getattr(item, spec.name)) for spec in fields(item)})
    return json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def shape_json(items: Shape) -> str:
    """The one canonical text of a shape: each item once, in sorted order. The same items give
    the same bytes in any order, so a hash of it says whether the shape moved. The file of an
    item stays in it: a move to another file also changes the dotted names, and a call site or
    a schedule has no other name."""
    return "[" + ",".join(sorted({item_json(item) for item in items})) + "]"


@dataclass(frozen=True)
class StateGroup:
    """Fields of one model that hold one state, and each Write that sets one of them."""

    model: str
    fields: tuple[StateField, ...]
    writes: tuple[Write, ...]

    @property
    def name(self) -> str:
        first = self.fields[0].field
        return f"{first}*" if len(self.fields) > 1 else first


def state_groups(items: Shape) -> list[StateGroup]:
    """A field joins the group of a shorter field of its model when its name starts with that
    name and `_`, and one statement sets both. So `reply_to_code` joins `reply_to`, and a
    counter such as `reply_to_asked` that changes alone stays apart."""
    state = sorted(
        (item for item in items if isinstance(item, StateField)),
        key=lambda f: (f.model, len(f.field), f.field),
    )
    writes = sorted(
        (item for item in items if isinstance(item, Write)),
        key=lambda w: (w.source, w.function, w.fields),
    )
    together: set[tuple[str, str, str]] = set()
    for write in writes:
        names = sorted(name for name, _ in write.fields)
        together.update((write.model, a, b) for a in names for b in names if a != b)
    base: dict[tuple[str, str], str] = {}
    for item in state:
        base[(item.model, item.field)] = next(
            (
                base[(item.model, other.field)]
                for other in state
                if other.model == item.model
                and len(other.field) < len(item.field)
                and item.field.startswith(other.field + "_")
                and (item.model, other.field, item.field) in together
            ),
            item.field,
        )
    groups: dict[tuple[str, str], list[StateField]] = {}
    for item in state:
        groups.setdefault((item.model, base[(item.model, item.field)]), []).append(item)
    found = []
    for (model, _), members in sorted(groups.items()):
        names = {member.field for member in members}
        found.append(
            StateGroup(
                model=model,
                fields=tuple(members),
                writes=tuple(
                    w for w in writes if w.model == model and names & {n for n, _ in w.fields}
                ),
            )
        )
    return found


_ROUTE_VERBS = frozenset({"get", "post", "put", "patch", "delete", "head", "options"})
_OWNERS = {"NinjaAPI": "ninja", "Router": "ninja", "FastAPI": "fastapi", "APIRouter": "fastapi"}
_APPS = frozenset({"NinjaAPI", "FastAPI"})
_DEPENDS = frozenset({"Depends", "Security"})
_WRITE_CALLS = frozenset({"update", "create", "get_or_create", "update_or_create"})
_PAIR_CALLS = frozenset({"get_or_create", "update_or_create"})  # these give (row, made)
_ROW_CALLS = frozenset({"get", "create", "first", "last", "latest", "earliest"})
_QUERY_CALLS = frozenset(
    [
        "all",
        "alias",
        "annotate",
        "defer",
        "distinct",
        "exclude",
        "filter",
        "none",
        "only",
        "order_by",
        "prefetch_related",
        "reverse",
        "select_for_update",
        "select_related",
        "using",
    ]
)
_RELATIONS = frozenset({"ForeignKey", "OneToOneField", "ManyToManyField"})
# `list[Ticket]` and the like: a name of this type holds rows of the model.
_COLLECTIONS = frozenset(
    {
        "AbstractSet",
        "Collection",
        "Iterable",
        "Iterator",
        "List",
        "QuerySet",
        "Sequence",
        "Set",
        "frozenset",
        "list",
        "set",
        "tuple",
    }
)
_NULLABLE = frozenset(
    [
        "CharField",
        "DateField",
        "DateTimeField",
        "EmailField",
        "FilePathField",
        "GenericIPAddressField",
        "SlugField",
        "TextField",
        "TimeField",
        "URLField",
        "UUIDField",
    ]
)
_STATUS_NAME = re.compile(r"HTTP_(\d{3})(?:_|$)")
_COMMAND = re.compile(r"(?:^|/)management/commands/([A-Za-z][A-Za-z0-9_]*)\.py$")
_HOPS = 8  # re-exports, aliases and router chains to follow before the tool gives up


@dataclass
class _Module:
    path: str
    name: str
    text: str
    tree: ast.Module
    binds: dict[str, tuple[str, str | None]]  # bound name -> (module, attribute or None)
    functions: dict[str, ast.FunctionDef | ast.AsyncFunctionDef]  # top-level
    classes: dict[str, ast.ClassDef]  # top-level
    constants: dict[str, ast.expr]  # top-level `NAME = value`; the last one wins

    def defines(self, name: str) -> bool:
        return name in self.functions or name in self.classes or name in self.constants


def _binds(tree: ast.Module, module: str, is_init: bool) -> dict[str, tuple[str, str | None]]:
    found: dict[str, tuple[str, str | None]] = {}
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    found[alias.asname] = (alias.name, None)
                else:
                    top = alias.name.split(".")[0]
                    found[top] = (top, None)
        elif isinstance(node, ast.ImportFrom):
            base = py._relative_base(module, is_init, node.level) if node.level else ""
            if base is None:
                continue
            target = py._dotted(base, node.module)
            for alias in node.names:
                if alias.name != "*":
                    found[alias.asname or alias.name] = (target, alias.name)
    return found


def _constants(body: list[ast.stmt]) -> dict[str, ast.expr]:
    found: dict[str, ast.expr] = {}
    for node in body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    found[target.id] = node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            if isinstance(node.target, ast.Name):
                found[node.target.id] = node.value
        elif isinstance(node, ast.TypeAlias):
            found[node.name.id] = node.value
    return found


def _module(path: str, name: str, text: str, tree: ast.Module) -> _Module:
    return _Module(
        path=path,
        name=name,
        text=text,
        tree=tree,
        binds=_binds(tree, name, path.endswith("__init__.py")),
        functions={
            n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
        },
        classes={n.name: n for n in tree.body if isinstance(n, ast.ClassDef)},
        constants=_constants(tree.body),
    )


def _dotted_parts(expr: ast.expr) -> list[str] | None:
    """`a.b.c` as ["a", "b", "c"]; None for anything that is not a plain dotted name."""
    parts: list[str] = []
    while isinstance(expr, ast.Attribute):
        parts.append(expr.attr)
        expr = expr.value
    if not isinstance(expr, ast.Name):
        return None
    parts.append(expr.id)
    return parts[::-1]


class _Project:
    """The project's Python modules by import name, to give each name its full dotted path."""

    def __init__(self, modules: list[_Module], inv: ProjectInventory):
        self.modules: dict[str, _Module] = {}
        for mod in modules:
            self.modules.setdefault(mod.name, mod)
        self.names = {
            py.qualname(item.path, item.root)
            for item in inv.files
            if item.language is Language.PYTHON
        }
        self.names |= {name.rsplit(".", 1)[0] for name in self.names if "." in name}

    def canonical(self, dotted: str) -> str:
        """Follow re-exports to the module that defines the name: `events.models.Event` when
        `events/models/__init__.py` imports `Event` from `events.models.event` gives
        `events.models.event.Event`. A name outside the project stays as it is."""
        for _ in range(_HOPS):
            parts = dotted.split(".")
            at = next(
                (n for n in range(len(parts) - 1, 0, -1) if ".".join(parts[:n]) in self.modules),
                0,
            )
            if not at:
                return dotted
            mod = self.modules[".".join(parts[:at])]
            head, rest = parts[at], parts[at + 1 :]
            if mod.defines(head) or head not in mod.binds:
                return dotted
            module, attr = mod.binds[head]
            dotted = ".".join([py._dotted(module, attr), *rest])
        return dotted

    def qualify(self, mod: _Module, expr: ast.expr) -> str | None:
        """The full dotted name of a plain name or dotted name as `mod` sees it. A name that
        `mod` does not bind or define, such as a local variable, comes back as written."""
        parts = _dotted_parts(expr)
        if parts is None:
            return None
        first, rest = parts[0], parts[1:]
        if mod.defines(first):
            head = f"{mod.name}.{first}" if mod.name else first
        elif first in mod.binds:
            module, attr = mod.binds[first]
            head = py._dotted(module, attr)
        else:
            return ".".join(parts)
        return self.canonical(".".join([head, *rest]))

    def function(self, dotted: str | None) -> bool:
        return self.definition(dotted) is not None

    def definition(
        self, dotted: str | None
    ) -> tuple[_Module, ast.FunctionDef | ast.AsyncFunctionDef] | None:
        if not dotted or "." not in dotted:
            return None
        module, name = dotted.rsplit(".", 1)
        mod = self.modules.get(module)
        fn = mod.functions.get(name) if mod else None
        return (mod, fn) if mod and fn else None

    def klass(self, dotted: str | None) -> ast.ClassDef | None:
        if not dotted or "." not in dotted:
            return None
        module, name = dotted.rsplit(".", 1)
        mod = self.modules.get(module)
        return mod.classes.get(name) if mod else None


def _bound_names(fn: ast.AST, nodes: list[ast.AST]) -> set[str]:
    """The parameters of `fn` and each name that its own body stores."""
    found = {n.id for n in nodes if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
    args = getattr(fn, "args", None)
    if isinstance(args, ast.arguments):
        every = [*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg]
        found |= {arg.arg for arg in every if arg is not None}
    return found


def _bound_inside(nodes: list[ast.AST]) -> dict[int, set[str]]:
    """For each call inside a lambda or a comprehension, the names that they bind around it."""
    found: dict[int, set[str]] = {}
    for node in nodes:
        if isinstance(node, ast.Lambda):
            names = _bound_names(node, [])
        elif isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            targets = [part for gen in node.generators for part in ast.walk(gen.target)]
            names = {part.id for part in targets if isinstance(part, ast.Name)}
        else:
            continue
        for inner in ast.walk(node):
            if isinstance(inner, ast.Call):
                found.setdefault(id(inner), set()).update(names)
    return found


def _own_nodes(fn: ast.AST) -> Iterator[ast.AST]:
    """Each node in a function's body, but not in a function or class defined inside it."""
    stack = list(getattr(fn, "body", []))
    while stack:
        node = stack.pop()
        yield node
        for child in ast.iter_child_nodes(node):
            if not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                stack.append(child)


def _functions(mod: _Module) -> Iterator[tuple[str, ast.AST, str | None]]:
    """Each function and method with its full dotted name and the full name of the class that
    holds it, in source order."""
    stack: list[tuple[ast.stmt, str, str | None]] = [
        (node, mod.name, None) for node in reversed(mod.tree.body)
    ]
    while stack:
        node, prefix, cls = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            name = f"{prefix}.{node.name}"
            yield name, node, cls
            stack.extend((child, name, None) for child in reversed(node.body))
        elif isinstance(node, ast.ClassDef):
            name = f"{prefix}.{node.name}"
            stack.extend((child, name, name) for child in reversed(node.body))


def _members(expr: ast.expr | None) -> list[ast.expr]:
    """The members of a union annotation: `A | B | None`, `Union[A, B]`, `Optional[A]`."""
    found: list[ast.expr] = []
    stack = [expr] if expr is not None else []
    while stack:
        node = stack.pop()
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
            stack += [node.right, node.left]
        elif isinstance(node, ast.Subscript) and py._call_name(node.value) in {"Union", "Optional"}:
            inner = node.slice
            stack.extend(reversed(getattr(inner, "elts", [inner])))
        else:
            found.append(node)
    return found


def _calls(fn: ast.AST, mod: _Module, project: _Project, own: str) -> tuple[str, ...]:
    """The project functions that `fn` itself calls, by full name. A class that it makes, such
    as an exception that it raises, is not a call."""
    found: set[str] = set()
    for node in _own_nodes(fn):
        if isinstance(node, ast.Call):
            name = project.qualify(mod, node.func)
            if project.function(name):
                found.add(str(name))
    found.discard(own)
    return tuple(sorted(found))


def _keywords(call: ast.Call) -> dict[str, ast.expr]:
    return {k.arg: k.value for k in call.keywords if k.arg}


def _splat(call: ast.Call, kw: dict[str, ast.expr], name: str) -> bool:
    """True when `name` is not given by name but a `**mapping` may give it."""
    return name not in kw and any(k.arg is None for k in call.keywords)


def _root(expr: ast.expr) -> str | None:
    while isinstance(expr, ast.Attribute):
        expr = expr.value
    return expr.id if isinstance(expr, ast.Name) else None


def _arg(call: ast.Call, at: int, name: str) -> ast.expr | None:
    return call.args[at] if len(call.args) > at else _keywords(call).get(name)


def _text(expr: ast.expr | None) -> str | None:
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
        return expr.value
    return None


@dataclass(frozen=True)
class _Before:
    names: tuple[str, ...] = ()
    unknown: bool = False

    def then(self, other: _Before) -> _Before:
        names = tuple(dict.fromkeys(self.names + other.names))
        return _Before(names, self.unknown or other.unknown)


_NOTHING = _Before()
_UNKNOWN = _Before((), True)


class _Gates:
    """What a Django Ninja `auth=` or a FastAPI `dependencies=` names, as `mod` sees it."""

    def __init__(self, mod: _Module, project: _Project):
        self.mod = mod
        self.project = project

    def _constant(self, expr: ast.expr) -> ast.expr:
        for _ in range(_HOPS):
            if not (isinstance(expr, ast.Name) and expr.id in self.mod.constants):
                break
            expr = self.mod.constants[expr.id]
        return expr

    def name(self, expr: ast.expr | None) -> str | None:
        """A callable as a name: `the_host`, `security.django_auth`, or `ApiKey()`."""
        if isinstance(expr, ast.Call):
            made = self.project.qualify(self.mod, expr.func)
            return f"{made}()" if made else None
        if isinstance(expr, (ast.Name, ast.Attribute)):
            return self.project.qualify(self.mod, expr)
        return None

    def auth(self, expr: ast.expr | None) -> _Before | None:
        """None when `auth=` is not given, so the route or router takes it from its parent."""
        if expr is None:
            return None
        expr = self._constant(expr)
        if isinstance(expr, ast.Constant) and expr.value is None:
            return _NOTHING
        parts = expr.elts if isinstance(expr, (ast.List, ast.Tuple)) else [expr]
        found = _NOTHING
        for part in parts:
            name = self.name(part)
            found = found.then(_Before((name,)) if name else _UNKNOWN)
        return found

    def is_depends(self, expr: ast.expr) -> bool:
        if not isinstance(expr, ast.Call):
            return False
        name = self.project.qualify(self.mod, expr.func)
        return bool(name) and str(name).rsplit(".", 1)[-1] in _DEPENDS

    def depends(self, expr: ast.expr) -> _Before:
        """One `Depends(x)` or `Security(x)`."""
        name = self.name(_arg(expr, 0, "dependency")) if isinstance(expr, ast.Call) else None
        return _Before((name,)) if name else _UNKNOWN

    def dependencies(self, expr: ast.expr | None) -> _Before:
        if expr is None:
            return _NOTHING
        expr = self._constant(expr)
        if not isinstance(expr, (ast.List, ast.Tuple)):
            return _UNKNOWN
        found = _NOTHING
        for part in expr.elts:
            found = found.then(self.depends(part) if self.is_depends(part) else _UNKNOWN)
        return found

    def _annotated(self, expr: ast.expr | None) -> list[ast.expr]:
        """The metadata of `Annotated[T, Depends(x)]`, also through an alias such as
        `CurrentUser = Annotated[User, Depends(current_user)]`."""
        for _ in range(_HOPS):
            if isinstance(expr, ast.Subscript):
                name = self.project.qualify(self.mod, expr.value) or ""
                if name.rsplit(".", 1)[-1] != "Annotated":
                    return []
                return list(getattr(expr.slice, "elts", [])[1:])
            target = self.project.qualify(self.mod, expr) if expr is not None else None
            if not target or "." not in target:
                return []
            module, name = target.rsplit(".", 1)
            mod = self.project.modules.get(module)
            if mod is None or name not in mod.constants:
                return []
            if mod is not self.mod:
                return _Gates(mod, self.project)._annotated(mod.constants[name])
            expr = mod.constants[name]
        return []

    def parameters(self, fn: ast.AST) -> _Before:
        """FastAPI `Depends(...)` in the handler's parameter defaults and annotations."""
        args = getattr(fn, "args", None)
        if not isinstance(args, ast.arguments):
            return _NOTHING
        positional = [*args.posonlyargs, *args.args]
        pairs: list[tuple[ast.arg, ast.expr | None]] = [
            (arg, None) for arg in positional[: len(positional) - len(args.defaults)]
        ]
        pairs += zip(positional[len(positional) - len(args.defaults) :], args.defaults, strict=True)
        pairs += zip(args.kwonlyargs, args.kw_defaults, strict=True)
        found = _NOTHING
        for arg, default in pairs:
            for part in [default, *self._annotated(arg.annotation)]:
                if part is not None and self.is_depends(part):
                    found = found.then(self.depends(part))
        return found


@dataclass(frozen=True)
class _Owner:
    framework: str
    is_app: bool
    before: _Before | None  # for Django Ninja, None is "not set"
    prefix: str | None  # APIRouter(prefix=); None when it is not a literal


@dataclass(frozen=True)
class _Edge:
    """`parent.add_router(prefix, child, auth=...)` or `parent.include_router(child, ...)`."""

    parent: str
    prefix: str | None
    before: _Before | None


@dataclass(frozen=True)
class _Context:
    prefix: str | None  # None when the mount is not known
    before: _Before


def _owners(mod: _Module, project: _Project) -> dict[str, _Owner]:
    gates = _Gates(mod, project)
    found: dict[str, _Owner] = {}
    for node in mod.tree.body:
        targets = node.targets if isinstance(node, ast.Assign) else []
        if isinstance(node, ast.AnnAssign) and node.value is not None:
            targets = [node.target]
        value = getattr(node, "value", None)
        if not (targets and isinstance(value, ast.Call)):
            continue
        made = project.qualify(mod, value.func) or ""
        kind = made.rsplit(".", 1)[-1]
        framework = _OWNERS.get(kind)
        if framework is None or made.split(".")[0] != framework:
            continue
        kw = _keywords(value)
        if framework == "ninja":
            before = _UNKNOWN if _splat(value, kw, "auth") else gates.auth(kw.get("auth"))
            prefix: str | None = ""
        else:
            deps = kw.get("dependencies")
            before = _UNKNOWN if _splat(value, kw, "dependencies") else gates.dependencies(deps)
            prefix = _text(kw["prefix"]) if "prefix" in kw else ""
            if _splat(value, kw, "prefix"):
                prefix = None
        for target in targets:
            if isinstance(target, ast.Name):
                found[f"{mod.name}.{target.id}"] = _Owner(framework, kind in _APPS, before, prefix)
    return found


def _edges(mod: _Module, project: _Project, owners: dict[str, _Owner]) -> dict[str, list[_Edge]]:
    """Each router that `mod` mounts on an API or another router, by the router's name."""
    found: dict[str, list[_Edge]] = {}
    if "add_router" not in mod.text and "include_router" not in mod.text:
        return found
    gates = _Gates(mod, project)
    for node in ast.walk(mod.tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        verb = node.func.attr
        if verb not in {"add_router", "include_router"}:
            continue
        parent = project.qualify(mod, node.func.value)
        if parent not in owners:
            continue
        kw = _keywords(node)
        if verb == "add_router":
            child_expr = _arg(node, 1, "router")
            prefix = _text(_arg(node, 0, "prefix"))
            before = _UNKNOWN if _splat(node, kw, "auth") else gates.auth(kw.get("auth"))
        else:
            child_expr = _arg(node, 0, "router")
            prefix = _text(kw["prefix"]) if "prefix" in kw else ""
            if _splat(node, kw, "prefix"):
                prefix = None
            deps = kw.get("dependencies")
            before = _UNKNOWN if _splat(node, kw, "dependencies") else gates.dependencies(deps)
        named = _text(child_expr)
        child = project.canonical(named) if named else None
        if child is None and child_expr is not None:
            child = project.qualify(mod, child_expr)
        if child in owners:
            found.setdefault(str(child), []).append(_Edge(str(parent), prefix, before))
    return found


def _join(*parts: str | None) -> str | None:
    if any(part is None for part in parts):
        return None
    return "/" + re.sub(r"/{2,}", "/", "/".join(p for p in parts if p)).lstrip("/")


def _contexts(
    owners: dict[str, _Owner], edges: dict[str, list[_Edge]], mounts: dict[str, list[str]]
) -> dict[str, list[_Context]]:
    """Each place an API or router is served, with what runs before its routes there. A router
    that no code mounts is served at an unknown place, with an unknown gate."""
    memo: dict[str, list[_Context]] = {}

    def of(name: str, depth: int) -> list[_Context]:
        if name in memo:
            return memo[name]
        owner = owners[name]
        if owner.is_app:
            before = owner.before or _NOTHING
            prefixes = mounts.get(name, [None]) if owner.framework == "ninja" else [""]
            found = [_Context(prefix, before) for prefix in prefixes]
        elif depth > _HOPS or not edges.get(name):
            found = [_Context(None, _orphan(owner))]
        else:
            memo[name] = [_Context(None, _orphan(owner))]  # a cycle ends here
            found = []
            for edge in edges[name]:
                for up in of(edge.parent, depth + 1):
                    prefix = _join(up.prefix, edge.prefix, owner.prefix)
                    if owner.framework == "ninja":
                        # `add_router(..., auth=X)` sets the router's own auth to X.
                        before = edge.before or owner.before or up.before
                    else:
                        before = up.before.then(edge.before or _NOTHING).then(
                            owner.before or _NOTHING
                        )
                    found.append(_Context(prefix, before))
        memo[name] = list(dict.fromkeys(found))
        return memo[name]

    return {name: of(name, 0) for name in sorted(owners)}


def _orphan(owner: _Owner) -> _Before:
    if owner.framework == "ninja":
        return owner.before or _UNKNOWN
    return (owner.before or _NOTHING).then(_UNKNOWN)


def _status(expr: ast.expr) -> int | None:
    if isinstance(expr, ast.Constant) and type(expr.value) is int and 100 <= expr.value <= 599:
        return expr.value
    name = py._call_name(expr) if isinstance(expr, (ast.Name, ast.Attribute)) else None
    match = _STATUS_NAME.match(name or "")
    return int(match.group(1)) if match else None


def _codes(expr: ast.expr | None, mod: _Module) -> set[int] | None:
    """The status codes that a `{200: ..., 404: ...}` dict names, also through a module
    constant. None when it is not a dict."""
    for _ in range(_HOPS):
        if not (isinstance(expr, ast.Name) and expr.id in mod.constants):
            break
        expr = mod.constants[expr.id]
    if not isinstance(expr, ast.Dict):
        return None
    return {code for key in expr.keys if key and (code := _status(key))}


def _outcomes(framework: str, kw: dict[str, ast.expr], mod: _Module) -> tuple[int, ...]:
    codes: set[int] = set()
    if framework == "ninja":
        codes |= _codes(kw.get("response"), mod) or {200}
    else:
        declared = _status(kw["status_code"]) if "status_code" in kw else None
        codes.add(declared or 200)
        codes |= _codes(kw.get("responses"), mod) or set()
    return tuple(sorted(codes))


def _routes(
    mod: _Module,
    project: _Project,
    owners: dict[str, _Owner],
    contexts: dict[str, list[_Context]],
) -> list[Route]:
    gates = _Gates(mod, project)
    found: list[Route] = []
    for fn in mod.tree.body:
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        handler = f"{mod.name}.{fn.name}"
        for deco in fn.decorator_list:
            if not (isinstance(deco, ast.Call) and isinstance(deco.func, ast.Attribute)):
                continue
            path = _text(deco.args[0] if deco.args else None)
            if deco.func.attr not in _ROUTE_VERBS or path is None:
                continue
            owner_name = project.qualify(mod, deco.func.value)
            owner = owners.get(owner_name or "")
            if owner is None:
                continue
            kw = _keywords(deco)
            summary = first_sentence(_text(kw.get("summary"))) or first_sentence(
                ast.get_docstring(fn)
            )
            for context in contexts[str(owner_name)]:
                if owner.framework == "ninja":
                    before = gates.auth(kw["auth"]) if "auth" in kw else context.before
                    if _splat(deco, kw, "auth"):
                        before = _UNKNOWN
                else:
                    own = gates.dependencies(kw.get("dependencies"))
                    if _splat(deco, kw, "dependencies"):
                        own = _UNKNOWN
                    before = context.before.then(own)
                    before = before.then(gates.parameters(fn))
                full = _join(context.prefix, path)
                found.append(
                    Route(
                        method=deco.func.attr.upper(),
                        path=full or path,
                        mounted=full is not None,
                        handler=handler,
                        before=(before or _NOTHING).names,
                        before_unknown=(before or _NOTHING).unknown,
                        outcomes=_outcomes(owner.framework, kw, mod),
                        calls=_calls(fn, mod, project, handler),
                        summary=summary,
                        source=Source(mod.path, deco.lineno),
                    )
                )
    return found


def _command(mod: _Module, project: _Project) -> Command | None:
    match = _COMMAND.search(mod.path)
    if not match:
        return None
    cls = mod.classes.get("Command")
    if cls is None:
        return None
    help_text = _text(_constants(cls.body).get("help"))
    summary = first_sentence(help_text) or first_sentence(ast.get_docstring(mod.tree))
    handle = next(
        (n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "handle"), None
    )
    calls = _calls(handle, mod, project, "") if handle else ()
    return Command(match.group(1), summary, calls, Source(mod.path, cls.lineno))


@dataclass(frozen=True)
class _OwnField:
    name: str
    kind: FieldKind | None  # None: a field that holds no state
    values: tuple[str, ...]
    source: Source


@dataclass
class _Class:
    full: str
    mod: _Module
    node: ast.ClassDef
    bases: list[str]

    @property
    def abstract(self) -> bool:
        meta = next(
            (n for n in self.node.body if isinstance(n, ast.ClassDef) and n.name == "Meta"), None
        )
        flag = _constants(meta.body).get("abstract") if meta else None
        return isinstance(flag, ast.Constant) and flag.value is True


def _is_django(name: str, last: str | frozenset[str]) -> bool:
    tail = name.rsplit(".", 1)[-1]
    return name.startswith("django.db.models") and (
        tail == last if isinstance(last, str) else tail in last
    )


class _Models:
    """The project's Django models, also through abstract bases in other modules."""

    def __init__(self, project: _Project, classes: dict[str, _Class]):
        self.project = project
        self.classes = classes
        self.models: set[str] = {
            c.full for c in classes.values() if any(_is_django(b, "Model") for b in c.bases)
        }
        grew = True
        while grew:
            grew = False
            for c in classes.values():
                if c.full not in self.models and any(b in self.models for b in c.bases):
                    self.models.add(c.full)
                    grew = True
        self._fields: dict[str, list[_OwnField]] = {}

    def own_fields(self, c: _Class) -> list[_OwnField]:
        found: list[_OwnField] = []
        scope = _constants(c.node.body)
        for node in c.node.body:
            target = node.targets[0] if isinstance(node, ast.Assign) else None
            if isinstance(node, ast.AnnAssign):
                target = node.target
            value = getattr(node, "value", None)
            if not (isinstance(target, ast.Name) and isinstance(value, ast.Call)):
                continue
            made = self.project.qualify(c.mod, value.func) or ""
            kind = made.rsplit(".", 1)[-1]
            if not made.startswith("django.db") or not (
                kind.endswith("Field") or kind in _RELATIONS
            ):
                continue
            kw = _keywords(value)
            null = isinstance(kw.get("null"), ast.Constant) and kw["null"].value is True
            values: tuple[str, ...] = ()
            if "choices" in kw:
                values, field_kind = self._choices(kw["choices"], c, scope), FieldKind.CHOICES
            elif kind in {"BooleanField", "NullBooleanField"}:
                field_kind = FieldKind.BOOL
            elif null and kind in _NULLABLE:
                field_kind = FieldKind.NULLABLE
            else:
                field_kind = None
            found.append(_OwnField(target.id, field_kind, values, Source(c.mod.path, node.lineno)))
        return found

    def fields(self, full: str, depth: int = 0) -> list[_OwnField]:
        """A model's fields with those of its model bases; its own field wins on a name."""
        if full in self._fields:
            return self._fields[full]
        self._fields[full] = []  # a cycle of bases ends here
        c = self.classes[full]
        merged: dict[str, _OwnField] = {}
        if depth < _HOPS:
            for base in reversed(c.bases):
                if base in self.models:
                    merged.update({f.name: f for f in self.fields(base, depth + 1)})
        merged.update({f.name: f for f in self.own_fields(c)})
        self._fields[full] = list(merged.values())
        return self._fields[full]

    def _choices(self, expr: ast.expr, c: _Class, scope: dict[str, ast.expr]) -> tuple[str, ...]:
        scopes = [scope, c.mod.constants]

        def look(node: ast.expr | None) -> ast.expr | None:
            for _ in range(_HOPS):
                if not isinstance(node, ast.Name):
                    break
                hit = next((s[node.id] for s in scopes if node.id in s), None)
                if hit is None:
                    break
                node = hit
            return node

        expr = look(expr) or expr
        enum = self._choices_class(expr, c)
        if enum is not None:
            return _enum_values(enum)
        found = []
        for pair in getattr(expr, "elts", []):
            first = pair.elts[0] if isinstance(pair, (ast.Tuple, ast.List)) and pair.elts else None
            first = look(first)
            if isinstance(first, ast.Constant) and not isinstance(first.value, bool):
                found.append(str(first.value))
        return tuple(found)

    def _choices_class(self, expr: ast.expr, c: _Class) -> ast.ClassDef | None:
        """The class of `choices=Status.choices` or `choices=Status`, in the model's body, in its
        module, or imported from another module of the project."""
        if isinstance(expr, ast.Attribute) and expr.attr == "choices":
            expr = expr.value
        if not isinstance(expr, (ast.Name, ast.Attribute)):
            return None
        if isinstance(expr, ast.Name):
            inner = next(
                (n for n in c.node.body if isinstance(n, ast.ClassDef) and n.name == expr.id),
                None,
            )
            if inner is not None:
                return inner
        return self.project.klass(self.project.qualify(c.mod, expr))


def _enum_values(cls: ast.ClassDef) -> tuple[str, ...]:
    found = []
    for name, value in _constants(cls.body).items():
        if name.startswith("_") or name.isdigit():
            continue
        first = value.elts[0] if isinstance(value, ast.Tuple) and value.elts else value
        if isinstance(first, ast.Constant) and not isinstance(first.value, bool):
            found.append(str(first.value))
    return tuple(found)


def _value(expr: ast.expr | None) -> str:
    if isinstance(expr, ast.Constant):
        return "None" if expr.value is None else repr(expr.value)
    return "set"


def _assigned(
    targets: list[ast.expr], value: ast.expr | None
) -> Iterator[tuple[ast.expr, ast.expr | None]]:
    """Each target of an assignment with the value it gets, when the code shows it:
    `a.x, a.y = 1, b` gives (a.x, 1) and (a.y, b)."""
    for target in targets:
        if isinstance(target, (ast.Tuple, ast.List)):
            values = value.elts if isinstance(value, (ast.Tuple, ast.List)) else []
            paired = len(values) == len(target.elts)
            for at, part in enumerate(target.elts):
                yield part, values[at] if paired else None
        else:
            yield target, value


class _Writes:
    """Statements in one module that set a model's state fields. A write counts only when the
    code shows which model it sets: `self` in a model's method, a local or parameter bound to a
    model, or `Model.objects...`."""

    def __init__(self, mod: _Module, project: _Project, models: _Models, state: dict[str, set]):
        self.mod = mod
        self.project = project
        self.models = models
        self.state = state
        self.names: set[str] = set().union(*state.values())
        # The names the function being read binds; a call through one is not a project
        # function or a model class, whatever the module defines with that name.
        self.local: set[str] = set()
        self.inside: dict[int, set[str]] = {}  # a call -> the names bound around it

    def model(self, expr: ast.expr | None) -> str | None:
        """The model that a class name names, such as `Ticket` or `models.Ticket`."""
        if not isinstance(expr, (ast.Name, ast.Attribute)):
            return None
        name = self.project.qualify(self.mod, expr)
        return name if name in self.models.models else None

    def rows(self, expr: ast.expr | None, env: dict[str, str]) -> str | None:
        """The model of a query such as `Ticket.objects.filter(...)`, or of a bound local."""
        for _ in range(64):
            if isinstance(expr, ast.Await):
                expr = expr.value
            elif isinstance(expr, ast.Call):
                func = expr.func
                if not (isinstance(func, ast.Attribute) and func.attr in _QUERY_CALLS):
                    return None
                expr = func.value
            elif isinstance(expr, ast.Name):
                return env.get(expr.id) or self.model(expr)
            elif isinstance(expr, ast.Attribute):
                return self.model(expr) or self.model(expr.value)
            else:
                return None
        return None

    def made(
        self, expr: ast.expr | None, env: dict[str, str], depth: int = 0
    ) -> tuple[str | None, bool]:
        """The model of the row or rows that an expression gives, and whether it gives a
        (row, made) pair, as `get_or_create` does."""
        if isinstance(expr, ast.Await):
            expr = expr.value
        if isinstance(expr, ast.IfExp) and depth < _HOPS:
            body = self.made(expr.body, env, depth + 1)
            return body if body == self.made(expr.orelse, env, depth + 1) else (None, False)
        if not isinstance(expr, ast.Call):
            return self.rows(expr, env) if isinstance(expr, ast.Name) else None, False
        func = expr.func
        if _root(func) not in self.local:
            if self.model(func):
                return self.model(func), False
            name = self.project.qualify(self.mod, func) or ""
            if name.rsplit(".", 1)[-1] == "get_object_or_404" and expr.args:
                first = expr.args[0]
                return self.model(first) or self.rows(first, env), False
            callee = self.project.definition(name)
            if callee is not None:
                mod, fn = callee
                writes = _Writes(mod, self.project, self.models, self.state)
                return writes.annotation(fn.returns), False
        if isinstance(func, ast.Attribute):
            verb = func.attr.removeprefix("a")
            if verb in _ROW_CALLS or func.attr in _ROW_CALLS or func.attr in _QUERY_CALLS:
                return self.rows(func.value, env), False
            if verb in _PAIR_CALLS or func.attr in _PAIR_CALLS:
                return self.rows(func.value, env), True
        return None, False

    def annotation(self, expr: ast.expr | None) -> str | None:
        """The one model that a type names: `Ticket`, `Ticket | None`, `"Ticket"`, or a
        collection of it, such as `list[Ticket]`."""
        if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
            expr = ast.Name(expr.value) if expr.value.isidentifier() else None
        hits = set()
        for member in _members(expr):
            if isinstance(member, ast.Subscript):
                kind = self.project.qualify(self.mod, member.value) or ""
                if kind.rsplit(".", 1)[-1] in _COLLECTIONS:
                    member = getattr(member.slice, "elts", [member.slice])[0]
            hits.add(self.model(member))
        hits.discard(None)
        return hits.pop() if len(hits) == 1 else None

    def bindings(
        self, fn: ast.AST, nodes: list[ast.AST], cls: str | None, env: dict[str, str]
    ) -> dict[str, str]:
        """Each local name that is bound to one model at each place the function binds it.
        A name with any other binding, such as `ctx = {}`, is not a model. `env` is what an
        earlier round found, so `for row in rows` can use what `rows` is."""
        seen: dict[str, set[str | None]] = {}
        handled: set[int] = set()

        def bind(target: ast.expr, model: str | None) -> None:
            if isinstance(target, ast.Name):
                seen.setdefault(target.id, set()).add(model)
                handled.add(id(target))

        args = getattr(fn, "args", None)
        if isinstance(args, ast.arguments):
            every = [*args.posonlyargs, *args.args, *args.kwonlyargs]
            for at, arg in enumerate(every):
                is_self = at == 0 and arg.arg == "self" and cls in self.models.models
                model = cls if is_self else self.annotation(arg.annotation)
                seen.setdefault(arg.arg, set()).add(model)
            for extra in (args.vararg, args.kwarg):
                if extra is not None:
                    seen.setdefault(extra.arg, set()).add(None)
        for node in nodes:
            if isinstance(node, (ast.Assign, ast.NamedExpr)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                model, pair = self.made(node.value, env)
                for target in targets:
                    if isinstance(target, ast.Tuple) and pair and target.elts:
                        bind(target.elts[0], model)
                        for rest in target.elts[1:]:
                            bind(rest, None)
                    else:
                        bind(target, None if pair else model)
            elif isinstance(node, ast.AnnAssign):
                model = self.annotation(node.annotation) or self.made(node.value, env)[0]
                bind(node.target, model)
            elif isinstance(node, (ast.For, ast.AsyncFor)):
                bind(node.target, self.made(node.iter, env)[0])
            elif isinstance(node, ast.comprehension):
                # A comprehension's own names do not leave it.
                handled.update(id(name) for name in ast.walk(node.target))
        for node in nodes:
            is_store = isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)
            if is_store and id(node) not in handled:
                seen.setdefault(node.id, set()).add(None)
        return {
            name: model
            for name, models in seen.items()
            if len(models) == 1 and (model := next(iter(models))) is not None
        }

    def _may_write(self, node: ast.AST) -> bool:
        if isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            return any(
                isinstance(target, ast.Attribute) and target.attr in self.names
                for target, _ in _assigned(targets, None)
            )
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id == "setattr":
                return True
            return any(k.arg in self.names or k.arg in ("defaults", None) for k in node.keywords)
        return False

    def found(self) -> list[Write | VariableWrite]:
        found: list[Write | VariableWrite] = []
        for function, fn, cls in _functions(self.mod):
            nodes = list(_own_nodes(fn))
            if not any(self._may_write(node) for node in nodes):
                continue
            self.local = _bound_names(fn, nodes)
            self.inside = _bound_inside(nodes)
            env = self.bindings(fn, nodes, cls, {})
            if env:
                env = self.bindings(fn, nodes, cls, env)
            for node in nodes:
                if isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
                    found += self._sets(node, env, function)
                elif isinstance(node, ast.Call):
                    found += self._call(node, env, function)
        return found

    def _sets(
        self, node: ast.Assign | ast.AugAssign | ast.AnnAssign, env: dict[str, str], function: str
    ) -> list[Write]:
        if node.value is None:
            return []
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        else:
            targets, value = [node.target], None
        found = []
        for target, part in _assigned(targets, value):
            if not (isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name)):
                continue
            model = env.get(target.value.id)
            if model and target.attr in self.state.get(model, ()):
                written = ((target.attr, _value(part) if part is not None else "set"),)
                found.append(Write(model, written, function, Source(self.mod.path, node.lineno)))
        return found

    @cached_property
    def strings(self) -> frozenset[str]:
        """Each string literal of the module."""
        return frozenset(
            node.value
            for node in ast.walk(self.mod.tree)
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
        )

    @cached_property
    def bound(self) -> frozenset[str]:
        """Each name that the module binds anywhere: a stored name, a parameter, an import, a
        def or a class, and an `as` name."""
        found = set()
        for node in ast.walk(self.mod.tree):
            if isinstance(node, ast.alias):
                found.add((node.asname or node.name).split(".")[0])
            elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                found.add(node.id)
            elif isinstance(node, ast.arg):
                found.add(node.arg)
            elif isinstance(name := getattr(node, "name", None), str):
                found.add(name)
        return frozenset(found)

    def _variable(self, model: str, node: ast.Call) -> list[VariableWrite]:
        """A write of `model` through a variable field name: each of its state fields that the
        module names as a string may be the one it writes."""
        named = sorted(self.state.get(model, set()) & self.strings)
        return [VariableWrite(model, name, Source(self.mod.path, node.lineno)) for name in named]

    def _setattr(
        self, node: ast.Call, env: dict[str, str], function: str
    ) -> list[Write | VariableWrite]:
        """`setattr(row, "field", value)` on a row whose model the code shows."""
        if "setattr" in self.bound:
            return []  # the project's own `setattr`, which may not write
        row = node.args[0] if len(node.args) == 3 and not node.keywords else None
        free = isinstance(row, ast.Name) and row.id not in self.inside.get(id(node), ())
        model = env.get(row.id) if free else None
        if model is None:
            return []
        name = node.args[1]
        if not (isinstance(name, ast.Constant) and isinstance(name.value, str)):
            return self._variable(model, node)
        if name.value not in self.state.get(model, ()):
            return []
        written = ((name.value, _value(node.args[2])),)
        return [Write(model, written, function, Source(self.mod.path, node.lineno))]

    def _call(
        self, node: ast.Call, env: dict[str, str], function: str
    ) -> list[Write | VariableWrite]:
        func = node.func
        if isinstance(func, ast.Name) and func.id == "setattr":
            return self._setattr(node, env, function)
        if isinstance(func, ast.Attribute) and func.attr in _WRITE_CALLS:
            model = self.rows(func.value, env)
        else:
            model = self.model(func)
        if model is None:
            return []
        pairs = {k.arg: k.value for k in node.keywords if k.arg and k.arg != "defaults"}
        found: list[Write | VariableWrite] = []
        for splat in (k.value for k in node.keywords if k.arg is None):
            literal = isinstance(splat, ast.Dict) and all(
                isinstance(key, ast.Constant) and isinstance(key.value, str) for key in splat.keys
            )
            if literal:
                pairs.update(
                    (key.value, value) for key, value in zip(splat.keys, splat.values, strict=True)
                )
            else:
                found = [*self._variable(model, node)]
        defaults = _keywords(node).get("defaults")
        if isinstance(defaults, ast.Dict):
            for key, value in zip(defaults.keys, defaults.values, strict=True):
                if isinstance(key, ast.Constant) and isinstance(key.value, str):
                    pairs[key.value] = value
        written = sorted(
            (name, _value(value))
            for name, value in pairs.items()
            if name in self.state.get(model, ())
        )
        if written:
            found.append(Write(model, tuple(written), function, Source(self.mod.path, node.lineno)))
        return found


def _state_funcs(mod: _Module, project: _Project) -> list[StateFunc]:
    found = []
    for function, fn, _ in _functions(mod):
        returns = getattr(fn, "returns", None)
        if isinstance(returns, ast.Name) and returns.id in mod.constants:
            returns = mod.constants[returns.id]
        if isinstance(returns, ast.Subscript) and py._call_name(returns.value) == "Literal":
            parts = getattr(returns.slice, "elts", [returns.slice])
            values = [repr(p.value) for p in parts if isinstance(p, ast.Constant)]
            values = list(dict.fromkeys(values))
            if len(values) >= 2 and len(values) == len(parts):
                found.append(StateFunc(function, tuple(values), _at(mod, fn)))
            continue
        members = [
            m for m in _members(returns) if not (isinstance(m, ast.Constant) and m.value is None)
        ]
        names = [project.qualify(mod, m) for m in members]
        classes = list(dict.fromkeys(name for name in names if project.klass(name)))
        if len(classes) >= 2 and len(classes) == len(set(names)):
            found.append(StateFunc(function, tuple(str(c) for c in classes), _at(mod, fn)))
    return found


def _at(mod: _Module, node: ast.AST) -> Source:
    return Source(mod.path, getattr(node, "lineno", 1))


def _schedules(root: Path, listed: tuple[str, ...]) -> list[Schedule]:
    found = []
    for path in listed:
        if posixpath.basename(path) != "vercel.json":
            continue
        crons = read_json(root, path).get("crons")
        text = read_file(root, path) or ""
        start = 0
        for cron in crons if isinstance(crons, list) else []:
            if not isinstance(cron, dict):
                continue
            target, when = cron.get("path"), cron.get("schedule")
            if isinstance(target, str) and isinstance(when, str):
                at = _find_string(text, target, start)
                start = at + 1 if at >= 0 else start
                line = text.count("\n", 0, at) + 1 if at >= 0 else 1
                found.append(Schedule(when, target, Source(path, line)))
    return found


def _find_string(text: str, value: str, start: int) -> int:
    """Where a JSON file writes `value` as a string, as is or with escapes for non-ASCII."""
    hits = [text.find(json.dumps(value, ensure_ascii=flag), start) for flag in (False, True)]
    return min((hit for hit in hits if hit >= 0), default=-1)


_PATH_LITERAL = re.compile(r"""["'`](/[A-Za-z0-9_\-./{}:]*)(?=["'`?])""")


def _call_sites(inv: ProjectInventory, routes: list[Route]) -> list[CallSite]:
    """A path matches only when its route is mounted and has two or more segments, so `"/"`
    in `url.split("/")` or `navigate("/")` is not a call."""
    paths = {r.path for r in routes if r.mounted and len([s for s in r.path.split("/") if s]) >= 2}
    found = []
    for item in inv.files:
        if item.language is not Language.SCRIPT or not paths:
            continue
        text = inv.texts.get(item.path, "")
        for match in _PATH_LITERAL.finditer(text):
            if match.group(1) in paths:
                line = text.count("\n", 0, match.start()) + 1
                found.append(CallSite(match.group(1), Source(item.path, line)))
    return found


def _each[T](modules: list[_Module], work: Callable[[_Module], T]) -> Iterator[tuple[_Module, T]]:
    """`work` for each module. A module whose code is too deep to walk adds nothing, and the
    rest of the shape stays."""
    for mod in modules:
        try:
            result = work(mod)
        except PARSE_ERRORS:
            continue
        yield mod, result


def _modules(inv: ProjectInventory) -> list[_Module]:
    return [
        _module(item.path, py.qualname(item.path, item.root), inv.texts[item.path], tree)
        for item in inv.files
        if item.language is Language.PYTHON and (tree := inv.trees.get(item.path)) is not None
    ]


class Verb(StrEnum):
    CALLS = "calls"
    RAISES = "raises"
    WRITES = "writes"
    SAVES = "saves"
    SENDS = "sends"


@dataclass(frozen=True)
class Step:
    """One thing that a project function does: it calls another project function, raises, sets
    state fields (a Write), saves or deletes rows, or sends a message."""

    function: str
    verb: Verb
    target: str
    source: Source

    @property
    def text(self) -> str:
        """The canonical line, with no line number, so a move of the code keeps it."""
        return f"{self.function} {self.verb} {self.target}"


@dataclass(frozen=True)
class Reach:
    """What a function does, and each project function that it reaches, in one bounded walk."""

    functions: tuple[tuple[str, Source], ...]
    steps: tuple[Step, ...]
    cut: bool  # the walk stopped at REACH_LIMIT functions


REACH_LIMIT = 400
_SAVE_VERBS = frozenset(
    {"save", "delete", "create", "update", "bulk_create", "bulk_update", "get_or_create"}
    | {"update_or_create", "select_for_update"}
)
_ROWS_ONLY = frozenset({"save", "delete", "select_for_update"})
_SEND_NAMES = frozenset({"send", "send_mail", "send_mass_mail", "mail_admins", "mail_managers"})


def _status_arg(call: ast.Call) -> str:
    first = call.args[0] if call.args else None
    if isinstance(first, ast.Constant) and type(first.value) is int and 100 <= first.value <= 599:
        return f" {first.value}"
    return ""


class CodeIndex:
    """The project's functions, to walk what one of them reaches. Built from the inventory's
    parsed trees, so it reads no file again."""

    def __init__(self, inv: ProjectInventory, shape: Shape):
        self.modules = _modules(inv)
        self.project = _Project(self.modules, inv)
        # The Writes of each function and of the functions defined inside it, by each dotted
        # start of the writer's name.
        self.own_writes: dict[str, list[Write]] = {}
        for item in shape:
            if isinstance(item, Write):
                parts = item.function.split(".")
                for end in range(1, len(parts) + 1):
                    self.own_writes.setdefault(".".join(parts[:end]), []).append(item)
        self.names: set[str] = set()
        for mod in self.modules:
            self.names.update(name for name, _, _ in _functions(mod))
            self.names.update(f"{mod.name}.{name}" for name in mod.classes)
        # Many subjects reach the same functions; each one is read once.
        self._done: dict[str, tuple[list[Step], list[str]] | None] = {}

    def _raised(self, mod: _Module, exc: ast.expr, fn: ast.AST) -> str:
        """What a raise names, the same when a local that holds the exception gets a new name."""
        made_by = _made_by(fn) if isinstance(exc, ast.Name) else {}
        if isinstance(exc, ast.Name) and exc.id in made_by:
            local = made_by[exc.id]
            if local is None:
                return "a local exception"
            exc = local
        made = exc.func if isinstance(exc, ast.Call) else exc
        target = self.project.qualify(mod, made) or ast.unparse(made)
        return target + (_status_arg(exc) if isinstance(exc, ast.Call) else "")

    def _steps(self, name: str, mod: _Module, fn: ast.AST) -> tuple[list[Step], list[str]]:
        steps: list[Step] = []
        callees: set[str] = set()
        body = getattr(fn, "body", [])
        for node in (node for stmt in body for node in ast.walk(stmt)):
            at = Source(mod.path, getattr(node, "lineno", 1))
            if isinstance(node, ast.Raise) and node.exc is not None:
                steps.append(Step(name, Verb.RAISES, self._raised(mod, node.exc, fn), at))
            if not isinstance(node, ast.Call):
                continue
            called = self.project.qualify(mod, node.func)
            if self.project.function(called) and called != name:
                callees.add(str(called))
                steps.append(Step(name, Verb.CALLS, str(called), at))
                continue
            last = node.func.attr if isinstance(node.func, ast.Attribute) else None
            if last in _SAVE_VERBS and isinstance(node.func, ast.Attribute):
                rows = _query_root(node.func.value)
                if isinstance(rows, ast.Attribute) and rows.attr == "objects":
                    model = self.project.qualify(mod, rows.value) or ast.unparse(rows.value)
                    steps.append(Step(name, Verb.SAVES, f"{last} {model}", at))
                elif last in _ROWS_ONLY or _is_query(node.func.value):
                    steps.append(Step(name, Verb.SAVES, last, at))
            tail = (called or "").rsplit(".", 1)[-1]
            if tail in _SEND_NAMES or tail.startswith("send_"):
                # `message.send()` names a local; a rename of it must not move the shape.
                bound = _root(node.func)
                named = bound is not None and (mod.defines(bound) or bound in mod.binds)
                steps.append(Step(name, Verb.SENDS, str(called) if named else "." + tail, at))
        for write in self.own_writes.get(name, ()):
            fields_ = ", ".join(f"{field_}={value}" for field_, value in write.fields)
            steps.append(Step(name, Verb.WRITES, f"{write.model}({fields_})", write.source))
        return steps, sorted(callees)

    def _read(self, name: str) -> tuple[Source, list[Step], list[str]] | None:
        found = self.project.definition(name)
        if found is None:
            return None
        mod, fn = found
        if name not in self._done:
            try:
                self._done[name] = self._steps(name, mod, fn)
            except PARSE_ERRORS:
                self._done[name] = None
        done = self._done[name]
        return (Source(mod.path, fn.lineno), *(done or ([], [])))

    def reach(self, start: str) -> Reach:
        """Each project function that `start` reaches through plain calls, at most REACH_LIMIT,
        with what each one does. A call through a variable or a method is not followed."""
        seen: list[tuple[str, Source]] = []
        steps: list[Step] = []
        queue, queued = deque([start]), {start}
        while queue and len(seen) < REACH_LIMIT:
            name = queue.popleft()
            found = self._read(name)
            if found is None:
                continue
            at, more, callees = found
            seen.append((name, at))
            steps += more
            for callee in callees:
                if callee not in queued:
                    queued.add(callee)
                    queue.append(callee)
        return Reach(tuple(seen), tuple(dict.fromkeys(steps)), bool(queue))


def _made_by(fn: ast.AST) -> dict[str, ast.expr | None]:
    """Each name that the function binds, with what makes it when a raise can name it: the
    call in `err = Refused(...)`, or the class in `except Refused as err`. None for a parameter,
    another binding, or two bindings that differ."""
    bound: dict[str, list[ast.expr | None]] = {}
    targets: set[int] = set()
    for node in ast.walk(fn):  # breadth first: an Assign comes before its target
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and isinstance(node.value, ast.Call)
        ):
            targets.add(id(node.targets[0]))
            bound.setdefault(node.targets[0].id, []).append(node.value)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            bound.setdefault(node.name, []).append(node.type)
        elif isinstance(node, ast.arg):
            bound.setdefault(node.arg, []).append(None)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            if id(node) not in targets:
                bound.setdefault(node.id, []).append(None)
    return {
        name: made[0]
        if all(m is not None for m in made) and len({ast.dump(m) for m in made}) == 1  # type: ignore[arg-type]
        else None
        for name, made in bound.items()
    }


def _query_root(expr: ast.expr) -> ast.expr:
    """`Model.objects` in `Model.objects.filter(...).exclude(...)`."""
    for _ in range(64):
        if isinstance(expr, ast.Call) and isinstance(expr.func, ast.Attribute):
            expr = expr.func.value
        elif isinstance(expr, ast.Await):
            expr = expr.value
        else:
            break
    return expr


def _is_query(expr: ast.expr) -> bool:
    return (
        isinstance(expr, ast.Call)
        and isinstance(expr.func, ast.Attribute)
        and expr.func.attr in _QUERY_CALLS
    )


def extract(root: Path, inv: ProjectInventory) -> Shape:
    """The shape of the project, from the files the inventory read. A file that cannot be read
    or parsed adds nothing."""
    modules = _modules(inv)
    project = _Project(modules, inv)
    by_path = {mod.path: mod for mod in modules}
    items: list[Item] = []

    owners: dict[str, _Owner] = {}
    for _, found in _each(modules, lambda mod: _owners(mod, project)):
        owners.update(found)
    edges: dict[str, list[_Edge]] = {}
    for _, more in _each(modules, lambda mod: _edges(mod, project, owners)):
        for child, links in more.items():
            edges.setdefault(child, []).extend(links)
    mounts: dict[str, list[str]] = {}
    for mount in inv.mounts:
        mod = by_path.get(mount.source)
        name = project.qualify(mod, ast.Name(mount.owner)) if mod else None
        if name in owners:
            mounts.setdefault(str(name), []).append(mount.prefix)
    contexts = _contexts(owners, edges, mounts)

    classes: dict[str, _Class] = {}
    for _, found in _each(
        modules,
        lambda mod: {
            f"{mod.name}.{name}": _Class(
                f"{mod.name}.{name}",
                mod,
                node,
                [b for base in node.bases if (b := project.qualify(mod, base))],
            )
            for name, node in mod.classes.items()
        },
    ):
        classes.update(found)
    models = _Models(project, classes)
    state: dict[str, set[str]] = {}
    for full in sorted(models.models):
        c = classes[full]
        if c.abstract:
            continue
        try:
            own = [(f, f.kind) for f in models.fields(full) if f.kind is not None]
        except PARSE_ERRORS:
            continue
        items.append(Model(full, Source(c.mod.path, c.node.lineno)))
        for f, kind in own:
            items.append(StateField(full, f.name, kind, f.values, f.source))
            state.setdefault(full, set()).add(f.name)

    names = sorted({name for fields_ in state.values() for name in fields_})
    mentions = re.compile(r"\b(?:" + "|".join(map(re.escape, names)) + r")\b") if names else None

    def walk(mod: _Module) -> list[Item]:
        found: list[Item] = [*_routes(mod, project, owners, contexts), *_state_funcs(mod, project)]
        if mentions and mentions.search(mod.text):
            found += _Writes(mod, project, models, state).found()
        command = _command(mod, project)
        return [*found, command] if command else found

    for _, found in _each(modules, walk):
        items += found
    items += _schedules(root, inv.listed)
    items += _call_sites(inv, [item for item in items if isinstance(item, Route)])
    return tuple(dict.fromkeys(items))
