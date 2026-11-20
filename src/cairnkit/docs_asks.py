"""What a stop asks about the behavior stories, from the code's shape (`docs_stop` decides when).

A refresh is a saved story whose shape moved (Moved or Gap), in a file whose code this session
changed. A seed is the first subject that `memory docs story` lists as worth a story, with no
story, one of whose own fields or functions this session changed: at most one for each session.
A change counts only when it changes the code itself, not only its format, comments or
docstrings (`docs_stop.CodeChanges`).
"""

from __future__ import annotations

import contextlib
from dataclasses import dataclass

from cairnkit import cards
from cairnkit.docs_shape import Route, StateGroup
from cairnkit.docs_stop import SOURCE, STOP_BY, CodeChanges, close_cards, docs_of
from cairnkit.docs_story import (
    SHOWN,
    Current,
    Gap,
    Moved,
    Workspace,
    change_summary,
    read_story,
)
from cairnkit.docs_story_page import PageError, read_page
from cairnkit.docs_subjects import Subject, ranked, short_name
from cairnkit.memory import Memory
from cairnkit.selection import clean

SAID = 2  # changes in words in one ask; `memory docs story NAME` lists each one
NAMED = 3  # uncited names in one ask
OUT_OF_DATE = "Story out of date: "
NO_STORY = "No story yet: "
CARD_STATE = "backlog"


@dataclass(frozen=True)
class Refresh:
    name: str
    subject: Subject
    state: Moved | Gap
    title: str  # the story's own title, else the subject's


@dataclass(frozen=True)
class Seed:
    subject: Subject


Ask = Refresh | Seed


def run(
    memory: Memory, changes: CodeChanges, *, asked: set[str], seeded: bool, board: bool
) -> tuple[str | None, list[str], bool]:
    """The ask line (None in board mode, which posts cards), the subject keys asked, and whether
    a seed was asked. It also closes the cards of the stories that match the shape now."""
    ws = Workspace.open(memory.project, str(memory.dir))
    asks = find_asks(ws, changes, asked, seeded)
    close_matched(memory, ws)
    if board:
        for ask in asks:
            with contextlib.suppress(cards.CardBusy):
                post_card(memory, ask)
    line = None if board else ask_line(asks)
    return line, [ask.subject.key for ask in asks], any(isinstance(a, Seed) for a in asks)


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
        if isinstance(state, (Moved, Gap)) and changes.in_files(subject.sources):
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
    to one of these, so a new field of another model in the same file is no reason."""
    origin = subject.origin
    if isinstance(origin, StateGroup):
        found = [(f"{f.model}.{f.field}", f.source.path) for f in origin.fields]
        found += [(write.function, write.source.path) for write in origin.writes]
    else:
        name = origin.handler if isinstance(origin, Route) else origin.function
        found = [(name, origin.source.path)]
    if subject.reach:
        found += [(name, source.path) for name, source in subject.reach.functions]
    return found


def why(ask: Ask) -> str:
    """The shape change behind an ask, in plain words."""
    if isinstance(ask, Seed):
        return "this session changed its code, and no story tells it yet"
    parts = []
    if isinstance(ask.state, Moved):
        said, other = change_summary(ask.state)
        other += max(0, len(said) - SAID)
        parts += said[:SAID]
        if other:
            parts.append(f"{other} more change{'s' if other > 1 else ''}")
    gaps = [f"`{short_name(gap.name)}`" for gap in ask.state.gaps[:NAMED]]
    if gaps:
        parts.append("it does not cite " + ", ".join(gaps))
    return "; ".join(parts) or "its shape changed"


def ask_line(asks: list[Ask]) -> str | None:
    """One line for each ask. Each agent tool gets the same words."""
    lines = []
    for ask in asks:
        subject = ask.subject
        if isinstance(ask, Refresh):
            name = ask.name
            lines.append(
                f"This session's code changes moved the story `{name}` (subject `{subject.id}`, "
                f"{clean(ask.title)}): {clean(why(ask))}. Update it: run `memory docs story "
                f"{name}`, edit the file it names, then run `memory docs save {name}`."
            )
        else:
            lines.append(
                f"This session changed the code of `{subject.id}` ({clean(subject.title)}), which "
                "`memory docs story` ranks worth a story, and no story tells it. Write one: run "
                f"`memory docs story {subject.id}`, edit the file it names, then run "
                f"`memory docs save {subject.id}`."
            )
    return "\n".join(lines) or None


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
        title,
        CARD_STATE,
        by=STOP_BY,
        why=reason,
        source=SOURCE,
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
