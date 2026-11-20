"""The behavior shape of a project for `memory docs`: what can happen and what can change a thing.

No model, no network. The shape is a list of items of a closed set of kinds. Each item is one
fact that the code states in a literal, with the file and line it comes from. The shape says
what can happen. It does not say in what order, or under which conditions.
"""

from __future__ import annotations

import ast
import json
import posixpath
import re
from collections.abc import Iterator
from dataclasses import dataclass, fields
from enum import StrEnum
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
    path: str
    line: int

    def __str__(self) -> str:
        return f"{self.path}:{self.line}"


class FieldKind(StrEnum):
    CHOICES = "choices"
    BOOL = "bool"
    NULLABLE = "nullable"


@dataclass(frozen=True)
class Route:
    """An API route from a Django Ninja or FastAPI decorator. An empty gate means that no
    gate runs before it (`auth=None`, or no `dependencies=`)."""

    method: str
    path: str
    handler: str
    gate: tuple[str, ...]
    outcomes: tuple[int, ...]
    calls: tuple[str, ...]  # the project functions that the handler itself calls
    summary: str | None
    source: Source


@dataclass(frozen=True)
class CallSite:
    """A literal path in TypeScript or JavaScript that names a Route."""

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
class StateFunc:
    """A function whose return annotation is a union of the project's classes, or a Literal."""

    function: str
    returns: tuple[str, ...]
    source: Source


Item = Route | CallSite | Schedule | Command | Model | StateField | Write | StateFunc
Shape = tuple[Item, ...]


def _plain(value: object) -> object:
    if isinstance(value, Source):
        return str(value)
    if isinstance(value, tuple):
        return [_plain(part) for part in value]
    return value


def item_json(item: Item) -> str:
    data = {"kind": type(item).__name__}
    data.update({spec.name: _plain(getattr(item, spec.name)) for spec in fields(item)})
    return json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def shape_json(items: Shape) -> str:
    """The one canonical text of a shape: each item once, in sorted order. The same items give
    the same bytes in any order, so a hash of it says whether the shape moved."""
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
        key=lambda w: (w.source, w.function),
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
_WRITE_CALLS = frozenset({"update", "create", "get_or_create", "update_or_create"})
_RELATIONS = frozenset({"ForeignKey", "OneToOneField", "ManyToManyField"})
_NULLABLE = frozenset({"CharField", "DateField", "DateTimeField"})
_STATUS_NAME = re.compile(r"HTTP_(\d{3})(?:_|$)")
_COMMAND = re.compile(r"(?:^|/)management/commands/([A-Za-z][A-Za-z0-9_]*)\.py$")


@dataclass(frozen=True)
class _Owner:
    framework: str
    gate: tuple[str, ...]


@dataclass
class _Module:
    path: str
    name: str
    tree: ast.Module
    binds: dict[str, tuple[str, str | None]]  # bound name -> (module, attribute or None)
    functions: set[str]  # top-level
    classes: set[str]  # top-level

    @property
    def stem(self) -> str:
        return self.name.rsplit(".", 1)[-1] or posixpath.basename(self.path)[:-3]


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


def _read_modules(root: Path, inv: ProjectInventory) -> list[_Module]:
    found = []
    for item in inv.files:
        if item.language is not Language.PYTHON:
            continue
        text = read_file(root, item.path)
        if text is None:
            continue
        name = py.qualname(item.path, item.root)
        try:
            tree = ast.parse(text, filename=item.path)
        except (SyntaxError, *PARSE_ERRORS):
            continue
        is_init = item.path.endswith("__init__.py")
        found.append(
            _Module(
                item.path,
                name,
                tree,
                _binds(tree, name, is_init),
                {
                    n.name
                    for n in tree.body
                    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                },
                {n.name for n in tree.body if isinstance(n, ast.ClassDef)},
            )
        )
    return found


class _Project:
    """The project's Python modules by import name, to name a call as `module.function`."""

    def __init__(self, inv: ProjectInventory):
        self.names = {
            py.qualname(item.path, item.root)
            for item in inv.files
            if item.language is Language.PYTHON
        }
        self.names |= {name.rsplit(".", 1)[0] for name in self.names if "." in name}

    def target(self, mod: _Module, name: str) -> tuple[str, str | None] | None:
        """The project module that `name` is, as (module, None), or the module that it comes
        from, as (module, attribute)."""
        bound = mod.binds.get(name)
        if bound is None:
            return None
        module, attr = bound
        if attr is None:
            return (module, None) if module in self.names else None
        if f"{module}.{attr}" in self.names:
            return (f"{module}.{attr}", None)
        return (module, attr) if module in self.names else None


