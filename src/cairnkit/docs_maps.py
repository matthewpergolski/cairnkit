"""Maps of cairnkit built from its code: the lifecycles, the hook flow, the commands, the areas.

The code gives each skeleton: the states, the events, the commands, the imports. A small table
in `docs_pages_cairnkit` gives what the code cannot say, such as where a move starts, and a repo
test fails when the table and the code disagree. Everything here reads the inventory only.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass

from cairnkit.docs_cmd import Page
from cairnkit.docs_inventory import ProjectInventory, node_id

PACKAGE = "src/cairnkit"
CREATED = "[*]"
ANY = "*"
TABLES = "src/cairnkit/docs_pages_cairnkit.py"
_FUNCS = (ast.FunctionDef, ast.AsyncFunctionDef)


@dataclass(frozen=True)
class Transition:
    source: str  # a state, CREATED, or ANY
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
    return tuple(e.value for e in node.elts)  # type: ignore[attr-defined]


def state_values(inv: ProjectInventory, lifecycle: Lifecycle) -> tuple[str, ...] | None:
    """The set as the code writes it, or None when it is gone or is not a literal tuple of str."""
    tree = package_trees(inv).get(lifecycle.module)
    return _strings(_assigned(tree, lifecycle.name)) if tree else None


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


def _write_params(trees: dict[str, ast.Module], field: str) -> dict[str, tuple[int | None, str]]:
    """Each module-level function that sets the field to one of its own parameters, as
    name -> (position of that parameter or None, its name)."""
    found: dict[str, tuple[int | None, str]] = {}
    for tree in trees.values():
        for fn in tree.body:
            if not isinstance(fn, _FUNCS):
                continue
            positional = [a.arg for a in (*fn.args.posonlyargs, *fn.args.args)]
            names = {*positional, *(a.arg for a in fn.args.kwonlyargs)}
            for node in ast.walk(fn):
                if (
                    isinstance(node, ast.Assign)
                    and isinstance(node.value, ast.Name)
                    and node.value.id in names
                    and any(_sets_field(t, field) for t in node.targets)
                ):
                    param = node.value.id
                    found[fn.name] = (
                        positional.index(param) if param in positional else None,
                        param,
                    )
    return found


def _literal(node: ast.expr | None, values: set[str]) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in values:
        return node.value
    return None


def _call_argument(call: ast.Call, where: tuple[int | None, str]) -> ast.expr | None:
    index, name = where
    if index is not None and index < len(call.args):
        return call.args[index]
    return next((k.value for k in call.keywords if k.arg == name), None)


def literal_writes(inv: ProjectInventory, lifecycle: Lifecycle) -> frozenset[Write]:
    """Each place in the package that writes a value of the set as a literal, by its writer."""
    values = set(state_values(inv, lifecycle) or ())
    trees = package_trees(inv)
    params = _write_params(trees, lifecycle.field)
    found: set[Write] = set()
    for module, tree in trees.items():
        for name, fn in _functions(tree):
            writer = f"{module}.{name}"
            for node in ast.walk(fn):
                hits: list[str | None] = []
                if isinstance(node, ast.Assign):
                    if any(_sets_field(t, lifecycle.field) for t in node.targets):
                        hits.append(_literal(node.value, values))
                elif isinstance(node, ast.Dict):
                    hits += [
                        _literal(v, values)
                        for k, v in zip(node.keys, node.values, strict=True)
                        if isinstance(k, ast.Constant) and k.value == lifecycle.field
                    ]
                elif isinstance(node, ast.Call):
                    func = node.func
                    called = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
                    if called in params:
                        hits.append(_literal(_call_argument(node, params[called]), values))
                found.update(Write(writer, value) for value in hits if value)
    return frozenset(found)


def _state_node(value: str) -> str:
    return f"s_{node_id(value)}"


def _how(move: Transition) -> str:
    return f"read time: {move.label}" if move.read_time else move.label


def _from(source: str) -> str:
    return {CREATED: "(new)", ANY: "Any state"}.get(source, f"`{source}`")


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
    lines = ["stateDiagram-v2"]
    lines += [f'    state "{v}" as {_state_node(v)}' for v in (*values, *lifecycle.extra)]
    if any(move.source == ANY for move in moves):
        lines.append('    state "Any state" as Any')
    ends = {CREATED: "[*]", ANY: "Any"}
    for source, target, how in dict.fromkeys((m.source, m.target, _how(m)) for m in moves):
        start = ends.get(source) or _state_node(source)
        lines.append(f"    {start} --> {_state_node(target)}: {how}")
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
    if any(move.source == ANY for move in moves):
        notes.append("An arrow from Any state starts at each state that its writer accepts.")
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
    modules = [lifecycle.module, *sorted({m.writer.split(".")[0] for m in moves})]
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
