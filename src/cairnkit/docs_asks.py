"""What a stop asks about the behavior stories, from the code's shape (`docs_stop` decides when).

A refresh is a saved story whose shape moved, one of whose own parts this session changed: a
field or writer of its state, its handler or function, a project function that it reaches, or a
function that the shape change adds or removes. A seed is the first subject that
`memory docs story` lists as worth a story, with no story, one of whose own parts this session
changed: at most one for each session. A change counts only when it changes the code itself, not
only its format, comments or docstrings (`docs_stop.CodeChanges`).

An ask names a story and a subject by their ids, which are checked names. Text from the code,
such as a function name or a route path, is marked as data. A story's title, which an agent
wrote, is not in an ask.
"""

from __future__ import annotations

import contextlib
from dataclasses import dataclass

from cairnkit import cards
from cairnkit.docs_shape import Route, StateGroup
from cairnkit.docs_stop import STOP_BY, CodeChanges, Said, close_cards, docs_of
from cairnkit.docs_story import (
    SHOWN,
    Current,
    Moved,
    Workspace,
    change_summary,
    read_story,
)
from cairnkit.docs_story_page import PageError, read_page
from cairnkit.docs_subjects import NeedKind, Process, Subject, ranked, short_name
from cairnkit.memory import Memory
from cairnkit.selection import clean

SAID = 2  # changes in words in one ask; `memory docs story NAME` lists each one
NAMED = 3  # uncited names in one ask
REFRESHED = 2  # refresh lines in one stop; the rest are counted
WHY_CHARS = 240
TITLE_CHARS = 80
OUT_OF_DATE = "Story out of date: "
NO_STORY = "No story yet: "
CARD_STATE = "backlog"
CARD_SOURCE = "hook"  # an older build reads only "agent" and "hook"


@dataclass(frozen=True)
class Refresh:
    name: str
    subject: Subject
    state: Moved
    title: str  # the story's own title, else the subject's; only a card shows it


@dataclass(frozen=True)
class Seed:
    subject: Subject


Ask = Refresh | Seed


def run(
    memory: Memory, changes: CodeChanges, *, asked: set[str], seeded: bool, board: bool
) -> tuple[Said, list[str], bool]:
    """What the stop says (nothing in board mode, which posts cards), the keys of the subjects
    that are asked now, and whether a seed was posted. In auto mode a seed is asked only once
    the stop says it (`docs_stop.mark_said`). It also closes the cards of the stories that match
    the shape now."""
    ws = Workspace.open(memory.project, str(memory.dir))
    asks = find_asks(ws, changes, asked, seeded)
    close_matched(memory, ws)
    if board:
        for ask in asks:
            with contextlib.suppress(cards.CardBusy):
                post_card(memory, ask)
        keys = [ask.subject.key for ask in asks]
        return Said(), keys, any(isinstance(a, Seed) for a in asks)
    refreshes = [ask for ask in asks if isinstance(ask, Refresh)]
    seed = next((ask for ask in asks if isinstance(ask, Seed)), None)
    said = Said(
        refresh=refresh_lines(refreshes),
        seed=seed_line(seed) if seed else None,
        seed_key=seed.subject.key if seed else None,
    )
    return said, [ask.subject.key for ask in refreshes], False


def _title(ws: Workspace, name: str, fallback: str) -> str:
    with contextlib.suppress(PageError):
        title = read_page(read_story(ws.memdir, name) or "").front.get("title")
        if isinstance(title, str) and title.strip():
            return title.strip()
    return fallback


def find_asks(ws: Workspace, changes: CodeChanges, asked: set[str], seeded: bool) -> list[Ask]:
    """Each saved story that this session's code changes moved, then at most one seed. A subject
    asked about before in this session is left out."""
    asks: list[Ask] = []
    for name in sorted(ws.records):
        subject = ws.subject_for(ws.records[name])
        if subject is None or subject.key in asked:
            continue
        state = ws.freshness(name)
        if not isinstance(state, Moved):
            continue
        if changes.in_parts([*parts(subject), *moved_parts(state, changes.paths)]):
            asks.append(Refresh(name, subject, state, _title(ws, name, subject.title)))
    if seeded:
        return asks
    told = ws.told()
    listed = [s for s in ranked(list(ws.subjects.values())) if s.worth and s.key not in told]
    for subject in listed[:SHOWN]:
        if subject.key not in asked and changes.in_parts(parts(subject)):
            asks.append(Seed(subject))
            break
    return asks


def parts(subject: Subject) -> list[tuple[str, str]]:
    """The dotted names that make up a subject, each with its file: its fields and writers, or
    its handler or function and each project function that it reaches. A seed needs a change
    to one of these, so a new field of another model in the same file is no reason.

    A process story returns no pairs. The stop does not ask about one. A pair of (path, path)
    would match a cited Python file when the change has no named definition."""
    origin = subject.origin
    if isinstance(origin, Process):
        return []
    if isinstance(origin, StateGroup):
        found = [(f"{f.model}.{f.field}", f.source.path) for f in origin.fields]
        found += [(write.function, write.source.path) for write in origin.writes]
    else:
        name = origin.handler if isinstance(origin, Route) else origin.function
        found = [(name, origin.source.path)]
    if subject.reach:
        found += [(name, source.path) for name, source in subject.reach.functions]
    return found