def _stem(module: str) -> str:
    return module.rsplit(".", 1)[-1]


def _own_nodes(fn: ast.AST) -> Iterator[ast.AST]:
    """Each node in a function's body, but not in a function or class defined inside it."""
    stack = list(getattr(fn, "body", []))
    while stack:
        node = stack.pop()
        yield node
        for child in ast.iter_child_nodes(node):
            if not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                stack.append(child)


def _calls(fn: ast.AST, mod: _Module, project: _Project, own: str) -> tuple[str, ...]:
    """The project functions that `fn` itself calls, as `module.function`. A class that it
    makes, such as an exception that it raises, is not a call."""
    found: set[str] = set()
    for node in _own_nodes(fn):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Name):
            if func.id in mod.functions:
                found.add(f"{mod.stem}.{func.id}")
                continue
            hit = project.target(mod, func.id)
            if hit and hit[1]:
                found.add(f"{_stem(hit[0])}.{hit[1]}")
        elif isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
            hit = project.target(mod, func.value.id)
            if hit and hit[1] is None:
                found.add(f"{_stem(hit[0])}.{func.attr}")
    found.discard(own)
    return tuple(sorted(name for name in found if not name.rsplit(".", 1)[-1][:1].isupper()))


def _keywords(call: ast.Call) -> dict[str, ast.expr]:
    return {k.arg: k.value for k in call.keywords if k.arg}


def _owner_framework(call: ast.Call, mod: _Module) -> str | None:
    func = call.func
    if isinstance(func, ast.Name) and func.id in mod.binds:
        module, attr = mod.binds[func.id]
        name = attr
    elif isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
        module, _ = mod.binds.get(func.value.id, ("", None))
        name = func.attr
    else:
        return None
    framework = _OWNERS.get(name or "")
    return framework if framework and module.split(".")[0] == framework else None


def _gate(framework: str, value: ast.expr | None) -> tuple[str, ...]:
    if value is None or (isinstance(value, ast.Constant) and value.value is None):
        return ()
    parts = value.elts if isinstance(value, (ast.List, ast.Tuple)) else [value]
    found = []
    for part in parts:
        is_depends = (
            framework == "fastapi"
            and isinstance(part, ast.Call)
            and py._call_name(part.func) in {"Depends", "Security"}
            and part.args
        )
        found.append(ast.unparse(part.args[0] if is_depends else part))
    return tuple(found)


def _owners(mod: _Module) -> dict[str, _Owner]:
    found: dict[str, _Owner] = {}
    for node in mod.tree.body:
        if not (isinstance(node, ast.Assign) and isinstance(node.value, ast.Call)):
            continue
        framework = _owner_framework(node.value, mod)
        if framework is None:
            continue
        kw = _keywords(node.value)
        gate = _gate(framework, kw.get("auth" if framework == "ninja" else "dependencies"))
        for target in node.targets:
            if isinstance(target, ast.Name):
                found[target.id] = _Owner(framework, gate)
    return found


def _status(expr: ast.expr) -> int | None:
    if isinstance(expr, ast.Constant) and type(expr.value) is int and 100 <= expr.value <= 599:
        return expr.value
    name = py._call_name(expr) if isinstance(expr, (ast.Name, ast.Attribute)) else None
    match = _STATUS_NAME.match(name or "")
    return int(match.group(1)) if match else None


def _outcomes(framework: str, kw: dict[str, ast.expr]) -> tuple[int, ...]:
    codes: set[int] = set()
    if framework == "ninja":
        response = kw.get("response")
        if isinstance(response, ast.Dict):
            codes.update(c for key in response.keys if key and (c := _status(key)))
        else:
            codes.add(200)
    else:
        declared = _status(kw["status_code"]) if "status_code" in kw else None
        codes.add(declared or 200)
        responses = kw.get("responses")
        if isinstance(responses, ast.Dict):
            codes.update(c for key in responses.keys if key and (c := _status(key)))
    return tuple(sorted(codes))


def _full_paths(inv: ProjectInventory, path: str, handler: str, method: str, deco: str):
    found = sorted(
        r.path
        for r in inv.routes
        if r.source == path
        and r.handler == handler
        and r.method == method
        and r.path.endswith(deco)
    )
    return found or [deco]


