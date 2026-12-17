"""Read one story page (Nessa Docs Markdown) and check it before `memory docs save` stamps it.

The checks need no model. They hold the page to the Nessa front matter, one Mermaid diagram,
a `card=` that Nessa knows and that fits the chart, `diagramDetails` targets that exist, no long
dash, and coverage: each write site, outcome, schedule and state in the subject's shape is cited
in a `Code:` line or listed under a `Not shown` heading with a reason. They are never stricter
than Nessa: what Nessa takes with no warning, such as a class that is no role, gets a note.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from cairnkit.docs_inventory import read_file
from cairnkit.docs_subjects import Scenario, Step

REQUIRED = ("id", "title", "kind", "status", "summary", "parent", "sources", "diagramLinks")
OPTIONAL = ("diagramDetails", "sourceRevision")
KINDS = (
    "system",
    "service",
    "feature",
    "flow",
    "statechart",
    "operation",
    "contract",
    "guide",
    "process",
)
STATUSES = ("implemented", "mixed", "fixture", "proposed", "reference")
LONG_DASHES = "—―⸺⸻"
NOT_SHOWN = "not shown"
# Nessa's own lists: STATE_ROLES (nessa-docs shared/api.ts), and the chart kinds of each built-in
# card (BUILT_IN_CARDS and LOOK_FAMILY, server/project-config.ts). No kinds means any chart.
STATE_ROLES = ("start", "working", "waiting", "done", "refused", "uncertain", "ended")
CARDS = {
    "lifecycle": ("stateDiagram",),
    "handoff": ("sequenceDiagram",),
    "map": ("flowchart", "graph"),
    "plain": (),
}
CONFIG = "docs/state/nessa-docs.yaml"

_ID = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_NODE_ID = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,119}")
_FRONT = re.compile(r"\A﻿?---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)
_FENCE = re.compile(r"^\s*(```+|~~~+)\s*([\w-]*)(.*)")
# A fence attribute, a role tag and a card name as Nessa reads them (shared/markdown.ts,
# src/diagram.tsx, server/project-config.ts).
_ATTRIBUTE = re.compile(r"([A-Za-z][A-Za-z0-9_-]*)=(?:\"([^\"]*)\"|'([^']*)'|(\S+))")
_ROLE_LINE = re.compile(r"^\s*class\s+\S+\s+([A-Za-z]+)\s*;?\s*$")
_CLASS_DEF = re.compile(r"^\s*classDef\s+(\S+)")
_CARDS_KEY = re.compile(r"cards\s*:")
_CARDS_LINE = re.compile(r"cards:\s*(?:#.*)?")
_CARD_NAME = re.compile(r"( +)([a-z][a-z0-9-]*)\s*:(?:\s.*)?")
_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_CODE_LINE = re.compile(r"^\s*(?:[-*]\s+)?\*{0,2}Code:\*{0,2}\s*(.*)$")
_SPAN = re.compile(r"`([^`\n]+)`")
_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(.*)$")


class PageError(Exception):
    """The page cannot be read at all, so no other check runs."""


# A small YAML reader for front matter: block maps and lists, flow `{}` / `[]` with plain
# items, and scalars. Nessa reads YAML as data only; anything past this subset is refused, so
# no anchor, tag or multi-line text reaches the tool.


def _flow_parts(inner: str) -> list[str]:
    """The items of a flow `[...]` or `{...}`, split at each comma outside quotes."""
    parts, start, quote, escaped = [], 0, "", False
    for at, char in enumerate(inner):
        before = inner[start:at].strip()
        if escaped:
            escaped = False
        elif quote:
            if (char == "\\" and quote == '"') or char == "'" == quote == inner[at + 1 : at + 2]:
                escaped = True  # `\"` inside "...", `''` inside '...'
            elif char == quote:
                quote = ""
        elif char in "\"'" and (not before or before.endswith(":")):
            quote = char  # a quote opens a value only at its start, not in `it's`
        elif char == ",":
            parts.append(inner[start:at])
            start = at + 1
    return [*parts, inner[start:]]


def _scalar(text: str, line: int) -> object:
    text = text.strip()
    if text in ("null", "~", ""):
        return None
    if text in ("true", "false"):
        return text == "true"
    if text[0] in "&*!|>@`":
        raise PageError(f"front matter line {line}: cairnkit reads plain YAML only ({text[:20]})")
    if text[0] == '"':
        if not (len(text) >= 2 and text.endswith('"')):
            raise PageError(f"front matter line {line}: a quoted value must end on its line")
        body = text[1:-1]
        return re.sub(r'\\(["\\/])', r"\1", body).replace("\\n", "\n")
    if text[0] == "'":
        if not (len(text) >= 2 and text.endswith("'")):
            raise PageError(f"front matter line {line}: a quoted value must end on its line")
        return text[1:-1].replace("''", "'")
    if text[0] == "[":
        inner = text.removeprefix("[").removesuffix("]").strip()
        if not text.endswith("]"):
            raise PageError(f"front matter line {line}: a list in [] must end on its line")
        return [_scalar(part, line) for part in _flow_parts(inner)] if inner else []
    if text[0] == "{":
        inner = text.removeprefix("{").removesuffix("}").strip()
        if not text.endswith("}"):
            raise PageError(f"front matter line {line}: a map in {{}} must end on its line")
        found: dict[str, object] = {}
        for part in _flow_parts(inner) if inner else []:
            key, sep, value = part.partition(":")
            if not sep:
                raise PageError(f"front matter line {line}: {part.strip()!r} has no colon")
            found[key.strip()] = _scalar(value, line)
        return found
    if re.fullmatch(r"-?\d+", text):
        return int(text)
    plain = re.sub(r"\s+#.*$", "", text)
    if ": " in plain or plain.endswith(":"):
        raise PageError(f"front matter line {line}: put a value with a colon in quotes")
    return plain


def _lines(text: str) -> list[tuple[int, int, str]]:
    found = []
    for number, raw in enumerate(text.splitlines(), start=2):
        if "\t" in raw[: len(raw) - len(raw.lstrip())]:
            raise PageError(f"front matter line {number}: use spaces, not tabs, to indent")
        stripped = raw.strip()
        if stripped and not stripped.startswith("#"):
            found.append((number, len(raw) - len(raw.lstrip(" ")), stripped))
    return found


def _block(lines: list[tuple[int, int, str]], at: int, indent: int) -> tuple[object, int]:
    number, own, text = lines[at]
    if text.startswith("- ") or text == "-":
        items: list[object] = []
        while at < len(lines) and lines[at][1] == own and lines[at][2].startswith("-"):
            number, _, text = lines[at]
            rest = text[1:].strip()
            if not rest:
                if at + 1 < len(lines) and lines[at + 1][1] > own:
                    value, at = _block(lines, at + 1, lines[at + 1][1])
                    items.append(value)
                    continue
                items.append(None)
                at += 1
                continue
            if re.match(r"^[A-Za-z_][\w-]*:(\s|$)", rest):
                inner = [(number, own + 2, rest)]
                end = at + 1
                while end < len(lines) and lines[end][1] > own:
                    inner.append(lines[end])
                    end += 1
                value, _ = _block(inner, 0, own + 2)
                items.append(value)
                at = end
                continue
            items.append(_scalar(rest, number))
            at += 1
        return items, at
    found: dict[str, object] = {}
    while at < len(lines) and lines[at][1] == own:
        number, _, text = lines[at]
        match = re.match(r"^([A-Za-z_][\w-]*):(?:\s+(.*))?$", text)
        if not match:
            raise PageError(f"front matter line {number}: expected `name: value`")
        key, value = match.group(1), match.group(2)
        if key in found:
            raise PageError(f"front matter line {number}: {key} is given twice")
        at += 1
        if value is None or value.strip() == "":
            if at < len(lines) and lines[at][1] > own:
                found[key], at = _block(lines, at, lines[at][1])
            elif at < len(lines) and lines[at][1] == own and lines[at][2].startswith("- "):
                found[key], at = _block(lines, at, own)
            else:
                found[key] = None
        else:
            found[key] = _scalar(value, number)
    if at < len(lines) and lines[at][1] > own:
        raise PageError(f"front matter line {lines[at][0]}: the indent does not fit")
    return found, at


def front_matter(text: str) -> tuple[dict[str, object], str]:
    match = _FRONT.match(text)
    if not match:
        raise PageError("the page must start with front matter between two `---` lines")
    lines = _lines(match.group(1))
    if not lines:
        return {}, text[match.end() :]
    try:
        data, end = _block(lines, 0, lines[0][1])
    except RecursionError:
        raise PageError("the front matter nests too deep") from None
    if not isinstance(data, dict) or end != len(lines):
        raise PageError("the front matter must be one map of fields")
    return data, text[match.end() :]


@dataclass(frozen=True)
class Diagram:
    kind: str
    nodes: frozenset[str]
    edges: frozenset[tuple[str, str, str]]
    tags: frozenset[str] = frozenset()  # each NAME of `id:::NAME`, at a node id only


_SHAPES = (("(((", ")))"), ("[[", "]]"), ("[(", ")]"), ("((", "))"), ("{{", "}}"), ("@{", "}"))
_SHAPES += (("[", "]"), ("(", ")"), ("{", "}"), (">", "]"))
# A `-` or `.` belongs to a node id only before a word character, so `A-->B` and `C-.->D` end
# the id before the arrow.
_NODE_ID_RE = r"[A-Za-z0-9_](?:\w|[.-](?=\w))*"
_CLASS = r"(?::::([\w-]+))?"
_NODE = re.compile(rf"\s*({_NODE_ID_RE}){_CLASS}")
_ARROW = re.compile(r"\s*(<?(?:-{2,}|={2,}|-\.+-|~{3,})(?:>|x|o)?)\s*(?:\|([^|]*)\|)?\s*")
_TEXT_ARROW = re.compile(r"\s*(?:--|==|-\.)\s+(.+?)\s+(?:-->|==>|\.->|---|===|\.-)\s*")
# A keyword is a whole word: `end-state` and `class-a` are node ids.
_FLOW_SKIP = re.compile(
    r"(?:end|subgraph|direction|class|classDef|style|linkStyle|click)(?=\s|;|$)"
)
_STATE_SKIP = re.compile(r"(?:direction|class|classDef)(?=\s|;|$)")
_STATE_ID = rf"(\[\*\]|[\w.-]+?){_CLASS}"
_STATE_EDGE = re.compile(rf"^{_STATE_ID}\s*-->\s*{_STATE_ID}\s*(?::\s*(.*))?$")
_STATE_TAG = re.compile(r"^([\w.-]+?):::([\w-]+)\s*$")


def _flow_node(line: str, at: int, tags: set[str]) -> tuple[str | None, int]:
    match = _NODE.match(line, at)
    if not match:
        return None, at
    at = match.end()
    found = [match.group(2)]
    for opener, closer in _SHAPES:
        if line.startswith(opener, at):
            start = at + len(opener)
            text = re.compile(r'\s*"[^"]*"').match(line, start)  # a quoted label can hold `]`
            end = line.find(closer, text.end() if text else start)
            at = len(line) if end < 0 else end + len(closer)
            after = re.compile(_CLASS).match(line, at)
            at = after.end()  # type: ignore[union-attr]
            found.append(after.group(1))  # type: ignore[union-attr]
            break
    tags.update(tag for tag in found if tag)
    return match.group(1), at


def _flowchart(lines: list[str], tags: set[str]) -> tuple[set[str], set[tuple[str, str, str]]]:
    nodes: set[str] = set()
    edges: set[tuple[str, str, str]] = set()
    for line in lines:
        if group := re.match(rf"subgraph\s+({_NODE_ID_RE})", line):
            nodes.add(group.group(1))
        if _FLOW_SKIP.match(line) or line.startswith("%%"):
            continue
        at, before = 0, None
        while at < len(line):
            group: list[str] = []
            while True:
                name, at = _flow_node(line, at, tags)
                if name is None:
                    break
                group.append(name)
                amp = re.compile(r"\s*&\s*").match(line, at)
                if not amp:
                    break
                at = amp.end()
            if not group:
                break
            nodes.update(group)
            if before is not None:
                edges.update(
                    (a, b, label) for a in before[0] for b in group for label in [before[1]]
                )
            text = _TEXT_ARROW.match(line, at)
            arrow = text or _ARROW.match(line, at)
            if not arrow or arrow.end() == at:
                break
            label = (text.group(1) if text else (arrow.group(2) or "")).strip()
            before, at = (group, label), arrow.end()
    return nodes, edges


def _state(lines: list[str], tags: set[str]) -> tuple[set[str], set[tuple[str, str, str]]]:
    nodes: set[str] = set()
    edges: set[tuple[str, str, str]] = set()
    in_note = False
    for line in lines:
        if in_note:
            in_note = line != "end note"
            continue
        if re.match(r"note\b", line):
            in_note = ":" not in line  # a note with no colon goes on to `end note`
            continue
        if _STATE_SKIP.match(line) or line.startswith("%%") or line == "}":
            continue
        match = re.match(r"^state\s+(?:\"[^\"]*\"\s+as\s+)?([\w.-]+)", line)
        if match:
            nodes.add(match.group(1))
            continue
        match = _STATE_EDGE.match(line)
        if match:
            a, b = match.group(1), match.group(3)
            nodes.update(n for n in (a, b) if n != "[*]")
            edges.add((a, b, (match.group(5) or "").strip()))
            tags.update(tag for tag in (match.group(2), match.group(4)) if tag)
            continue
        match = _STATE_TAG.match(line)
        if match:
            nodes.add(match.group(1))
            tags.add(match.group(2))
            continue
        match = re.match(r"^([\w.-]+)\s*:", line)
        if match:
            nodes.add(match.group(1))
    return nodes, edges


def diagram(text: str) -> Diagram:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    lines = [line for line in lines if not line.startswith("%%")]
    if lines and lines[0] == "---" and "---" in lines[1:]:
        lines = lines[lines.index("---", 1) + 1 :]  # a config block: title, theme
    kind = lines[0].split()[0] if lines else ""
    tags: set[str] = set()
    if kind.startswith("stateDiagram"):
        nodes, edges = _state(lines[1:], tags)
    elif kind in ("flowchart", "graph"):
        nodes, edges = _flowchart(lines[1:], tags)
    else:
        nodes, edges = set(), set()
    return Diagram(kind, frozenset(nodes), frozenset(edges), frozenset(tags))


@dataclass(frozen=True)
class StoryPage:
    front: dict[str, object]
    body: str
    mermaid: tuple[str, ...]
    cards: tuple[str | None, ...]  # the card that each Mermaid block names, or None
    headings: tuple[str, ...]
    cited: tuple[str, ...]  # the code spans of each `Code:` line
    not_shown: tuple[tuple[str, str], ...]  # (code span, reason) under `Not shown`
    long_dashes: tuple[int, ...] = field(default=())  # line numbers
    scenarios: tuple[Scenario, ...] = ()

    @property
    def tokens(self) -> list[str]:
        steps = [step.source for scenario in self.scenarios for step in scenario.steps]
        return [*self.cited, *(token for token, _ in self.not_shown), *steps]


def _point_at_scenario(exc: PageError, name: str | None) -> PageError:
    """`_block` and `_scalar` say "front matter line". A scenario fence is not front matter."""
    who = f"scenario {name}" if name else "scenario"
    text = re.sub(
        r"front matter line (\d+)",
        lambda match: f"{who}, line {match.group(1)}",
        str(exc),
    )
    if text == str(exc) and not text.startswith("scenario"):
        text = f"{who}: {text}"
    return PageError(text)


def _content_lines(text: str, start: int) -> list[tuple[int, int, str]]:
    found = []
    for offset, raw in enumerate(text.splitlines()):
        number = start + offset
        if "\t" in raw[: len(raw) - len(raw.lstrip())]:
            raise PageError(f"scenario, line {number}: use spaces, not tabs, to indent")
        stripped = raw.strip()
        if stripped and not stripped.startswith("#"):
            found.append((number, len(raw) - len(raw.lstrip(" ")), stripped))
    return found


def _one_line(value: object, key: str, name: str | None, line: int) -> str:
    who = f"scenario {name}" if name else "scenario"
    if not isinstance(value, str) or not value.strip() or "\n" in value:
        raise PageError(f"{who}, line {line}: `{key}` must be one line of text")
    return value.strip()


def _scenario_fields(data: dict, name: str | None, line: int) -> Scenario:
    scenario_id = _one_line(data.get("id"), "id", name, line)
    title = _one_line(data.get("title"), "title", scenario_id, line)
    raw = data.get("steps")
    if not isinstance(raw, list) or not raw:
        raise PageError(f"scenario {scenario_id}, line {line}: `steps` must list one or more steps")
    steps = []
    for item in raw:
        if not isinstance(item, dict):
            raise PageError(f"scenario {scenario_id}, line {line}: a step must be a map")
        actor = item.get("actor")
        actor = _one_line(actor, "actor", scenario_id, line) if "actor" in item else None
        steps.append(
            Step(
                id=_one_line(item.get("id"), "id", scenario_id, line),
                title=_one_line(item.get("title"), "title", scenario_id, line),
                source=_one_line(item.get("source"), "source", scenario_id, line),
                text=_one_line(item.get("text"), "text", scenario_id, line),
                actor=actor,
            )
        )
    return Scenario(scenario_id, title, tuple(steps))


def _scenario(body: str, start: int) -> Scenario:
    try:
        lines = _content_lines(body, start)
    except PageError as exc:
        raise _point_at_scenario(exc, None) from None
    if not lines:
        raise PageError(f"scenario, line {start}: it needs id, title and steps")
    try:
        data, end = _block(lines, 0, lines[0][1])
    except PageError as exc:
        raise _point_at_scenario(exc, None) from None
    if not isinstance(data, dict) or end != len(lines):
        raise PageError(f"scenario, line {start}: it must be one map")
    raw_id = data.get("id")
    name = raw_id.strip() if isinstance(raw_id, str) and raw_id.strip() else None
    try:
        return _scenario_fields(data, name, lines[0][0])
    except PageError as exc:
        raise _point_at_scenario(exc, name) from None


def read_page(text: str) -> StoryPage:
    """Raises PageError when the front matter or a scenario fence cannot be read."""
    front, body = front_matter(text)
    body_line = text[: len(text) - len(body)].count("\n") + 1
    mermaid: list[str] = []
    cards: list[str | None] = []
    headings: list[str] = []
    cited: list[str] = []
    not_shown: list[tuple[str, str]] = []
    scenarios: list[Scenario] = []
    fence: str | None = None
    fence_lang, fence_card = "", None
    fence_at = 0
    block: list[str] = []
    in_not_shown: int | None = None
    for index, raw in enumerate(body.splitlines()):
        number = body_line + index
        opened = _FENCE.match(raw)
        if fence is not None:
            if opened and opened.group(1)[0] == fence[0] and len(opened.group(1)) >= len(fence):
                if fence_lang == "mermaid":
                    mermaid.append("\n".join(block))
                    cards.append(fence_card)
                elif fence_lang == "scenario":
                    scenarios.append(_scenario("\n".join(block), fence_at))
                fence, block = None, []
            else:
                block.append(raw)
            continue
        if opened:
            fence, fence_lang, block = opened.group(1), opened.group(2), []
            fence_card = _card(opened.group(3))
            fence_at = number + 1
            continue
        heading = _HEADING.match(raw)
        if heading:
            level, title = len(heading.group(1)), heading.group(2)
            headings.append(title)
            if in_not_shown is not None and level <= in_not_shown:
                in_not_shown = None
            if title.strip().rstrip(":").lower() == NOT_SHOWN:
                in_not_shown = level
            continue
        code = _CODE_LINE.match(raw)
        if code:
            cited += _SPAN.findall(code.group(1))
            continue
        item = _ITEM.match(raw)
        if in_not_shown is not None and item:
            spans = _SPAN.findall(item.group(1))
            reason = _SPAN.sub("", item.group(1))
            reason = re.sub(r"^[\s,:;.\-]+", "", reason).strip()
            not_shown += [(span, reason) for span in spans]
    dashes = tuple(
        number
        for number, line in enumerate(text.splitlines(), 1)
        if any(c in line for c in LONG_DASHES)
    )
    return StoryPage(
        front,
        body,
        tuple(mermaid),
        tuple(cards),
        tuple(headings),
        tuple(cited),
        tuple(not_shown),
        dashes,
        tuple(scenarios),
    )


def _source_problem(root: Path, value: object) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return "is not a path"
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or "\\" in value:
        return "must be a path inside the repo, with no `..`"
    if not (root / value).is_file():
        return "names no file in the repo"
    return None


def front_problems(front: dict[str, object], name: str, kind: str, root: Path) -> list[str]:
    found = [f"front matter: `{key}` is missing" for key in REQUIRED if key not in front]
    found += [
        f"front matter: `{key}` is not a Nessa field (Nessa reads {', '.join(REQUIRED + OPTIONAL)})"
        for key in front
        if key not in REQUIRED + OPTIONAL
    ]
    if "id" in front and front["id"] != name:
        if str(front["id"]) == name:
            found.append(f'front matter: `id` must be text; quote it: id: "{name}"')
        else:
            found.append(f"front matter: `id` must be `{name}`, the story's name")
    for key in ("title", "summary"):
        value = front.get(key)
        if key in front and not (isinstance(value, str) and value.strip()):
            found.append(f"front matter: `{key}` must be some words")
    if "kind" in front and front["kind"] != kind:
        found.append(f"front matter: `kind` must be `{kind}` for this subject")
    if "status" in front and front["status"] not in STATUSES:
        found.append(f"front matter: `status` must be one of {', '.join(STATUSES)}")
    parent = front.get("parent")
    if (
        "parent" in front
        and parent is not None
        and not (isinstance(parent, str) and _ID.fullmatch(parent))
    ):
        found.append("front matter: `parent` must be null or a page id in kebab-case")
    sources = front.get("sources")
    if "sources" in front:
        if not isinstance(sources, list):
            found.append("front matter: `sources` must be a list of repo paths (`[]` for none)")
        else:
            for value in sources:
                problem = _source_problem(root, value)
                if problem:
                    found.append(f"front matter: source {value!r} {problem}")
    links = front.get("diagramLinks")
    if "diagramLinks" in front and not isinstance(links, dict):
        found.append("front matter: `diagramLinks` must be a map of node ids to page ids ({})")
    elif isinstance(links, dict):
        for node, target in links.items():
            if not (isinstance(target, str) and _ID.fullmatch(target)):
                found.append(f"front matter: diagramLinks.{node} must name a page id")
    revision = front.get("sourceRevision")
    if "sourceRevision" in front and not (
        isinstance(revision, str) and re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", revision)
    ):
        found.append("front matter: `sourceRevision` must be a full commit id (or leave it out)")
    return found


def _detail_problems(details: object, charts: list[Diagram], headings: list[str]) -> list[str]:
    if details is None:
        return []
    if not isinstance(details, list):
        return ["front matter: `diagramDetails` must be a list of {diagram, node | edge, section}"]
    found = []
    for at, entry in enumerate(details):
        where = f"diagramDetails[{at}]"
        if not isinstance(entry, dict) or set(entry) - {"diagram", "node", "edge", "section"}:
            found.append(f"{where}: give only diagram, node or edge, and section")
            continue
        number = entry.get("diagram")
        if not isinstance(number, int) or not 0 <= number < len(charts):
            found.append(f"{where}: diagram {number!r} is not a Mermaid block of this page")
            continue
        chart = charts[number]
        if ("node" in entry) == ("edge" in entry):
            found.append(f"{where}: give a node or an edge, not both and not neither")
        elif "node" in entry:
            if entry["node"] not in chart.nodes:
                found.append(f"{where}: the diagram has no node {entry['node']!r}")
        else:
            edge = entry["edge"]
            if not isinstance(edge, dict) or set(edge) != {"from", "to", "label"}:
                found.append(f"{where}: an edge needs from, to and label")
            else:
                label = "" if edge["label"] is None else str(edge["label"]).strip()
                key = (str(edge["from"]), str(edge["to"]), label)
                if key not in chart.edges:
                    found.append(
                        f"{where}: the diagram has no edge {key[0]} --> {key[1]} "
                        f"with the label {key[2]!r}"
                    )
        section = entry.get("section")
        count = headings.count(section) if isinstance(section, str) else 0
        if count != 1:
            why = "twice or more" if count > 1 else "not at all"
            found.append(f"{where}: the heading {section!r} is in the page {why}")
    return found


def _card(info: str) -> str | None:
    """The card that a fence names, as Nessa reads it: the last `card=`, trimmed. Empty is no
    card."""
    card = ""
    for match in _ATTRIBUTE.finditer(info):
        if match.group(1) == "card":
            card = next(value for value in match.groups()[1:] if value is not None)
    return card.strip() or None


def project_cards(root: Path) -> frozenset[str] | None:
    """The card names one level under `cards:` in the project's Nessa config, read with a line
    scan. None when the scan cannot tell, such as for a flow-style map or a quoted key: then
    every card counts as known."""
    text = read_file(root, CONFIG)
    if text is None:
        return None if os.path.lexists(root / CONFIG) else frozenset()
    found: set[str] = set()
    inside, child = False, None
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line[0].isspace():
            if inside:
                break
            if _CARDS_KEY.match(line):
                if not _CARDS_LINE.fullmatch(line.rstrip()):
                    return None
                inside = True
            continue
        if not inside:
            continue
        indent = len(line) - len(line.lstrip())
        if "\t" in line[:indent]:
            return None
        child = indent if child is None else child
        if indent > child:
            continue  # a field of a card
        name = _CARD_NAME.fullmatch(line.rstrip())
        if indent < child or name is None:
            return None
        found.add(name.group(2))
    if not inside and re.search(r"\bcards\b", text):
        return None
    return frozenset(found)


def _card_problems(card: str | None, chart: Diagram, known: frozenset[str] | None) -> list[str]:
    # Nessa decodes HTML entities in a fence attribute, and a project card may give a built-in
    # name a new look, so the tool checks neither.
    if card is None or "&" in card or known is None or card in known:
        return []
    if card not in CARDS:
        return [
            f"the Mermaid block names card `{card}`, which Nessa does not know. Use lifecycle, "
            f"map or plain, or a card of {CONFIG}"
        ]
    if CARDS[card] and not chart.kind.startswith(CARDS[card]):
        fits = "lifecycle" if chart.kind.startswith("stateDiagram") else "map"
        return [
            f"card `{card}` is for a `{CARDS[card][0]}`, and this chart is a `{chart.kind}`. "
            f"Use `card={fits}`, or no card"
        ]
    return []


def role_notes(page: StoryPage) -> list[str]:
    """Each class that Nessa reads as a role tag but that is no state role and no classDef of
    its chart. Nessa draws it with no color and gives no warning, so this is a note and not a
    refusal."""
    found = []
    for text in page.mermaid:
        lines = text.splitlines()
        defined = {
            name
            for line in lines
            if (match := _CLASS_DEF.match(line))
            for name in match[1].split(",")
        }
        used = [match[1] for line in lines if (match := _ROLE_LINE.match(line))]
        used += sorted(tag for tag in diagram(text).tags if re.fullmatch(r"[A-Za-z]+", tag))
        found += [
            f"class `{name}` is no state role and no classDef of the chart, so Nessa gives it no "
            "color. A role is start, working, waiting, done, refused, uncertain or ended"
            for name in dict.fromkeys(used)
            if name not in STATE_ROLES and name not in defined
        ]
    return found


def check(
    page: StoryPage,
    *,
    name: str,
    kind: str,
    root: Path,
    known: object,
) -> list[str]:
    """Every problem of the page, apart from coverage. `known(token)` says whether a code span
    names something in the code."""
    found = front_problems(page.front, name, kind, root)
    if len(page.mermaid) != 1:
        found.append(f"the page has {len(page.mermaid)} Mermaid blocks; a story has exactly 1")
    charts = [diagram(text) for text in page.mermaid]
    want = "stateDiagram" if kind == "statechart" else ("flowchart", "graph")
    for chart in charts:
        if not chart.kind.startswith(want):
            first = "stateDiagram-v2" if kind == "statechart" else "flowchart TD"
            found.append(f"the Mermaid block must start with `{first}` for a {kind}")
    links = page.front.get("diagramLinks")
    if isinstance(links, dict) and charts:
        found += [
            f"front matter: diagramLinks names node {node!r}, which the diagram does not have"
            for node in links
            if node not in charts[0].nodes
        ]
    cards = project_cards(root) if any(page.cards) else frozenset()
    for card, chart in zip(page.cards, charts, strict=True):
        found += _card_problems(card, chart, cards)
    found += _detail_problems(page.front.get("diagramDetails"), charts, list(page.headings))
    found += [
        f"line {number}: a long dash; write two sentences, or use a comma or a colon"
        for number in page.long_dashes
    ]
    found += [
        f"`{token}` under Not shown has no reason; add one after it"
        for token, why in page.not_shown
        if not why
    ]
    if kind == "process":
        found += _process_problems(page)
    unknown = sorted({token for token in page.tokens if not known(token)})  # type: ignore[operator]
    found += [
        f"`{token}` names nothing that the tool finds in the code (a Python function or class, "
        "a status code, a schedule, a state, or a repo file)"
        for token in unknown
    ]
    return found


def _process_problems(page: StoryPage) -> list[str]:
    found = []
    if not page.scenarios:
        found.append("a process story needs one or more scenario fences")
    sources = page.front.get("sources")
    listed = (
        [item for item in sources if isinstance(item, str)] if isinstance(sources, list) else []
    )
    for value in listed:
        if "/" not in value:
            found.append(f"front matter: source {value!r} must name a file in a folder")
    known = set(listed)
    for scenario in page.scenarios:
        for step in scenario.steps:
            if step.source not in known:
                found.append(
                    f"scenario {scenario.id}, step {step.id}: source {step.source!r} "
                    "is not a sources entry"
                )
    return found


def valid_name(name: str) -> bool:
    return bool(_ID.fullmatch(name)) and len(name) <= 120 and _NODE_ID.fullmatch(name) is not None
