"""The "How it behaves" atlas page: the behavior shape (`docs_shape`) as three tables."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable

from cairnkit.docs_cmd import Page
from cairnkit.docs_inventory import first_sentence
from cairnkit.docs_shape import (
    CallSite,
    Command,
    FieldKind,
    Model,
    Route,
    Schedule,
    Shape,
    StateField,
    StateFunc,
    StateGroup,
    VariableWrite,
    Write,
    state_groups,
)

PAGE_ID = "how-it-behaves"
PAGE_PATH = f"{PAGE_ID}.md"
SUMMARY_GATES = 3
_PROSE_ESCAPES = re.compile(r"([\\`|<>\[\]&*])")


def _cell(text: str) -> str:
    """Repo text as prose in a table cell: one line, the first sentence, and each character
    that Markdown or HTML would act on escaped."""
    return _PROSE_ESCAPES.sub(r"\\\1", first_sentence(" ".join(text.split())) or "-")


def _code(text: object) -> str:
    """Repo text as a code span in a table cell. A code span shows HTML as text; a pipe still
    needs its escape so the table keeps its columns."""
    plain = " ".join(str(text).split()).replace("`", "'")
    return "`" + plain.replace("|", "\\|") + "`"


def _codes(names: Iterable[str]) -> str:
    return ", ".join(_code(name) for name in names) or "-"


def _n(count: int, word: str) -> str:
    return f"{count} {word if count == 1 else word + 's'}"


def shortest(names: set[str], least: int) -> dict[str, str]:
    """The shortest dotted ending of each name that no other name has, with at least `least`
    parts: `shop.models.Item` and `blog.models.Item` stay whole, a lone `Item` is `Item`."""
    endings = Counter(
        ".".join(parts[-k:])
        for name in names
        for parts in [name.split(".")]
        for k in range(1, len(parts) + 1)
    )
    found = {}
    for name in names:
        parts = name.split(".")
        found[name] = next(
            (
                tail
                for k in range(min(least, len(parts)), len(parts) + 1)
                if endings[tail := ".".join(parts[-k:])] == 1
            ),
            name,
        )
    return found


class Names:
    """How the page shows each full dotted name of the shape: functions with their module, and
    classes and gates alone, each longer only where two would read the same."""

    def __init__(self, items: Shape):
        functions: set[str] = set()
        classes: set[str] = set()
        gates: set[str] = set()
        for item in items:
            if isinstance(item, Route):
                functions |= {item.handler, *item.calls}
                gates |= set(item.before)
            elif isinstance(item, Command):
                functions |= set(item.calls)
            elif isinstance(item, Write):
                functions.add(item.function)
                classes.add(item.model)
            elif isinstance(item, StateFunc):
                functions.add(item.function)
                classes |= {name for name in item.returns if not name.startswith(("'", '"'))}
            elif isinstance(item, (Model, StateField)):
                classes.add(item.name if isinstance(item, Model) else item.model)
        self._shown = {
            **shortest(gates, 1),
            **shortest(classes, 1),
            **shortest(functions, 2),
        }

    def __call__(self, name: str) -> str:
        return self._shown.get(name, name)

    def before(self, route: Route) -> str:
        """What runs before a route, as a short label for a summary line."""
        if not route.before:
            return "unknown" if route.before_unknown else "nothing runs before"
        label = " + ".join(self(name) for name in route.before)
        return f"{label} + unknown" if route.before_unknown else label


def shape_line(items: Shape, names: Names | None = None) -> str | None:
    """What the shape says about a part of the project, such as "35 API routes (the_host 16,
    ...), 5 commands, 11 models", or None when it says nothing."""
    names = names or Names(items)
    routes = [item for item in items if isinstance(item, Route)]
    parts = []
    if routes:
        gates = Counter(names.before(route) for route in routes)
        ranked = sorted(gates.items(), key=lambda pair: (-pair[1], pair[0]))
        shown = [f"{name} {count}" for name, count in ranked[:SUMMARY_GATES]]
        rest = ranked[SUMMARY_GATES:]
        if rest:
            shown.append(f"{_n(len(rest), 'more gate')} {sum(count for _, count in rest)}")
        parts.append(f"{_n(len(routes), 'API route')} ({', '.join(shown)})")
    for kind, word in ((Schedule, "schedule"), (Command, "command"), (Model, "model")):
        count = sum(1 for item in items if isinstance(item, kind))
        if count:
            parts.append(_n(count, word))
    return ", ".join(parts) or None


def has_page(items: Shape) -> bool:
    return any(
        isinstance(item, (Route, Schedule, Command, StateField, StateFunc)) for item in items
    )


def _where(name: str, path: str) -> str:
    return f"{_code(name)} in {_code(path)}"