def _routes(mod: _Module, project: _Project, owners, inv: ProjectInventory) -> list[Route]:
    found: list[Route] = []
    for fn in mod.tree.body:
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for deco in fn.decorator_list:
            if not (isinstance(deco, ast.Call) and isinstance(deco.func, ast.Attribute)):
                continue
            first = deco.args[0] if deco.args else None
            if deco.func.attr not in _ROUTE_VERBS or not isinstance(first, ast.Constant):
                continue
            if not isinstance(first.value, str) or not isinstance(deco.func.value, ast.Name):
                continue
            owner = _owner_of(mod, deco.func.value.id, project, owners)
            if owner is None:
                continue
            kw = _keywords(deco)
            gate_key = "auth" if owner.framework == "ninja" else "dependencies"
            if owner.framework == "ninja":
                gate = _gate("ninja", kw[gate_key]) if gate_key in kw else owner.gate
            else:
                gate = owner.gate + _gate("fastapi", kw.get(gate_key))
            summary = kw.get("summary")
            text = summary.value if isinstance(summary, ast.Constant) else None
            handler = f"{mod.stem}.{fn.name}"
            method = deco.func.attr.upper()
            for full in _full_paths(inv, mod.path, fn.name, method, first.value):
                found.append(
                    Route(
                        method=method,
                        path=full,
                        handler=handler,
                        gate=gate,
                        outcomes=_outcomes(owner.framework, kw),
                        calls=_calls(fn, mod, project, handler),
                        summary=(str(text) if text else None)
                        or first_sentence(ast.get_docstring(fn)),
                        source=Source(mod.path, deco.lineno),
                    )
                )
    return found


def _owner_of(mod: _Module, name: str, project: _Project, owners) -> _Owner | None:
    if name in owners.get(mod.name, {}):
        return owners[mod.name][name]
    hit = project.target(mod, name)
    if hit and hit[1]:
        return owners.get(hit[0], {}).get(hit[1])
    return None


def _command(mod: _Module, project: _Project) -> Command | None:
    match = _COMMAND.search(mod.path)
    if not match:
        return None
    cls = next(
        (n for n in mod.tree.body if isinstance(n, ast.ClassDef) and n.name == "Command"), None
    )
    if cls is None:
        return None
    help_text = _constants(cls.body).get("help")
    if isinstance(help_text, ast.Constant) and isinstance(help_text.value, str):
        summary = first_sentence(help_text.value)
    else:
        summary = first_sentence(ast.get_docstring(mod.tree))
    handle = next(
        (n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "handle"), None
    )
    calls = _calls(handle, mod, project, "") if handle else ()
    return Command(match.group(1), summary, calls, Source(mod.path, cls.lineno))


def _is_django(func: ast.expr, mod: _Module) -> str | None:
    """The field class name of `models.CharField(...)`, when it comes from django."""
    if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
        module, attr = mod.binds.get(func.value.id, ("", None))
        if py._dotted(module, attr).startswith("django.db"):
            return func.attr
    if isinstance(func, ast.Name) and mod.binds.get(func.id, ("",))[0].startswith("django.db"):
        return func.id
    return None


def _constants(body: list[ast.stmt]) -> dict[str, ast.expr]:
    found: dict[str, ast.expr] = {}
    for node in body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    found[target.id] = node.value
    return found


def _choice_values(expr: ast.expr, scopes: list[dict[str, ast.expr]]) -> tuple[str, ...]:
    def look(node: ast.expr, depth: int = 0) -> ast.expr:
        while isinstance(node, ast.Name) and depth < 4:
            hit = next((s[node.id] for s in scopes if node.id in s), None)
            if hit is None:
                break
            node, depth = hit, depth + 1
        return node

    found = []
    for pair in getattr(look(expr), "elts", []):
        first = pair.elts[0] if isinstance(pair, (ast.Tuple, ast.List)) and pair.elts else None
        value = look(first) if first is not None else None
        if isinstance(value, ast.Constant) and not isinstance(value.value, bool):
            found.append(str(value.value))
    return tuple(found)