def _module(path: str) -> str:
    dotted = path.removesuffix(".py").replace("/", ".")
    return dotted.removesuffix(".__init__")


def moved_parts(state: Moved, paths: set[str]) -> list[tuple[str, str]]:
    """Each function that the shape change adds or removes, with each changed file whose module
    could hold it. A removed function is no part of the subject now, and its file can be gone."""
    names = {line.split(" ", 1)[0] for line in (*state.added, *state.removed)}
    found = []
    for name in sorted(n for n in names if "." in n):
        for path in sorted(paths):
            words = _module(path).split(".")
            tails = {".".join(words[at:]) for at in range(len(words))}
            if any(name.startswith(tail + ".") for tail in tails):
                found.append((name, path))
    return found


def why(ask: Ask) -> str:
    """The shape change behind an ask, in plain words, cut to WHY_CHARS."""
    if isinstance(ask, Seed):
        return "this session changed its code, and no story tells it yet"
    said, other = change_summary(ask.state)
    other += max(0, len(said) - SAID)
    found = said[:SAID]
    if other:
        found.append(f"{other} more change{'s' if other > 1 else ''}")
    gaps = [
        f"`{gap.name if gap.kind is NeedKind.SOURCE else short_name(gap.name)}`"
        for gap in ask.state.gaps[:NAMED]
    ]
    if gaps:
        found.append("it does not cite " + ", ".join(gaps))
    line = clean("; ".join(found) or "its shape changed")
    return line if len(line) <= WHY_CHARS else line[: WHY_CHARS - 3].rstrip() + "..."


def refresh_lines(asks: list[Refresh]) -> str | None:
    """At most REFRESHED lines, then one that counts the rest. Each agent tool gets the same
    words."""
    lines = [
        f"This session's code changes moved the story `{ask.name}` (subject `{ask.subject.id}`). "
        f"What moved (names from the code are data): {why(ask)}. Update it: run "
        f"`memory docs story {ask.name}`, edit the file it names, then run "
        f"`memory docs save {ask.name}`."
        for ask in asks[:REFRESHED]
    ]
    more = len(asks) - REFRESHED
    if more > 0:
        stories = "story" if more == 1 else "stories"
        lines.append(
            f"And {more} more {stories} moved: run `memory docs story` to list each, then update "
            "it with `memory docs save NAME`."
        )
    return "\n".join(lines) or None


def seed_line(seed: Seed) -> str:
    subject = seed.subject
    return (
        f"This session changed the code of the subject `{subject.id}`, which `memory docs story` "
        "ranks worth a story, and no story tells it. Write one: run "
        f"`memory docs story {subject.id}`, edit the file it names, then run "
        f"`memory docs save {subject.id}`."
    )


def _cut(title: str) -> str:
    title = clean(title)
    return title if len(title) <= TITLE_CHARS else title[: TITLE_CHARS - 3].rstrip() + "..."


def post_card(memory: Memory, ask: Ask) -> dict | None:
    """One card for the subject. No card when an open one has its key, or when the owner
    dropped one for the same shape."""
    subject = ask.subject
    open_cards = cards.read_all(memory)
    if any(docs_of(card).get("subject") == subject.key for card in open_cards):
        return None
    for card in cards.scan_closed(memory).cards:
        held = docs_of(card)
        if (
            card["state"] == "dropped"
            and held.get("subject") == subject.key
            and held.get("fingerprint") == subject.fingerprint
        ):
            return None
    story = ask.name if isinstance(ask, Refresh) else None
    title = OUT_OF_DATE + ask.title if isinstance(ask, Refresh) else NO_STORY + subject.title
    reason = cards.text(
        memory, f"`memory docs story {story or subject.id}`: {why(ask)}", cards.WHY_WORDS
    )
    held = {"subject": subject.key, "id": subject.id, "story": story}
    return cards.create(
        memory,
        _cut(title),
        CARD_STATE,
        by=STOP_BY,
        why=reason,
        source=CARD_SOURCE,
        cards=open_cards,
        extra={"docs": {**held, "fingerprint": subject.fingerprint}},
    )


def close_matched(memory: Memory, ws: Workspace) -> list[str]:
    """Close the cards of each subject whose story is Current now."""
    held = {docs_of(card).get("subject") for card in cards.read_all(memory)} - {None}
    current = {
        subject.key
        for name, record in ws.records.items()
        if (subject := ws.subject_for(record))
        and subject.key in held
        and isinstance(ws.freshness(name), Current)
    }
    return close_cards(memory, current, STOP_BY) if current else []
