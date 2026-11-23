"""An agent's change to a rule that binds is allowed, and it is never silent.

The change is correct only when the owner stated it in the same session. The tool cannot prove
that, so it prints a line at once and names the rule once in the next load. It is a notice: it
refuses nothing and queues nothing. The file holds ids only, so a purge leaves no text in it.

A rule that an agent saves as the owner's (a told claim that the owner's words confirmed) is
listed at the stop of its session, with the reply that ends it. The data shape: one file for each
session beside its evidence file, `<memory>/.sessions/<id>.saved.json`, `{"saved": [{"id",
"shown"}]}`. Each stop, also a continued one, shows the rows not yet shown, once.
"""

from __future__ import annotations

import contextlib
import json
import os
from pathlib import Path

from cairnkit import plainfile
from cairnkit.memory import Memory
from cairnkit.selection import DATA_LABEL, clean, owner_rule
from cairnkit.skills import running_tool

PENDING = ".rule-notices"
TELL = "Tell the owner now. This change is correct only if the owner stated it in this session."
SAVED_HEAD = "memory saved these rules as yours in this session:"
# The tools other than Claude Code show the owner no hook text, so the agent relays it.
RELAY = "Show the owner this, as written:"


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


def note_saved(memory: Memory, fact: dict) -> None:
    """After an agent's told save of a rule that binds: keep its id for the stop of the session."""
    from cairnkit import owner_evidence  # owner_evidence reads the session, which loads this
    from cairnkit.session import write_state

    if not running_tool() or fact.get("kind") != "rule" or not owner_rule(fact):
        return
    with contextlib.suppress(OSError):
        evidence = owner_evidence.session_file(memory)
        if evidence is not None:
            path = _saved_path(evidence)
            rows = [*_saved_rows(path), {"id": fact["id"], "shown": False}]
            write_state(memory, path, {"saved": rows})


def saved_text(memory: Memory, key: str) -> str | None:
    """The rules saved as the owner's in this session that no stop showed yet, each with the
    reply that ends it, or None. Once shown, a row is not shown again."""
    from cairnkit import owner_evidence
    from cairnkit.session import write_state

    path = _saved_path(owner_evidence.evidence_path(memory, key))
    rows = _saved_rows(path)
    new = [row["id"] for row in rows if not row.get("shown")]
    if not new:
        return None
    write_state(memory, path, {"saved": [{**row, "shown": True} for row in rows]})
    active = [memory.states[i] for i in new if memory.states.get(i, {}).get("status") == "active"]
    lines = [
        f"- {owner_evidence.shown(memory, state)} ({state['id']}). Not yours? "
        f"Reply: end {state['id']}"
        for state in active
    ]
    return "\n".join([SAVED_HEAD, *lines]) if lines else None