def _models(mod: _Module) -> tuple[list[Model], list[StateField], dict[str, set[str]]]:
    models: list[Model] = []
    state: list[StateField] = []
    all_fields: dict[str, set[str]] = {}
    module_scope = _constants(mod.tree.body)
    known: set[str] = set()
    for cls in mod.tree.body:
        if not isinstance(cls, ast.ClassDef):
            continue
        bases = {ast.unparse(base).rsplit(".", 1)[-1] for base in cls.bases}
        if not any(b == "Model" or b in known for b in bases):
            continue
        scope = _constants(cls.body)
        names: set[str] = set()
        for node in cls.body:
            if not (isinstance(node, ast.Assign) and isinstance(node.value, ast.Call)):
                continue
            kind = _is_django(node.value.func, mod)
            target = node.targets[0]
            if not kind or not isinstance(target, ast.Name):
                continue
            if not kind.endswith("Field") and kind not in _RELATIONS:
                continue
            names.add(target.id)
            kw = _keywords(node.value)
            null = isinstance(kw.get("null"), ast.Constant) and kw["null"].value is True
            if "choices" in kw:
                values = _choice_values(kw["choices"], [scope, module_scope])
                field_kind = FieldKind.CHOICES
            elif kind in {"BooleanField", "NullBooleanField"}:
                values, field_kind = (), FieldKind.BOOL
            elif null and kind in _NULLABLE:
                values, field_kind = (), FieldKind.NULLABLE
            else:
                continue
            source = Source(mod.path, node.lineno)
            state.append(StateField(cls.name, target.id, field_kind, values, source))
        if names:
            known.add(cls.name)
            models.append(Model(cls.name, Source(mod.path, cls.lineno)))
            all_fields[cls.name] = names
    return models, state, all_fields


def _functions(
    body: list[ast.stmt], prefix: str = "", cls: str | None = None
) -> Iterator[tuple[str, ast.AST, str | None]]:
    """Each function and method with its dotted name and the class that holds it."""
    for node in body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield prefix + node.name, node, cls
            yield from _functions(node.body, f"{prefix}{node.name}.")
        elif isinstance(node, ast.ClassDef):
            yield from _functions(node.body, f"{prefix}{node.name}.", node.name)


def _value(expr: ast.expr) -> str:
    if isinstance(expr, ast.Constant):
        return "None" if expr.value is None else repr(expr.value)
    return "set"


def _root_name(expr: ast.expr) -> str | None:
    while isinstance(expr, (ast.Attribute, ast.Call)):
        expr = expr.func if isinstance(expr, ast.Call) else expr.value
    return expr.id if isinstance(expr, ast.Name) else None


class _Fields:
    """Each model's state fields and all of its fields, to say which model a write sets."""

    def __init__(self, state: list[StateField], all_fields: dict[str, set[str]]):
        self.state: dict[str, set[str]] = {}
        for item in state:
            self.state.setdefault(item.model, set()).add(item.field)
        self.all = all_fields
        self.owners: dict[str, list[str]] = {}
        for model, names in sorted(self.state.items()):
            for name in names:
                self.owners.setdefault(name, []).append(model)

    def model_of(self, root: str | None, names: set[str]) -> str | None:
        if root in self.all:
            return root
        hits = [model for model, every in sorted(self.all.items()) if names <= every]
        return hits[0] if len(hits) == 1 else None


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


def _writes(mod: _Module, known: _Fields) -> list[Write]:
    found: list[Write] = []
    for qual, fn, cls in _functions(mod.tree.body):
        function = f"{mod.stem}.{qual}"
        for node in _own_nodes(fn):
            if isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
                if node.value is None:
                    continue
                plain = isinstance(node, ast.Assign)
                targets = node.targets if plain else [node.target]
                for target, value in _assigned(targets, node.value if plain else None):
                    if not isinstance(target, ast.Attribute):
                        continue
                    # `self.kind = ...` in an exception or a dataclass is not a model's field.
                    on_self = isinstance(target.value, ast.Name) and target.value.id == "self"
                    if on_self and cls not in known.all:
                        continue
                    owners = known.owners.get(target.attr, [])
                    if len(owners) == 1:
                        value = _value(value) if value is not None else "set"
                        found.append(
                            Write(
                                owners[0],
                                ((target.attr, value),),
                                function,
                                Source(mod.path, node.lineno),
                            )
                        )
            elif isinstance(node, ast.Call) and (
                (isinstance(node.func, ast.Attribute) and node.func.attr in _WRITE_CALLS)
                or (isinstance(node.func, ast.Name) and node.func.id in known.all)
            ):
                pairs = {k.arg: k.value for k in node.keywords if k.arg and k.arg != "defaults"}
                defaults = _keywords(node).get("defaults")
                if isinstance(defaults, ast.Dict):
                    for key, value in zip(defaults.keys, defaults.values, strict=True):
                        if isinstance(key, ast.Constant) and isinstance(key.value, str):
                            pairs[key.value] = value
                made = node.func if isinstance(node.func, ast.Name) else node.func.value
                model = known.model_of(_root_name(made), set(pairs))
                written = sorted(
                    (name, _value(value))
                    for name, value in pairs.items()
                    if name in known.state.get(model or "", set())
                )
                if model and written:
                    found.append(
                        Write(model, tuple(written), function, Source(mod.path, node.lineno))
                    )
    return found


