"""The subjects of behavior stories: what one story is about, and the shape it must stay true to.

A subject is a route (a flow), or a state field group or a state function (a statechart). Its
items are canonical lines with no line number, made from the shape and from a bounded walk of
the project functions that it reaches. The fingerprint is a SHA-256 of those lines, so a line
move, a comment or a format change leaves it the same, and a new raise, call, write, save or
send moves it.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from dataclasses import dataclass, field, replace
from enum import StrEnum

from cairnkit.docs_pages_behavior import shortest
from cairnkit.docs_shape import (
    CodeIndex,
    Reach,
    Route,
    Schedule,
    Shape,
    Source,
    StateFunc,
    StateGroup,
    Verb,
    state_groups,
)

ID_LIMIT = 120  # Nessa's limit for a page id


class Kind(StrEnum):
    FLOW = "flow"
    STATECHART = "statechart"


class NeedKind(StrEnum):
    WRITE = "write site"
    OUTCOME = "outcome"
    SCHEDULE = "schedule"
    STATE = "state"


@dataclass(frozen=True)
class Need:
    """One thing in a subject's shape that its story must cite in a `Code:` line, or list
    under a `Not shown` heading with a reason."""

    kind: NeedKind
    name: str  # a full dotted name, a status code, a cron line, or a literal
    source: Source | None = field(default=None, compare=False)

    def met_by(self, token: str) -> bool:
        token = token.strip().removesuffix("()")
        if self.kind is NeedKind.OUTCOME:
            return token.removeprefix("HTTP ").strip() == self.name
        if self.kind is NeedKind.SCHEDULE:
            return token == self.name
        if self.name.startswith(("'", '"')):
            return token.strip("'\"") == self.name.strip("'\"")
        return token == self.name or self.name.endswith("." + token)


@dataclass(frozen=True)
class Subject:
    id: str
    kind: Kind
    title: str
    items: tuple[str, ...]  # sorted, unique; the fingerprint input
    needs: tuple[Need, ...]
    worth: bool  # the shape ranks it worth a story
    score: int
    origin: Route | StateGroup | StateFunc = field(compare=False)
    reach: Reach | None = field(default=None, compare=False)
    schedules: tuple[Schedule, ...] = field(default=(), compare=False)

    @property
    def fingerprint(self) -> str:
        return fingerprint(self.items)

    def gaps(self, tokens: list[str]) -> list[Need]:
        return [need for need in self.needs if not any(need.met_by(t) for t in tokens)]

    @property
    def sources(self) -> tuple[str, ...]:
        found = {self.origin.source.path} if hasattr(self.origin, "source") else set()
        if isinstance(self.origin, StateGroup):
            found |= {f.source.path for f in self.origin.fields}
            found |= {w.source.path for w in self.origin.writes}
        if self.reach:
            found |= {source.path for _, source in self.reach.functions}
        return tuple(sorted(found))


def fingerprint(items: tuple[str, ...] | list[str]) -> str:
    text = "".join(line + "\n" for line in sorted(set(items)))
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def kebab(text: str) -> str:
    words = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    found = re.sub(r"[^a-z0-9]+", "-", words.lower()).strip("-") or "subject"
    if len(found) > ID_LIMIT:
        tail = hashlib.sha256(found.encode()).hexdigest()[:8]
        found = found[: ID_LIMIT - 9].rstrip("-") + "-" + tail
    return found


def _writers(reach: Reach | None) -> list[tuple[str, Source]]:
    found: dict[str, Source] = {}
    for step in reach.steps if reach else ():
        if step.verb is Verb.WRITES:
            found.setdefault(step.function, step.source)
    return sorted(found.items())


def _route(route: Route, index: CodeIndex, shape: Shape) -> Subject:
    reach = index.reach(route.handler)
    path = route.path if route.mounted else "..." + route.path
    # A Vercel cron sends a GET to its path.
    schedules = tuple(
        item
        for item in shape
        if isinstance(item, Schedule)
        and route.mounted
        and route.method == "GET"
        and item.target == route.path
    )
    items = [f"route {route.method} {path}"]
    items += [f"before {name}" for name in route.before]
    items += ["before unknown"] if route.before_unknown else []
    items += [f"outcome {code}" for code in route.outcomes]
    items += [f"schedule {item.when}" for item in schedules]
    items += [step.text for step in reach.steps]
    items += [f"reach stopped at {len(reach.functions)} functions"] if reach.cut else []
    writers = _writers(reach)
    needs = [Need(NeedKind.OUTCOME, str(code), route.source) for code in route.outcomes]
    needs += [Need(NeedKind.WRITE, name, at) for name, at in writers]
    needs += [Need(NeedKind.SCHEDULE, item.when, item.source) for item in schedules]
    return Subject(
        id=kebab(f"{route.method} {route.path}"),
        kind=Kind.FLOW,
        title=f"{route.method} {path}",
        items=tuple(sorted(set(items))),
        needs=tuple(needs),
        worth=len(route.outcomes) >= 4 or len(writers) >= 2,
        score=len(route.outcomes) + 3 * len(writers),
        origin=route,
        reach=reach,
        schedules=schedules,
    )


def _group(group: StateGroup, model: str) -> Subject:
    items = [
        f"field {f.model}.{f.field} {f.kind} {' '.join(f.values)}".rstrip() for f in group.fields
    ]
    writers: dict[str, Source] = {}
    for write in group.writes:
        fields_ = ", ".join(f"{name}={value}" for name, value in write.fields)
        items.append(f"{write.function} writes {write.model}({fields_})")
        writers.setdefault(write.function, write.source)
    return Subject(
        id=kebab(f"{model} {group.fields[0].field}"),
        kind=Kind.STATECHART,
        title=f"{model}.{group.name}",
        items=tuple(sorted(set(items))),
        needs=tuple(Need(NeedKind.WRITE, name, at) for name, at in sorted(writers.items())),
        worth=len(writers) >= 3,
        score=10 * len(writers),
        origin=group,
    )


def _state_func(func: StateFunc, index: CodeIndex, short: str) -> Subject:
    reach = index.reach(func.function)
    items = [f"{func.function} returns {name}" for name in func.returns]
    items += [step.text for step in reach.steps]
    items += [f"reach stopped at {len(reach.functions)} functions"] if reach.cut else []
    needs = [Need(NeedKind.STATE, name, func.source) for name in func.returns]
    needs += [Need(NeedKind.WRITE, name, at) for name, at in _writers(reach)]
    return Subject(
        id=kebab(short),
        kind=Kind.STATECHART,
        title=f"{short}()",
        items=tuple(sorted(set(items))),
        needs=tuple(needs),
        worth=True,
        score=5 * len(func.returns),
        origin=func,
        reach=reach,
    )


def _longer(subject: Subject) -> str:
    """The id of a subject whose short id another subject has too."""
    origin = subject.origin
    if isinstance(origin, Route):
        return kebab(f"{origin.method} {origin.path} {origin.handler.rsplit('.', 1)[-1]}")
    if isinstance(origin, StateGroup):
        return kebab(f"{origin.model} {origin.fields[0].field}")
    return kebab(origin.function)


def subjects(shape: Shape, index: CodeIndex) -> list[Subject]:
    """Each subject of the shape, with an id that stays the same while the subject does."""
    groups = state_groups(shape)
    models = shortest({group.model for group in groups}, 1)
    funcs = [item for item in shape if isinstance(item, StateFunc)]
    short = shortest({func.function for func in funcs}, 2)
    routes = sorted(
        {item for item in shape if isinstance(item, Route)},
        key=lambda r: (r.path, r.method, r.handler, r.mounted),
    )
    found = [_route(route, index, shape) for route in routes]
    found += [_group(group, models[group.model]) for group in groups if group.writes]
    found += [_state_func(func, index, short[func.function]) for func in funcs]
    counts = Counter(subject.id for subject in found)
    renamed = [
        subject if counts[subject.id] == 1 else _with_id(subject, _longer(subject))
        for subject in found
    ]
    taken: Counter[str] = Counter()
    unique = []
    for subject in renamed:
        taken[subject.id] += 1
        if taken[subject.id] > 1:
            subject = _with_id(subject, f"{subject.id}-{taken[subject.id]}")
        unique.append(subject)
    return unique


def _with_id(subject: Subject, new: str) -> Subject:
    return replace(subject, id=new)


def short_name(name: str) -> str:
    """A dotted name as a story cites it: `host_email.ask` for `events.host_email.ask`."""
    return ".".join(name.split(".")[-2:])


def ranked(found: list[Subject]) -> list[Subject]:
    return sorted(found, key=lambda s: (not s.worth, -s.score, s.id))
