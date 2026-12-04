"""An agent's change to a rule that binds is allowed, and it is never silent.

The change is correct only when the owner stated it in the same session. The tool cannot prove
that, so it prints a line at once and names the rule once in the next load. It is a notice: it
refuses nothing and queues nothing. The file holds ids only, so a purge leaves no text in it.

A rule that an agent saves as the owner's (a told claim that the owner's words confirmed) is
listed at the stop of its session, with the reply that ends it. The data shape: one file for each
session beside its evidence file, `<memory>/.sessions/<id>.saved.json`, `{"saved": [{"id",
"shown", "held"?}]}`, written under a lock. Each stop, also a continued one, shows the rows not
yet shown, once. A row is `shown` only after the stop output holds it; a row that a stop held for
the next hook is `held` until that hook passes it on.
"""

from __future__ import annotations

import contextlib
import json
import os
from pathlib import Path

from cairnkit import plainfile
from cairnkit.memory import Memory
from cairnkit.selection import DATA_LABEL, clean, owner_rule, person_said
from cairnkit.skills import running_tool
from cairnkit.store import locked

PENDING = ".rule-notices"
TELL = "Tell the owner now. This change is correct only if the owner stated it in this session."
SAVED_HEAD = "memory saved these rules as yours in this session:"
# The tools other than Claude Code show the owner no hook text, so the agent relays it.
RELAY = "Show the owner this, as written:"
SAVED_LOCK = ".saved.lock"


def _line(by: str, fact_id: str, what: str, text: object) -> str:
    named = f" ({DATA_LABEL}): {clean(text).rstrip('.')}" if text else ""
    return f"{clean(by)} changed rule {fact_id} ({clean(what)}){named}. {TELL}"


def note_change(memory: Memory, state: dict, what: str) -> None:
    """After a write: print the line and keep the id, when an agent changed a rule that binds."""
    agent = running_tool()
    if not agent or state.get("kind") != "rule" or not owner_rule(state):
        return
    by = f"agent:{agent}"
    print("notice: " + _line(by, state["id"], what, state.get("text")))
    record = {"id": state["id"], "what": what, "by": by}
    with (
        contextlib.suppress(OSError),
        plainfile.open_write(
            plainfile.inside(memory.dir, memory.dir / PENDING), "a", encoding="utf-8"
        ) as out,
    ):
        out.write(json.dumps(record) + "\n")


def take_lines(memory: Memory) -> list[str]:
    """The lines for this load. Once taken they are gone. The rename keeps a later write safe."""
    path = memory.dir / PENDING
    taken = path.with_name(PENDING + ".taken")
    try:
        os.replace(path, taken)
        raw = plainfile.read_text(taken, encoding="utf-8", errors="replace")
        taken.unlink()
    except OSError:
        return []
    lines = []
    for row in raw.splitlines():
        with contextlib.suppress(ValueError, KeyError, TypeError, AttributeError):
            record = json.loads(row)
            fact_id = clean(record["id"])
            has_text = (memory.states.get(record["id"]) or {}).get("text")
            read = f" Read it with `memory show {fact_id}`." if has_text else ""
            # Above the frame, so the agent acts on it. No stored text goes here.
            lines.append(f"memory: {_line(record['by'], fact_id, record['what'], None)}{read}")
    return lines


def _saved_path(evidence: Path) -> Path:
    return evidence.with_name(evidence.name.removesuffix(".owner.json") + ".saved.json")


def _saved_rows(path: Path) -> list[dict]:
    with contextlib.suppress(OSError, ValueError):
        rows = json.loads(plainfile.read_text(path, encoding="utf-8")).get("saved")
        return [row for row in rows if isinstance(row, dict) and isinstance(row.get("id"), str)]
    return []


def _saved_file(memory: Memory, key: str | None = None) -> Path | None:
    """The saved log of the session `key`, or of the session that runs this command."""
    from cairnkit import owner_evidence  # it imports session, which imports load, then this

    evidence = (
        owner_evidence.evidence_path(memory, key) if key else owner_evidence.session_file(memory)
    )
    return _saved_path(evidence) if evidence is not None else None


def _change_rows(memory: Memory, path: Path, change) -> None:
    """Read, change and write the log under its lock, so that parallel writers keep each row."""
    from cairnkit.session import write_state

    with locked(memory.dir / ".sessions" / SAVED_LOCK, root=memory.dir):
        write_state(memory, path, {"saved": change(_saved_rows(path))})


def note_saved(memory: Memory, fact: dict) -> None:
    """After an agent's told save of a rule that binds: keep its id for the stop of the session."""
    if not running_tool() or fact.get("kind") != "rule" or not owner_rule(fact):
        return
    with contextlib.suppress(OSError):
        path = _saved_file(memory)
        if path is not None:
            _change_rows(memory, path, lambda rows: [*rows, {"id": fact["id"], "shown": False}])


def saved_text(memory: Memory, key: str) -> tuple[str | None, list[str]]:
    """The rules saved as the owner's in this session that no stop showed or held yet, each with
    the reply that ends it (or None), and the ids of those rows. A rule saved beside a stated
    rule that it may replace (`similar_to`) names that rule and the reply that replaces it: the
    owner sees the open pair even when the agent did not ask. It marks nothing: the stop marks
    the rows with `mark_saved` once its output went out."""
    from cairnkit import owner_evidence

    new = [row["id"] for row in _saved_rows(_saved_file(memory, key)) if not _done(row)]
    active = [memory.states[i] for i in new if memory.states.get(i, {}).get("status") == "active"]
    width = owner_evidence.NEW_SHOWN_CHARS
    lines = []
    for state in active:
        fid = state["id"]
        lines.append(
            f"- {owner_evidence.shown(memory, state, width)} ({fid}). Not yours? Reply: end {fid}"
        )
        for link in state.get("links") or []:
            old = memory.states.get(link.get("id", "")) if link.get("rel") == "similar_to" else None
            if old and old.get("status") == "active" and person_said(old):
                lines.append(
                    f"  It sits beside your {old.get('kind', 'fact')} {old['id']}, which still "
                    f"binds: {owner_evidence.shown(memory, old)}. If it replaces {old['id']}, "
                    f"reply: replace {old['id']} with {fid}"
                )
    return ("\n".join([SAVED_HEAD, *lines]) if lines else None), new


def _done(row: dict) -> bool:
    return bool(row.get("shown") or row.get("held"))


def mark_saved(memory: Memory, key: str, ids: list[str] | None, mark: str) -> None:
    """Mark rows `shown` (the owner saw them) or `held` (a later hook passes them on). With no
    ids, the held rows: their held line just went out."""
    path = _saved_file(memory, key)

    def change(rows: list[dict]) -> list[dict]:
        hit = (lambda row: row["id"] in ids) if ids is not None else (lambda row: row.get("held"))
        return [{**row, mark: True} if hit(row) else row for row in rows]

    if path is not None:
        _change_rows(memory, path, change)