def _members(expr: ast.expr | None) -> list[ast.expr]:
    if isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.BitOr):
        return _members(expr.left) + _members(expr.right)
    if isinstance(expr, ast.Subscript) and py._call_name(expr.value) in {"Union", "Optional"}:
        inner = expr.slice
        return [m for part in getattr(inner, "elts", [inner]) for m in _members(part)]
    return [expr] if expr is not None else []


def _state_funcs(mod: _Module, project: _Project) -> list[StateFunc]:
    aliases: dict[str, ast.expr] = {}
    for node in mod.tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if isinstance(target, ast.Name):
                aliases[target.id] = node.value
        elif isinstance(node, ast.TypeAlias):
            aliases[node.name.id] = node.value

    def project_class(member: ast.expr) -> bool:
        if isinstance(member, ast.Name):
            if member.id in mod.classes:
                return True
            hit = project.target(mod, member.id)
            return bool(hit and hit[1] and hit[1][:1].isupper())
        if isinstance(member, ast.Attribute) and isinstance(member.value, ast.Name):
            hit = project.target(mod, member.value.id)
            return bool(hit and hit[1] is None)
        return False

    found = []
    for qual, fn, _ in _functions(mod.tree.body):
        returns = getattr(fn, "returns", None)
        if isinstance(returns, ast.Name) and returns.id in aliases:
            returns = aliases[returns.id]
        if isinstance(returns, ast.Subscript) and py._call_name(returns.value) == "Literal":
            parts = getattr(returns.slice, "elts", [returns.slice])
            values = [ast.unparse(p) for p in parts if isinstance(p, ast.Constant)]
            if len(values) >= 2 and len(values) == len(parts):
                found.append(StateFunc(f"{mod.stem}.{qual}", tuple(values), _at(mod, fn)))
            continue
        members = [
            m for m in _members(returns) if not (isinstance(m, ast.Constant) and m.value is None)
        ]
        if len(members) >= 2 and all(project_class(m) for m in members):
            names = tuple(ast.unparse(m) for m in members)
            found.append(StateFunc(f"{mod.stem}.{qual}", names, _at(mod, fn)))
    return found


def _at(mod: _Module, node: ast.AST) -> Source:
    return Source(mod.path, getattr(node, "lineno", 1))


def _line_of(text: str, needle: str) -> int:
    at = text.find(needle)
    return text.count("\n", 0, at) + 1 if at >= 0 else 1


def _schedules(root: Path, listed: tuple[str, ...]) -> list[Schedule]:
    found = []
    for path in listed:
        if posixpath.basename(path) != "vercel.json":
            continue
        crons = read_json(root, path).get("crons")
        text = read_file(root, path) or ""
        for cron in crons if isinstance(crons, list) else []:
            if not isinstance(cron, dict):
                continue
            target, when = cron.get("path"), cron.get("schedule")
            if isinstance(target, str) and isinstance(when, str):
                line = _line_of(text, json.dumps(target))
                found.append(Schedule(when, target, Source(path, line)))
    return found


_PATH_LITERAL = re.compile(r"""["'`](/[A-Za-z0-9_\-./{}:]*)(?=["'`?])""")


def _call_sites(root: Path, inv: ProjectInventory, paths: set[str]) -> list[CallSite]:
    found = []
    for item in inv.files:
        if item.language is not Language.SCRIPT or not paths:
            continue
        text = read_file(root, item.path) or ""
        for match in _PATH_LITERAL.finditer(text):
            if match.group(1) in paths:
                line = text.count("\n", 0, match.start()) + 1
                found.append(CallSite(match.group(1), Source(item.path, line)))
    return found


def extract(root: Path, inv: ProjectInventory) -> Shape:
    """The shape of the project, from the files the inventory listed. A file that cannot be
    read or parsed adds nothing."""
    modules = _read_modules(root, inv)
    project = _Project(inv)
    owners = {mod.name: found for mod in modules if (found := _owners(mod))}
    items: list[Item] = []
    state: list[StateField] = []
    all_fields: dict[str, set[str]] = {}
    for mod in modules:
        models, fields_, names = _models(mod)
        items += models
        state += fields_
        all_fields.update(names)
    items += state
    known = _Fields(state, all_fields)
    for mod in modules:
        items += _routes(mod, project, owners, inv)
        items += _state_funcs(mod, project)
        if known.state:
            items += _writes(mod, known)
        command = _command(mod, project)
        if command:
            items.append(command)
    items += _schedules(root, inv.listed)
    route_paths = {item.path for item in items if isinstance(item, Route)}
    items += _call_sites(root, inv, route_paths)
    return tuple(dict.fromkeys(items))
