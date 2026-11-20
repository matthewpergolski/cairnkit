"""The "How it behaves" atlas page: the behavior shape (`docs_shape`) as three tables."""

from __future__ import annotations

from collections import Counter

from cairnkit.docs_cmd import Page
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
    Write,
    state_groups,
)

PAGE_ID = "how-it-behaves"
PAGE_PATH = f"{PAGE_ID}.md"
SUMMARY_GATES = 3


def _cell(text: str) -> str:
    return " ".join(text.split()).replace("|", "\\|")


def _code(text: object) -> str:
    return "`" + _cell(str(text)).replace("`", "'") + "`"


def _codes(names: tuple[str, ...] | list[str]) -> str:
    return ", ".join(_code(name) for name in names) or "-"


def _n(count: int, word: str) -> str:
    return f"{count} {word if count == 1 else word + 's'}"


def _gate_label(gate: tuple[str, ...]) -> str:
    return " + ".join(gate) or "no gate"


def shape_line(items: Shape) -> str | None:
    """What the shape says about a part of the project, such as "35 API routes (the_host 16,
    ...), 5 commands, 11 models", or None when it says nothing."""
    routes = [item for item in items if isinstance(item, Route)]
    parts = []
    if routes:
        gates = Counter(_gate_label(route.gate) for route in routes)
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


def _routes_section(items: Shape) -> str | None:
    routes = sorted(
        (item for item in items if isinstance(item, Route)),
        key=lambda r: (r.path, r.method, r.source),
    )
    if not routes:
        return None
    callers: dict[str, set[str]] = {}
    for item in items:
        if isinstance(item, CallSite):
            callers.setdefault(item.route_path, set()).add(item.source.path)
    by_gate: dict[tuple[str, ...], list[Route]] = {}
    for route in routes:
        by_gate.setdefault(route.gate, []).append(route)
    parts = [
        "## What a person can do",
        f"{_n(len(routes), 'API route')}, grouped by the gate that runs before each one. "
        "Outcomes are the HTTP status codes that the route declares. Calls are the project "
        "functions that the route itself calls, in no order. Called from names the "
        "TypeScript or JavaScript files that write the path as a literal.",
    ]
    ranked = sorted(by_gate.items(), key=lambda pair: (-len(pair[1]), _gate_label(pair[0])))
    for gate, group in ranked:
        title = " + ".join(_code(name) for name in gate) or "No gate"
        rows = [
            "| Method | Path | What it does | Outcomes | Calls | Called from | Code |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
        rows.extend(
            f"| {route.method} | {_code(route.path)} | {_cell(route.summary or '-')} "
            f"| {', '.join(map(str, route.outcomes)) or '-'} | {_codes(route.calls)} "
            f"| {_codes(sorted(callers.get(route.path, ())))} | {_code(route.source)} |"
            for route in group
        )
        parts.append(f"### {title} ({_n(len(group), 'route')})\n\n" + "\n".join(rows))
    return "\n\n".join(parts)


def _runs_section(items: Shape) -> str | None:
    schedules = sorted(
        (item for item in items if isinstance(item, Schedule)), key=lambda s: (s.source, s.target)
    )
    commands = sorted(
        (item for item in items if isinstance(item, Command)), key=lambda c: (c.name, c.source)
    )
    if not schedules and not commands:
        return None
    routes = {item.path: item for item in items if isinstance(item, Route)}
    parts = ["## What runs by itself"]
    if schedules:
        rows = ["| When | Runs | Handler | Calls | Code |", "| --- | --- | --- | --- | --- |"]
        for item in schedules:
            route = routes.get(item.target)
            rows.append(
                f"| {_code(item.when)} | {_code(item.target)} "
                f"| {_code(route.handler) if route else '-'} "
                f"| {_codes(route.calls) if route else '-'} | {_code(item.source)} |"
            )
        parts.append("### On a schedule\n\n" + "\n".join(rows))
    if commands:
        rows = ["| Command | What it does | Calls | Code |", "| --- | --- | --- | --- |"]
        rows.extend(
            f"| {_code(item.name)} | {_cell(item.summary or '-')} | {_codes(item.calls)} "
            f"| {_code(item.source)} |"
            for item in commands
        )
        parts.append(
            "### Commands\n\nEach command runs with `manage.py NAME`, by a person or by a "
            "scheduler.\n\n" + "\n".join(rows)
        )
    return "\n\n".join(parts)


def _field_text(item: StateField) -> str:
    if item.kind is FieldKind.CHOICES:
        what = ", ".join(item.values) or "choices"
    elif item.kind is FieldKind.BOOL:
        what = "true or false"
    else:
        what = "can be empty"
    return f"{_code(item.field)} ({what})"


def _writer_text(group: StateGroup) -> str:
    by_function: dict[str, list[Write]] = {}
    for write in group.writes:
        by_function.setdefault(write.function, []).append(write)
    names = [member.field for member in group.fields]
    texts = []
    for function, writes in sorted(by_function.items()):
        values: dict[str, str] = {}
        for write in writes:
            for name, value in write.fields:
                if name in names:
                    values.setdefault(name, value)
        sets = ", ".join(
            name if value == "set" else f"{name} = {value}"
            for name in names
            if (value := values.get(name)) is not None
        )
        texts.append(f"{_code(function)} sets {_cell(sets)} ({_code(writes[0].source)})")
    return "; ".join(texts) or "No write found in the code."


def _state_section(items: Shape) -> str | None:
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
        "literal field name. A write through a variable, such as `setattr` or "
        "`update(**fields)`, is not seen.",
    ]
    by_model: dict[str, list[StateGroup]] = {}
    for group in groups:
        by_model.setdefault(group.model, []).append(group)
    for model, found in sorted(by_model.items()):
        where = f" ({_code(models[model].source)})" if model in models else ""
        rows = ["| Group | Fields | Changed by |", "| --- | --- | --- |"]
        rows.extend(
            f"| {_code(group.name)} | {', '.join(_field_text(f) for f in group.fields)} "
            f"| {_writer_text(group)} |"
            for group in found
        )
        parts.append(f"### {model}{where}\n\n" + "\n".join(rows))
    quiet = sorted(set(models) - set(by_model))
    if quiet:
        parts.append(f"No field of these models may hold a state: {_codes(quiet)}.")
    if funcs:
        rows = ["| Function | Returns one of | Code |", "| --- | --- | --- |"]
        rows.extend(
            f"| {_code(item.function)} | {_codes(item.returns)} | {_code(item.source)} |"
            for item in funcs
        )
        parts.append(
            "### Functions that name a state\n\nEach returns one of a closed set of classes "
            "or literals, so its return type names the states.\n\n" + "\n".join(rows)
        )
    return "\n\n".join(parts)


def behavior_page(items: Shape, root_id: str) -> Page:
    sections = [
        section
        for section in (_routes_section(items), _runs_section(items), _state_section(items))
        if section
    ]
    intro = (
        "What the code shows, read by `memory docs` with no model. It says what can happen and "
        "what can change a thing. It does not say in what order, or under which conditions: "
        "read the code at each `Code` line for that."
    )
    summary = shape_line(items)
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