def _heading(route: Route, names: Names) -> str:
    listed = ", ".join(_code(names(name)) for name in route.before)
    if not route.before:
        return "Unknown what runs before" if route.before_unknown else "Nothing runs before"
    return f"Runs before: {listed}" + (", and maybe more" if route.before_unknown else "")


def _routes_section(items: Shape, names: Names) -> str | None:
    routes = sorted(
        (item for item in items if isinstance(item, Route)),
        key=lambda r: (r.path, r.method, not r.mounted, r.handler),
    )
    if not routes:
        return None
    callers: dict[str, set[str]] = {}
    for item in items:
        if isinstance(item, CallSite):
            callers.setdefault(item.route_path, set()).add(item.source.path)
    groups: dict[str, list[Route]] = {}
    for route in routes:
        groups.setdefault(_heading(route, names), []).append(route)
    parts = [
        "## What a person can do",
        f"{_n(len(routes), 'API route')}, grouped by what the framework runs before each one: "
        "`auth=` of the route, its router or its API for Django Ninja, and `dependencies=` and "
        "`Depends(...)` parameters for FastAPI. A dependency can do more than check who calls, "
        "such as open a database. Middleware is not listed. Nothing runs before means that "
        "the code says so, such as `auth=None`. Unknown means that the code which mounts the "
        "route or sets its gate is not where the tool can read it. Outcomes are the HTTP "
        "status codes that the route declares. Calls are the project functions that the route "
        "itself calls, in no order. Called from names the TypeScript or JavaScript files that "
        "write the path as a literal. A path that starts with `...` is under a mount that the "
        "tool did not find.",
    ]
    ranked = sorted(groups.items(), key=lambda pair: (-len(pair[1]), pair[0]))
    for title, group in ranked:
        rows = [
            "| Method | Path | What it does | Outcomes | Calls | Called from | Handler |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
        rows.extend(
            f"| {route.method} | {_code(route.path if route.mounted else '...' + route.path)} "
            f"| {_cell(route.summary or '-')} "
            f"| {', '.join(map(str, route.outcomes)) or '-'} "
            f"| {_codes(names(call) for call in route.calls)} "
            f"| {_codes(sorted(callers.get(route.path, ())) if route.mounted else ())} "
            f"| {_where(names(route.handler), route.source.path)} |"
            for route in group
        )
        parts.append(f"### {title} ({_n(len(group), 'route')})\n\n" + "\n".join(rows))
    return "\n\n".join(parts)


def _runs_section(items: Shape, names: Names) -> str | None:
    schedules = sorted(
        (item for item in items if isinstance(item, Schedule)), key=lambda s: (s.source, s.target)
    )
    commands = sorted(
        (item for item in items if isinstance(item, Command)), key=lambda c: (c.name, c.source)
    )
    if not schedules and not commands:
        return None
    # A Vercel cron sends a GET to its path.
    handlers = {
        item.path: item
        for item in items
        if isinstance(item, Route) and item.mounted and item.method == "GET"
    }
    parts = ["## What runs by itself"]
    if schedules:
        rows = ["| When | Runs | Handler | Calls | Config |", "| --- | --- | --- | --- | --- |"]
        for item in schedules:
            route = handlers.get(item.target)
            rows.append(
                f"| {_code(item.when)} | {_code(item.target)} "
                f"| {_code(names(route.handler)) if route else '-'} "
                f"| {_codes(names(call) for call in route.calls) if route else '-'} "
                f"| {_code(item.source.path)} |"
            )
        parts.append("### On a schedule\n\n" + "\n".join(rows))
    if commands:
        rows = ["| Command | What it does | Calls | Code |", "| --- | --- | --- | --- |"]
        rows.extend(
            f"| {_code(item.name)} | {_cell(item.summary or '-')} "
            f"| {_codes(names(call) for call in item.calls)} | {_code(item.source.path)} |"
            for item in commands
        )
        parts.append(
            "### Commands\n\nEach command runs with `manage.py NAME`, by a person or by a "
            "scheduler.\n\n" + "\n".join(rows)
        )
    return "\n\n".join(parts)


def _field_text(item: StateField) -> str:
    if item.kind is FieldKind.CHOICES:
        what = _codes(item.values) if item.values else "choices"
    elif item.kind is FieldKind.BOOL:
        what = "true or false"
    else:
        what = "can be empty"
    return f"{_code(item.field)} ({what})"


def _writer_text(group: StateGroup, names: Names, variable: dict[tuple[str, str], set[str]]) -> str:
    """The Changed by cell. `variable` holds, by (model, field), each module that writes the
    model through a variable field name and names that field as a string."""
    by_function: dict[str, list[Write]] = {}
    for write in group.writes:
        by_function.setdefault(write.function, []).append(write)
    fields = [member.field for member in group.fields]
    texts = []
    for function, writes in sorted(by_function.items(), key=lambda pair: names(pair[0])):
        values: dict[str, str] = {}
        for write in writes:
            for name, value in write.fields:
                if name in fields:
                    values.setdefault(name, value)
        sets = ", ".join(
            _code(name if value == "set" else f"{name} = {value}")
            for name in fields
            if (value := values.get(name)) is not None
        )
        texts.append(f"{_code(names(function))} sets {sets} ({_code(writes[0].source.path)})")
    maybe = sorted(
        {path for member in group.fields for path in variable.get((group.model, member.field), ())}
        - {write.source.path for write in group.writes}
    )
    if texts and maybe:
        texts.append(f"maybe through a variable: {_codes(maybe)}")
    if texts:
        return "; ".join(texts)
    if len(maybe) == 1:
        return (
            f"No literal write. {_code(maybe[0])} writes the model through a variable and names "
            "this field as a string."
        )
    if maybe:
        return (
            f"No literal write. {_codes(maybe)} write the model through a variable and name this "
            "field as a string."
        )
    return "No write with a literal field name found."


def _state_section(items: Shape, names: Names) -> str | None:
    groups = state_groups(items)
    funcs = sorted(
        (item for item in items if isinstance(item, StateFunc)),
        key=lambda f: (f.source, f.function),
    )
    if not groups and not funcs:
        return None
    models = {item.name: item for item in items if isinstance(item, Model)}
    parts = [
        "## What can change a thing",
        "Each row is a group of model fields that may hold a state: a field with choices, a "
        "true-or-false field, or a date or text field that can be empty. A field joins a "
        "shorter field of the same model when its name starts with that name and one "
        "statement sets both. Changed by lists each function that sets one of them with a "
        "literal field name, on a row whose model the code shows: `self` in a model's method, "
        "a name bound to a model, or `Model.objects`. It also reads `setattr` with a literal "
        "name and `update(**{...})` with literal keys. For a write through any other "
        "variable, the row names each module that writes the model through a variable and "
        "holds the field name as a string. That module may not write this field.",
    ]
    variable: dict[tuple[str, str], set[str]] = {}
    for item in items:
        if isinstance(item, VariableWrite):
            variable.setdefault((item.model, item.field), set()).add(item.source.path)
    by_model: dict[str, list[StateGroup]] = {}
    for group in groups:
        by_model.setdefault(group.model, []).append(group)
    for model, found in sorted(by_model.items(), key=lambda pair: names(pair[0])):
        where = f" in {_code(models[model].source.path)}" if model in models else ""
        rows = ["| Group | Fields | Changed by |", "| --- | --- | --- |"]
        rows.extend(
            f"| {_code(group.name)} | {', '.join(_field_text(f) for f in group.fields)} "
            f"| {_writer_text(group, names, variable)} |"
            for group in found
        )
        parts.append(f"### {_code(names(model))}{where}\n\n" + "\n".join(rows))
    quiet = sorted(names(model) for model in set(models) - set(by_model))
    if quiet:
        parts.append(f"No field of these models may hold a state: {_codes(quiet)}.")
    if funcs:
        rows = ["| Function | Returns one of | Code |", "| --- | --- | --- |"]
        rows.extend(
            f"| {_code(names(item.function))} | {_codes(names(r) for r in item.returns)} "
            f"| {_code(item.source.path)} |"
            for item in funcs
        )
        parts.append(
            "### Functions that name a state\n\nEach returns one of a closed set of classes "
            "or literals, so its return type names the states.\n\n" + "\n".join(rows)
        )
    return "\n\n".join(parts)


def behavior_page(items: Shape, root_id: str, names: Names | None = None) -> Page:
    names = names or Names(items)
    sections = [
        section
        for section in (
            _routes_section(items, names),
            _runs_section(items, names),
            _state_section(items, names),
        )
        if section
    ]
    intro = (
        "What the code shows, read by `memory docs` with no model. It says what can happen and "
        "what can change a thing. It does not say in what order, or under which conditions: "
        "read the code of each handler for that. It does not read Celery tasks, Django "
        "signals or django-fsm transitions yet. It reads no frontend state, such as React "
        "state or a reducer: from TypeScript and JavaScript files it reads only the API paths "
        "that they write as a literal."
    )
    summary = shape_line(items, names)
    body = "\n\n".join(
        ["# How it behaves", intro, *([f"{summary}."] if summary else []), *sections]
    )
    return Page(
        state_path=PAGE_PATH,
        id=PAGE_ID,
        title="How it behaves",
        kind="contract",
        status="implemented",
        summary="What a person can do, what runs by itself, and what can change a thing.",
        parent=root_id,
        sources=tuple(sorted({item.source.path for item in items})),
        body=body + "\n",
    )
