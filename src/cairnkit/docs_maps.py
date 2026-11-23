"""Maps of cairnkit built from its code: the lifecycles, the hook flow, the commands, the areas.

The code gives each skeleton: the states, the events, the commands, the imports. A small table
in `docs_pages_cairnkit` gives what the code cannot say, such as where a move starts, and a repo
test fails when the table and the code disagree. Everything here reads the inventory only.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass

from cairnkit.docs_cmd import Page
from cairnkit.docs_inventory import SKIP_MODULES, ProjectInventory, node_id

PACKAGE = "src/cairnkit"
CREATED = "[*]"
ANY = "*"
TABLES = "src/cairnkit/docs_pages_cairnkit.py"
_FUNCS = (ast.FunctionDef, ast.AsyncFunctionDef)


@dataclass(frozen=True)
class Group:
    """The states a move can start from, held in the code as a literal tuple of str."""

    label: str  # "Any open state"
    module: str  # "cards"
    name: str  # "OPEN"


@dataclass(frozen=True)
class Transition:
    source: str | Group  # a state, CREATED, ANY, or a group of states
    target: str  # a state of the set, or a value in Lifecycle.extra
    label: str  # owner words: "memory add", "tidy: duplicate"
    writer: str  # dotted top-level function or method: "writing.add_fact"
    read_time: bool = False  # computed when read, never stored


@dataclass(frozen=True)
class Lifecycle:
    page: str
    title: str
    module: str  # the module that holds the set: "schema"
    name: str  # the set, a literal tuple of str: "STATUSES"
    field: str  # the record field that holds a value of the set: "status"
    extra: tuple[str, ...]  # written values outside the set: ("purged",) for facts
    transitions: tuple[Transition, ...]


@dataclass(frozen=True)
class Write:
    writer: str
    value: str


def package_trees(inv: ProjectInventory) -> dict[str, ast.Module]:
    """Each parsed module of the package, by its dotted name under the package."""
    return {
        f.path.removeprefix(f"{PACKAGE}/").removesuffix(".py").replace("/", "."): inv.trees[f.path]
        for f in inv.files
        if f.path.startswith(f"{PACKAGE}/") and f.path.endswith(".py") and f.path in inv.trees
    }


def _assigned(tree: ast.Module, name: str) -> ast.expr | None:
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == name for t in node.targets
        ):
            return node.value
    return None


def _strings(node: ast.expr | None) -> tuple[str, ...] | None:
    if not isinstance(node, ast.Tuple) or not node.elts:
        return None
    if not all(isinstance(e, ast.Constant) and isinstance(e.value, str) for e in node.elts):
        return None
    return tuple(e.value for e in node.elts)


def set_values(inv: ProjectInventory, module: str, name: str) -> tuple[str, ...] | None:
    """A set as the code writes it, or None when it is gone or is not a literal tuple of str."""
    tree = package_trees(inv).get(module)
    return _strings(_assigned(tree, name)) if tree else None


def state_values(inv: ProjectInventory, lifecycle: Lifecycle) -> tuple[str, ...] | None:
    return set_values(inv, lifecycle.module, lifecycle.name)


def _functions(tree: ast.Module):
    """Each top-level function, and each method of a top-level class as `Class.method`. A nested
    function is part of the function that holds it."""
    for node in tree.body:
        if isinstance(node, _FUNCS):
            yield node.name, node
        elif isinstance(node, ast.ClassDef):
            for item in node.body:
                if isinstance(item, _FUNCS):
                    yield f"{node.name}.{item.name}", item


def _sets_field(target: ast.expr, field: str) -> bool:
    if isinstance(target, ast.Subscript):
        return isinstance(target.slice, ast.Constant) and target.slice.value == field
    return isinstance(target, ast.Attribute) and target.attr == field


def _is_dataclass(node: ast.ClassDef) -> bool:
    for decorator in node.decorator_list:
        func = decorator.func if isinstance(decorator, ast.Call) else decorator
        if getattr(func, "id", None) == "dataclass" or getattr(func, "attr", None) == "dataclass":
            return True
    return False


def _written(node: ast.AST, field: str) -> list[ast.expr]:
    """What this node writes to the field: `x["field"] = v`, `x.field = v`, `{"field": v}` or
    `f(field=v)`."""
    if isinstance(node, ast.Assign):
        return [node.value] if any(_sets_field(t, field) for t in node.targets) else []
    if isinstance(node, ast.Dict):
        return [
            v
            for k, v in zip(node.keys, node.values, strict=True)
            if isinstance(k, ast.Constant) and k.value == field
        ]
    if isinstance(node, ast.Call):
        return [k.value for k in node.keywords if k.arg == field]
    return []


def _write_params(trees: dict[str, ast.Module], field: str) -> dict[str, tuple[int | None, str]]:
    """Each module-level function that writes the field from one of its own parameters, and each
    dataclass with the field, as name -> (position of that parameter or None, its name)."""
    found: dict[str, tuple[int | None, str]] = {}
    for tree in trees.values():
        for fn in tree.body:
            if isinstance(fn, ast.ClassDef) and _is_dataclass(fn):
                fields = [
                    s.target.id
                    for s in fn.body
                    if isinstance(s, ast.AnnAssign) and isinstance(s.target, ast.Name)
                ]
                if field in fields:
                    found[fn.name] = (fields.index(field), field)
            if not isinstance(fn, _FUNCS):
                continue
            positional = [a.arg for a in (*fn.args.posonlyargs, *fn.args.args)]
            names = {*positional, *(a.arg for a in fn.args.kwonlyargs)}
            for node in ast.walk(fn):
                for value in _written(node, field):
                    if isinstance(value, ast.Name) and value.id in names:
                        param = value.id
                        found[fn.name] = (
                            positional.index(param) if param in positional else None,
                            param,
                        )
    return found


def _constants(trees: dict[str, ast.Module]) -> dict[str, dict[str, str]]:
    """Each module-level `NAME = "text"` of each module."""
    return {
        module: {
            t.id: node.value.value
            for node in tree.body
            if isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
            for t in node.targets
            if isinstance(t, ast.Name)
        }
        for module, tree in trees.items()
    }


def _literal(
    node: ast.expr | None, values: set[str], module: str, consts: dict[str, dict[str, str]]
) -> str | None:
    """A str literal of the set, or a module constant that holds one: `NAME` of this module, or
    `module.NAME` of another module of the package."""
    if isinstance(node, ast.Constant):
        found = node.value
    elif isinstance(node, ast.Name):
        found = consts[module].get(node.id)
    elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        found = consts.get(node.value.id, {}).get(node.attr)
    else:
        return None
    return found if isinstance(found, str) and found in values else None


def _call_argument(call: ast.Call, where: tuple[int | None, str]) -> ast.expr | None:
    index, name = where
    if index is not None and index < len(call.args):
        return call.args[index]
    return next((k.value for k in call.keywords if k.arg == name), None)


def literal_writes(inv: ProjectInventory, lifecycle: Lifecycle) -> frozenset[Write]:
    """Each place in the package that writes a value of the set as a literal, by its writer."""
    values = set(state_values(inv, lifecycle) or ())
    trees = package_trees(inv)
    field = lifecycle.field
    params = _write_params(trees, field)
    consts = _constants(trees)
    found: set[Write] = set()
    for module, tree in trees.items():
        for name, fn in _functions(tree):
            writer = f"{module}.{name}"
            for node in ast.walk(fn):
                given: list[ast.expr | None] = [*_written(node, field)]
                if isinstance(node, ast.Call):
                    func = node.func
                    called = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
                    if called in params:
                        given.append(_call_argument(node, params[called]))
                hits = (_literal(value, values, module, consts) for value in given)
                found.update(Write(writer, value) for value in hits if value)
    return frozenset(found)


def _state_node(value: str) -> str:
    return f"s_{node_id(value)}"


def _how(move: Transition) -> str:
    return f"read time: {move.label}" if move.read_time else move.label


def _from(source: str | Group) -> str:
    if isinstance(source, Group):
        return source.label
    return {CREATED: "(new)", ANY: "Any state"}.get(source, f"`{source}`")


def _start(source: str | Group) -> str:
    if isinstance(source, Group):
        return f"g_{node_id(f'{source.module}.{source.name}')}"
    return {CREATED: "[*]", ANY: "Any"}.get(source) or _state_node(source)


def _cell(text: str) -> str:
    return text.replace("|", "\\|")


def _sources(inv: ProjectInventory, modules: list[str]) -> tuple[str, ...]:
    listed = {f.path for f in inv.files}
    paths = [f"{PACKAGE}/{m}.py" for m in modules]
    return tuple(dict.fromkeys(p for p in [*paths, TABLES] if p in listed))


def lifecycle_page(inv: ProjectInventory, lifecycle: Lifecycle, parent: str) -> Page | None:
    """The statechart of one lifecycle, or None when its set is not in the code as a literal."""
    values = state_values(inv, lifecycle)
    if values is None:
        return None
    moves = lifecycle.transitions
    groups = list(dict.fromkeys(m.source for m in moves if isinstance(m.source, Group)))
    lines = ["stateDiagram-v2"]
    lines += [f'    state "{v}" as {_state_node(v)}' for v in (*values, *lifecycle.extra)]
    if any(move.source == ANY for move in moves):
        lines.append('    state "Any state" as Any')
    lines += [f'    state "{g.label}" as {_start(g)}' for g in groups]
    for source, target, how in dict.fromkeys((m.source, m.target, _how(m)) for m in moves):
        lines.append(f"    {_start(source)} --> {_state_node(target)}: {how}")
    table = ["| From | To | How | Writer |", "|---|---|---|---|"]
    table += [
        f"| {_from(m.source)} | `{m.target}` | {_cell(_how(m))} | `{m.writer}` |" for m in moves
    ]
    where = f"`{lifecycle.module}.{lifecycle.name}`"
    extra = ", ".join(f"`{value}`" for value in lifecycle.extra)
    notes = [
        f"The states are the values of {where}" + (f", and {extra}" if extra else "") + ".",
        f"Each arrow is a row of a table in `{TABLES}`, and a repo test fails when a row and the "
        "code disagree.",
    ]
    for group in groups:
        members = ", ".join(f"`{v}`" for v in set_values(inv, group.module, group.name) or ())
        held = f"`{group.module}.{group.name}`"
        notes.append(
            f"{group.label} is each value of {held}" + (f": {members}." if members else ".")
        )
    if any(move.read_time for move in moves):
        notes.append("A read time arrow is worked out each time a record is read, and not stored.")
    body = (
        f"# {lifecycle.title}\n\n"
        + " ".join(notes)
        + "\n\n```mermaid\n"
        + "\n".join(lines)
        + "\n```\n\n"
        + "\n".join(table)
        + "\n"
    )
    writers = {m.writer.split(".")[0] for m in moves} | {g.module for g in groups}
    modules = [lifecycle.module, *sorted(writers)]
    return Page(
        state_path=f"{lifecycle.page}.md",
        id=lifecycle.page,
        title=lifecycle.title,
        kind="statechart",
        status="implemented",
        summary=f"Each value of {where} and the code that moves a record between them.",
        parent=parent,
        sources=_sources(inv, modules),
        diagram_links={},
        body=body,
    )


@dataclass(frozen=True)
class Command:
    path: tuple[str, ...]  # ("card", "start") is `memory card start`
    help: str


@dataclass(frozen=True)
class Parser:
    """What `cli.build_parser` declares: each command that argparse shows in its help, in source
    order, and the `choices=` of each positional argument, by command path and argument name."""

    commands: tuple[Command, ...]
    choices: dict[tuple[tuple[str, ...], str], tuple[str, ...]]


@dataclass(frozen=True)
class HookRoute:
    events: tuple[str, ...]
    handler: str  # "hookrun.stop", or "inline" for a branch on `event` that this page cannot read
    payload: bool  # False for a branch before `read_payload()`


def _function(inv: ProjectInventory, module: str, name: str) -> ast.FunctionDef | None:
    tree = package_trees(inv).get(module)
    if tree is None:
        return None
    found = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name]
    return found[-1] if found else None


def _value(node: ast.expr, names: dict[str, object]) -> object:
    """A literal, or a name that an unrolled loop binds. Anything else is unknown (None)."""
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        return names.get(node.id)
    return None


def _text(node: ast.expr, names: dict[str, object]) -> str | None:
    text = _value(node, names)
    return text if isinstance(text, str) and text else None


def _help(call: ast.Call, names: dict[str, object]) -> str | None:
    """`help=TEXT`, or `**({"help": TEXT} if TEXT else {})`."""
    for keyword in call.keywords:
        if keyword.arg == "help":
            return _text(keyword.value, names)
        if keyword.arg is None and isinstance(keyword.value, ast.IfExp):
            chosen = keyword.value
            branch = chosen.body if _value(chosen.test, names) else chosen.orelse
            if isinstance(branch, ast.Dict):
                for key, value in zip(branch.keys, branch.values, strict=True):
                    if isinstance(key, ast.Constant) and key.value == "help":
                        return _text(value, names)
    return None


def _bind(target: ast.expr, item: ast.expr) -> dict[str, object] | None:
    if isinstance(target, ast.Name) and isinstance(item, ast.Constant):
        return {target.id: item.value}
    if not (isinstance(target, ast.Tuple) and isinstance(item, ast.Tuple)):
        return None
    pairs = list(zip(target.elts, item.elts, strict=False))
    if len(target.elts) != len(item.elts) or not all(
        isinstance(t, ast.Name) and isinstance(e, ast.Constant) for t, e in pairs
    ):
        return None
    return {t.id: e.value for t, e in pairs}


class _ParserWalk:
    """One walk of `build_parser` in source order. A name holds a parser or a group of
    subparsers, each with the command path it adds to and whether argparse shows it."""

    def __init__(self) -> None:
        self.parsers: dict[str, tuple[tuple[str, ...], bool]] = {}
        self.groups: dict[str, tuple[tuple[str, ...], bool]] = {}
        self.commands: list[Command] = []
        self.choices: dict[tuple[tuple[str, ...], str], tuple[str, ...]] = {}

    def walk(self, body: list[ast.stmt], names: dict[str, object]) -> None:
        for stmt in body:
            if isinstance(stmt, ast.For) and isinstance(stmt.iter, (ast.Tuple, ast.List)):
                for item in stmt.iter.elts:
                    bound = _bind(stmt.target, item)
                    if bound is not None:
                        self.walk(stmt.body, {**names, **bound})
                continue
            if isinstance(stmt, (ast.Assign, ast.Expr)) and isinstance(stmt.value, ast.Call):
                target = None
                if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
                    target = getattr(stmt.targets[0], "id", None)
                self._call(stmt.value, target, names)
            for field in ("body", "orelse", "finalbody", "handlers"):
                children = getattr(stmt, field, None)
                if isinstance(children, list):
                    self.walk(children, names)

    def _call(self, call: ast.Call, target: str | None, names: dict[str, object]) -> None:
        func = call.func
        if not isinstance(func, ast.Attribute):
            return
        if func.attr == "ArgumentParser" and target:
            self.parsers[target] = ((), True)
            return
        owner = func.value.id if isinstance(func.value, ast.Name) else None
        if func.attr == "add_subparsers" and owner in self.parsers and target:
            self.groups[target] = self.parsers[owner]
        elif func.attr == "add_parser" and owner in self.groups and call.args:
            name = _text(call.args[0], names)
            if name is None:
                return
            base, shown = self.groups[owner]
            text = _help(call, names)
            path = (*base, name)
            if shown and text is not None:
                self.commands.append(Command(path, text))
            if target:
                self.parsers[target] = (path, shown and text is not None)
        elif func.attr == "add_argument" and owner in self.parsers and call.args:
            name = _text(call.args[0], names)
            given = next((k.value for k in call.keywords if k.arg == "choices"), None)
            values = _strings(given)
            if name and not name.startswith("-") and values:
                self.choices[(self.parsers[owner][0], name)] = values


def parser(inv: ProjectInventory) -> Parser | None:
    """What `cli.build_parser` declares, or None when it is gone."""
    fn = _function(inv, "cli", "build_parser")
    if fn is None:
        return None
    walk = _ParserWalk()
    walk.walk(fn.body, {})
    return Parser(tuple(walk.commands), walk.choices)


def _events(test: ast.expr) -> tuple[str, ...] | None:
    """`event == "x"` or `event in ("x", "y")`."""
    if not (
        isinstance(test, ast.Compare)
        and isinstance(test.left, ast.Name)
        and test.left.id == "event"
        and len(test.ops) == 1
    ):
        return None
    right = test.comparators[0]
    if isinstance(test.ops[0], ast.Eq) and isinstance(right, ast.Constant):
        return (right.value,) if isinstance(right.value, str) else None
    if isinstance(test.ops[0], ast.In):
        return _strings(right)
    return None


def _returned(stmt: ast.stmt) -> str | None:
    """`f` for `return f(...)`."""
    if isinstance(stmt, ast.Return) and isinstance(stmt.value, ast.Call):
        func = stmt.value.func
        return func.id if isinstance(func, ast.Name) else None
    return None


def _reads(node: ast.AST, name: str) -> bool:
    """True when the node reads the name, or calls a function or method by that name."""
    return any(
        (isinstance(n, ast.Name) and n.id == name)
        or (isinstance(n, ast.Attribute) and n.attr == name)
        for n in ast.walk(node)
    )


def hook_routes(inv: ProjectInventory, choices: tuple[str, ...]) -> tuple[HookRoute, ...] | None:
    """Each branch of `hookrun.run_hook` in order, then its default for the `choices` that no
    branch names. A branch on `event` that is not `if <test>: return f(...)` with a literal test
    gives an `inline` route, so a repo test fails on it. None when `run_hook` is gone."""
    fn = _function(inv, "hookrun", "run_hook")
    if fn is None:
        return None
    routes: list[HookRoute] = []
    payload = False
    for stmt in fn.body:
        if isinstance(stmt, (ast.If, ast.Match)):
            test = stmt.test if isinstance(stmt, ast.If) else stmt.subject
            if not _reads(test, "event"):
                continue
            events = _events(test) if isinstance(stmt, ast.If) and not stmt.orelse else None
            name = _returned(stmt.body[0]) if events and len(stmt.body) == 1 else None
            handler = f"hookrun.{name}" if name else "inline"
            routes.append(HookRoute(events or (), handler, payload))
        elif _reads(stmt, "read_payload"):
            payload = True
        elif name := _returned(stmt):
            named = {event for route in routes for event in route.events}
            rest = tuple(event for event in choices if event not in named)
            if rest:
                routes.append(HookRoute(rest, f"hookrun.{name}", payload))
            break
    return tuple(routes)


def hook_page(inv: ProjectInventory, parent: str) -> Page | None:
    """Which handler each `memory hook` event runs, or None when `run_hook` is gone."""
    found = parser(inv)
    choices = found.choices.get((("hook",), "event"), ()) if found else ()
    routes = hook_routes(inv, choices)
    if routes is None:
        return None
    lines = ["flowchart LR"]
    for key, title, payload in (
        ("Git", "Git hooks (no payload)", False),
        ("Agent", "Agent hooks", True),
    ):
        events = [event for route in routes if route.payload is payload for event in route.events]
        if events:
            lines.append(f'    subgraph {key}["{title}"]')
            lines += [f'        e_{node_id(event)}["{event}"]' for event in events]
            lines.append("    end")
    drawn: set[str] = set()
    for index, route in enumerate(routes):
        inline = route.handler == "inline"
        key = f"h_inline_{index}" if inline else f"h_{node_id(route.handler)}"
        if key not in drawn:
            drawn.add(key)
            lines.append(f'    {key}["{route.handler}"]')
        lines += [f"    e_{node_id(event)} --> {key}" for event in route.events]
    table = ["| Event | Handler |", "|---|---|"]
    for route in routes:
        if not route.events:
            table.append(f"| (a branch this page cannot read) | `{route.handler}` |")
        for event in route.events:
            note = " (not a `memory hook` choice)" if choices and event not in choices else ""
            table.append(f"| `{event}`{note} | `{route.handler}` |")
    body = (
        "# Hook flow\n\n"
        "Each `memory hook` event and the function that runs it, from `hookrun.run_hook` and "
        "the `memory hook` choices in `cli.build_parser`. A git hook runs before the hook reads "
        "a payload. The page shows which handler runs, not what it does.\n\n"
        "```mermaid\n" + "\n".join(lines) + "\n```\n\n" + "\n".join(table) + "\n"
    )
    return Page(
        state_path="agent-session.md",
        id="agent-session",
        title="Hook flow",
        kind="flow",
        status="implemented",
        summary="Which hookrun function each memory hook event runs.",
        parent=parent,
        sources=_sources(inv, ["hookrun", "cli"]),
        diagram_links={},
        body=body,
    )


def command_table(found: Parser) -> str:
    rows = ["| Command | What it does |", "|---|---|"]
    rows += [f"| `memory {' '.join(c.path)}` | {_cell(c.help)} |" for c in found.commands]
    return "\n".join(rows) + "\n"


UNSORTED = "Unsorted"


@dataclass(frozen=True)
class AreaMap:
    areas: tuple[tuple[str, tuple[str, ...]], ...]  # area, its module stems, in table order
    unsorted: tuple[str, ...]  # stems that no area claims
    links: tuple[tuple[str, str], ...]  # area -> area, presence only, sorted
    imports_from: tuple[tuple[str, tuple[str, ...]], ...]  # stem -> other areas it imports from


def claims(pattern: str, stem: str) -> bool:
    return stem.startswith(pattern[:-1]) if pattern.endswith("*") else stem == pattern


def module_files(inv: ProjectInventory) -> dict[str, str]:
    """Each module of the package by its stem, as its path, in stem order."""
    found = {
        f.path.removeprefix(f"{PACKAGE}/").removesuffix(".py"): f.path
        for f in inv.files
        if f.path.startswith(f"{PACKAGE}/") and f.path.endswith(".py")
    }
    return {
        stem: found[stem] for stem in sorted(found) if "/" not in stem and stem not in SKIP_MODULES
    }


def area_map(inv: ProjectInventory, areas: tuple[tuple[str, tuple[str, ...]], ...]) -> AreaMap:
    """Each module in the first area whose pattern claims it, and the imports between areas.
    An import at any depth of a file counts, so a lazy import draws a link too."""
    files = module_files(inv)
    owner = {
        stem: next(
            (area for area, patterns in areas if any(claims(p, stem) for p in patterns)),
            UNSORTED,
        )
        for stem in files
    }
    stem_of = {path: stem for stem, path in files.items()}
    order = [area for area, _ in areas] + [UNSORTED]
    links: set[tuple[str, str]] = set()
    imports_from = []
    for item in inv.files:
        stem = stem_of.get(item.path)
        if stem is None:
            continue
        theirs = {owner[stem_of[p]] for p in item.imports if p in stem_of} - {owner[stem]}
        links.update((owner[stem], area) for area in theirs)
        imports_from.append((stem, tuple(sorted(theirs, key=order.index))))
    return AreaMap(
        areas=tuple((area, tuple(s for s in files if owner[s] == area)) for area, _ in areas),
        unsorted=tuple(s for s in files if owner[s] == UNSORTED),
        links=tuple(sorted(links)),
        imports_from=tuple(sorted(imports_from)),
    )


def _area_id(area: str) -> str:
    return f"area-{area}"


def architecture_pages(
    inv: ProjectInventory, areas: tuple[tuple[str, tuple[str, ...]], ...], parent: str
) -> list[Page]:
    """The area map with the command table, then one page for each area with modules. An empty
    list when the package has no module."""
    found = area_map(inv, areas)
    groups = [(area, stems) for area, stems in found.areas if stems]
    if not groups and not found.unsorted:
        return []
    lines = ["flowchart TB"]
    lines += [f'    a_{node_id(area)}["{area}"]' for area, _ in groups]
    if found.unsorted:
        lines.append(f'    a_{UNSORTED}["{UNSORTED}: {", ".join(found.unsorted)}"]')
    lines += [f"    a_{node_id(a)} --> a_{node_id(b)}" for a, b in found.links]
    commands = parser(inv)
    body = (
        "# Package architecture\n\n"
        f"Each box is an area of modules, named in `AREAS` in `{TABLES}`. An arrow means that a "
        "module of one area imports a module of the other, at any depth in the file. A box opens "
        "a page that lists its modules.\n\n"
        "```mermaid\n" + "\n".join(lines) + "\n```\n"
    )
    if commands:
        body += "\n## Commands\n\n" + command_table(commands)
    imports = dict(found.imports_from)
    files = module_files(inv)
    pages = [
        Page(
            state_path="architecture.md",
            id="architecture",
            title="Package architecture",
            kind="service",
            status="implemented",
            summary="The areas of the package, the imports between them, and the commands.",
            parent=parent,
            sources=tuple(files.values()),
            diagram_links={f"a_{node_id(area)}": _area_id(area) for area, _ in groups},
            body=body,
        )
    ]
    for area, stems in groups:
        table = ["| Module | Imports from other areas |", "|---|---|"]
        table += [f"| `{s}` | {', '.join(imports.get(s, ())) or 'none'} |" for s in stems]
        pages.append(
            Page(
                state_path=f"areas/{area}.md",
                id=_area_id(area),
                title=f"Area: {area}",
                kind="service",
                status="implemented",
                summary=f"The modules of the {area} area and the areas each one imports from.",
                parent="architecture",
                sources=tuple(files[s] for s in stems),
                diagram_links={},
                body=f"# Area: {area}\n\n" + "\n".join(table) + "\n",
            )
        )
    return pages
