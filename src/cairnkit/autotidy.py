"""`memory tidy --auto`: retire the clear mechanical cases, with no person.

A retire is a status change, never a delete. Each one is a change record
(writer `auto-tidy`) and one line in `<memory>/auto-tidy.log`. The line holds
the command that undoes it. The session-start hook calls `retire`. So do the
personal pre-push and post-merge git hooks. A git event does not count as a
session start.

What it retires:

- `duplicate`: two active facts of the same kind and scope whose text is the same byte for byte,
  apart from whitespace and a final `.`, `,`, `;` or `:`. The older one is superseded by the
  newest. Any other difference, a case or a plural too, can make a different fact, so that pair
  goes to the agent task and both stay.
- `ended`: a short-term fact that is past its end date, or whose branch is merged, or
  gone after a record said that it existed. With no such record, merged is unknown and
  the fact stays.
- `file-gone`: a short-term fact whose `source` is `file:PATH`, when PATH
  is in no checkout of the project.

What it never touches: rules, pinned facts, and a fact that a person set back
to active. Age ends no fact: nothing here reads how old a long-term fact is.
"""

from __future__ import annotations

import contextlib
import functools
import hashlib
import json
import math
import os
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from cairnkit import deadline, not_landed, plainfile
from cairnkit.clock import now, parse_time, stamp
from cairnkit.hygiene import source_paths
from cairnkit.memory import Memory
from cairnkit.paths import (
    UNKNOWN,
    UNSURE,
    BranchReader,
    branch_reader,
    merged_checker,
    newest_branches,
    not_sure,
)
from cairnkit.schema import validate_record
from cairnkit.selection import clean, clean_path, person_said
from cairnkit.similar import repeat_key
from cairnkit.skills import cache_dir
from cairnkit.state import effective_status
from cairnkit.store import append_records, locked, write_lock

WRITER = "auto-tidy"
LOG_NAME = "auto-tidy.log"
LOCK_NAME = ".auto-tidy.lock"
STATE_NAME = ".auto-tidy-state.json"
ROUND = "tidy_round"  # in the state file, while a round is open
WINDOW_SESSIONS = 3
WINDOW_DAYS = 7
SNIPPET = 70


@dataclass
class Retirement:
    id: str
    case: str
    status: str
    reason: str
    text: str = ""
    superseded_by: str | None = None

    @property
    def cid(self) -> str:
        """The same for the same retire, so two sessions write it once."""
        key = "|".join([self.id, self.status, self.reason, self.superseded_by or ""])
        return hashlib.sha1(key.encode()).hexdigest()[:12]

    def record(self, at: str) -> dict:
        rec = {
            "type": "change",
            "id": self.id,
            "at": at,
            "status": self.status,
            "reason": self.reason,
            "writer": WRITER,
            "cid": self.cid,
            "case": self.case,
        }
        if self.superseded_by:
            rec["superseded_by"] = self.superseded_by
        return rec

    def undo(self) -> str:
        step = f'memory change {self.id} --status active --reason "Kept on purpose."'
        if self.case == "ended":
            step += f" && memory keep {self.id}"
        return step


def _protected(state: dict) -> bool:
    """A rule, a pinned fact, or a fact that a person set back to active."""
    if state.get("kind") == "rule" or state.get("pinned"):
        return True
    # A mask hides what differs, so two masked facts can read the same and not be the same.
    if "[secret: " in f"{state.get('text')} {state.get('source')}":
        return True
    return any(change.get("status") == "active" for change in state["history"])


def outranks(old: dict, new: dict) -> bool:
    """True when `new` must not retire `old`: a person said `old`, and `new` is not their word."""
    return person_said(old) and not person_said(new)


def _file_gone(memory: Memory, state: dict, more: list[Path] | None = None) -> str | None:
    source = str(state.get("source", ""))
    rels = [PurePosixPath(path) for path in source_paths(source)]
    if not rels or any(not r.parts or r.is_absolute() or ".." in r.parts for r in rels):
        return None
    folders = [*memory.project.checkouts, *(more or [])]
    if any(os.path.exists(checkout / r) for checkout in folders for r in rels):
        return None
    return source


@dataclass
class Round:
    """One pass over the notes. It takes several runs when the time for git is short.

    `_resume` adds what the last run left open.
    """

    start: str = ""  # the next run starts at this note
    seen: set[str] = field(default_factory=set)  # the notes whose branch was checked
    whole: bool = False  # each note was checked, in this run or in an earlier one
    skipped: int = 0  # the notes that this run could not check
    changed: int = 0  # the notes that were not as this run had read them, at the time of the write


def recheck(memory: Memory, read: BranchReader) -> Callable[..., bool]:
    """For a write that now has its lock: does what this run decided about these notes still hold?

    The run decides without the lock, because the questions about history can take long. So this
    reads the notes again, and each note must be as it was. For a past date that is enough. Else its
    end branch must still stand (`BranchReader.recheck`), or with `source` its file must still be
    gone. With `main`, the main lines must be as they were. A commit after this is not seen."""
    before = memory.states
    memory.reload()
    ask = functools.cache(read.recheck)

    def holds(*ids: str, source: bool = False, main: bool = False) -> bool:
        if main and not ask()[0](None):
            return False
        for state in map(memory.states.get, ids):
            if state is None or state != before.get(state["id"]):
                return False
            if source:
                listed = ask()[1]()
                if not listed or not _file_gone(memory, state, listed.folders):
                    return False
            elif effective_status(state, now())[0] == "active":  # else its date is past
                branch = _end_branch(state)
                if branch and not ask()[0](branch):
                    return False
        return True

    return holds


def find(
    memory: Memory, turn: Round | None = None, read: BranchReader | None = None
) -> list[Retirement]:
    """The clear cases. Each check of a branch can use up the time, so a cut run moves `turn` to
    the place where the next one starts. `turn.whole` says whether the round came to its end.

    When git gives no sure answer about a branch, no note ends for it. A date still ends a note.

    Equal notes stand together in the walk. A run settles them only when it checked all of them.
    When git did not list the checkouts, a file that is not here can be in another one. Then no
    note ends for it, and the round is not whole.
    """
    turn = turn or Round()
    moment = now()
    read = read or branch_reader(memory.project.root)
    is_merged = merged_checker(memory.project.root, read)
    candidates = [
        s
        for s in sorted(memory.states.values(), key=lambda s: s["id"])
        if s.get("status") == "active" and not _protected(s)
    ]
    groups: dict[object, list[dict]] = {}
    for state in candidates:
        words = repeat_key(str(state.get("text", "")))
        key = (state.get("kind"), state["scope"], state.get("until_branch_merged"), words)
        groups.setdefault(key if words else state["id"], []).append(state)
    place = {state["id"]: same[0]["id"] for same in groups.values() for state in same}

    found: list[Retirement] = []
    taken: set[str] = set()
    unsure: list[str] = []  # git gave no sure answer about the branch
    hidden: list[str] = []  # the file can be in a checkout that git did not list
    with not_landed.kept(cache_dir() / not_landed.FOLDER, memory.project.common_dir):
        # False sorts first, so the notes before the start come last.
        for state in sorted(
            candidates, key=lambda s: (place[s["id"]] < turn.start, place[s["id"]], s["id"])
        ):
            computed, why = effective_status(state, moment, is_merged)
            gone = _file_gone(memory, state) if state["scope"] == "short" else None
            text = " ".join(str(state.get("text", "")).split())[:SNIPPET]
            if computed == "expired":
                found.append(Retirement(state["id"], "ended", "expired", why or "Ended.", text))
                taken.add(state["id"])
            elif gone and memory.project.unlisted:
                hidden.append(state["id"])
            elif gone:
                reason = f"Source {gone} is in no checkout."
                found.append(Retirement(state["id"], "file-gone", "expired", reason, text))
                taken.add(state["id"])
            if computed != "expired" and end_unsure(state, read):
                unsure.append(state["id"])

    asked = {state["id"] for state in candidates if _end_branch(state)}
    turn.seen |= asked.difference(unsure)
    turn.whole = asked <= turn.seen and not hidden
    turn.skipped = len({*unsure, *hidden} - taken)
    if not asked <= turn.seen:
        places = list(dict.fromkeys(place[fact_id] for fact_id in unsure))
        # A note that git cannot answer in time must not stop each run at the same place.
        turn.start = places[len(places) > 1 and places[0] == turn.start]

    unchecked = {place[fact_id] for fact_id in [*unsure, *hidden]}
    for same in groups.values():
        if same[0]["id"] in unchecked:
            continue
        ordered = sorted(
            (s for s in same if s["id"] not in taken),
            key=lambda s: (s.get("learned_at", ""), s["id"]),
        )
        for old in ordered[:-1]:
            newest = ordered[-1]
            if outranks(old, newest):
                continue  # a person said it; the pair goes to the agent task
            text = " ".join(str(old.get("text", "")).split())[:SNIPPET]
            reason = f"Exact repeat of {newest['id']}."
            found.append(
                Retirement(old["id"], "duplicate", "superseded", reason, text, newest["id"])
            )
    return sorted(found, key=lambda r: r.id)


def write_log(memory: Memory, found: list[Retirement], at: str) -> None:
    """Add one line per retire. A line that is already there (same cid) is not added again.

    The log holds no fact text, so `memory purge` of a fact leaves nothing behind in it.
    """
    path = memory.dir / LOG_NAME
    with contextlib.suppress(OSError):
        old = plainfile.read_text(path, encoding="utf-8") if path.exists() else ""
        with plainfile.open_write(plainfile.inside(memory.dir, path), "a", encoding="utf-8") as log:
            for item in found:
                if f"cid {item.cid}" in old:
                    continue
                log.write(
                    f"{at} retired {item.id} [{item.case}] {item.reason} "
                    f"cid {item.cid} Undo: {item.undo()}\n"
                )


def _end_branch(state: dict) -> str | None:
    """The end branch of a short-term fact that is still active."""
    if state.get("status") != "active" or state.get("scope") != "short":
        return None
    return state.get("until_branch_merged")


def end_unsure(state: dict, read) -> bool:
    """True when git gave no sure answer about the end branch, so the note stays for now."""
    branch = _end_branch(state)
    return bool(branch) and read(branch, state.get("branch_tip")) == UNSURE


def record_branch_tips(memory: Memory) -> None:
    """Record the tip of each end branch with no record, so that its later absence means it ended.

    This covers a branch that came after the note, and a fact from before the record existed.
    It changes no status. The first tip is enough. The caller has the lock of the tidy.
    """
    at = stamp(now())
    records = []
    missing = [
        state
        for state in sorted(memory.states.values(), key=lambda s: s["id"])
        if _end_branch(state) and "branch_tip" not in state
    ]
    # One question for all notes. A branch that is not here gets no record, so each run looks again.
    seen = newest_branches(memory.project.root) if missing else None
    for state in missing:
        tip = seen.tip(state["until_branch_merged"]) if seen else None
        if tip:
            records.append(
                {
                    "type": "change",
                    "id": state["id"],
                    "at": at,
                    "branch_tip": tip,
                    # The tool of 0.3.1 refuses a change with none of its own fields. This is one.
                    "add_links": [],
                    "writer": WRITER,
                    "cid": hashlib.sha1(f"{state['id']}|{tip}".encode()).hexdigest()[:12],
                }
            )
    if records:
        append_records(memory.writer_file(WRITER), records, root=memory.dir)
        memory.reload()


def unknown_branches(memory: Memory) -> list[tuple[str, str]]:
    """(fact id, branch) for each active note whose branch git cannot read here."""
    read = branch_reader(memory.project.root)
    found = []
    for state in sorted(memory.states.values(), key=lambda s: s["id"]):
        branch = _end_branch(state)
        if branch and read(branch, state.get("branch_tip")) == UNKNOWN:
            found.append((state["id"], branch))
    return found


def print_unknown(memory: Memory) -> None:
    found = unknown_branches(memory)
    if not found:
        return
    print(
        f"Kept {len(found)} short-term fact(s). Merged is unknown: the branch is in no ref here, "
        "and nothing here shows that its work landed."
    )
    for fact_id, branch in found:
        print(clean(f"- {fact_id} until {branch}"))
    print('To end one that is over: memory change ID --status expired --reason "..."')


def retire(
    memory: Memory, dry_run: bool = False, *, timed: bool = False, turn: Round | None = None
) -> list[Retirement]:
    """Retire the clear cases. Write the change records and the log. Return what was retired.

    A lock keeps two sessions apart. The second one reads the memory again inside
    the lock, so it finds nothing left to retire. Other writers do not wait for the long checks:
    they have a lock of their own, and this run takes it at the end (`recheck`). For `timed`, see
    `_save_round`.
    """
    turn = turn or Round()
    if dry_run:
        return find(memory, turn)
    with locked(memory.dir / LOCK_NAME, root=memory.dir):
        memory.reload()
        record_branch_tips(memory)
        _resume(memory, turn)
        read = branch_reader(memory.project.root)
        # The rest of the time is for the check before the write. Else a cut run ends no note.
        left = deadline.left()
        with deadline.within(None if left == math.inf else left * 0.75):
            found = find(memory, turn, read)
        if found:
            with write_lock(memory.dir):
                found = _still_true(memory, read, turn, found)
                _write(memory, found)
        _save_round(memory, turn, timed)
    if found:
        memory.reload()
    return found


def _still_true(
    memory: Memory, read: BranchReader, turn: Round, found: list[Retirement]
) -> list[Retirement]:
    """The cases that still hold, with the write lock held. The next run checks the others."""
    holds = recheck(memory, read)
    kept = [
        item
        for item in found
        if holds(*filter(None, (item.id, item.superseded_by)), source=item.case == "file-gone")
    ]
    turn.changed = len(found) - len(kept)
    turn.seen -= {item.id for item in found if item not in kept}
    turn.whole = turn.whole and not turn.changed
    return kept


def _write(memory: Memory, found: list[Retirement]) -> None:
    at = stamp(now())
    records = [item.record(at) for item in found]
    for rec in records:
        if problems := validate_record(rec):
            raise ValueError(f"{rec['id']}: {'; '.join(problems)}")
    if records:
        append_records(memory.writer_file(WRITER), records, root=memory.dir)
        write_log(memory, found, at)


def report(memory: Memory, *, timed: bool = False) -> list[Retirement]:
    """Say what `retire` would do. Log it once per distinct report. Change no status."""
    turn = Round()
    # The same lock as in `retire`, so no other run moves the round between the read and the save.
    with locked(memory.dir / LOCK_NAME, root=memory.dir):
        memory.reload()
        record_branch_tips(memory)
        _resume(memory, turn)
        found = find(memory, turn)
        _save_round(memory, turn, timed)
    if not found:
        return found
    line = f"would retire {len(found)}: {', '.join(item.id for item in found)}"
    path = memory.dir / LOG_NAME
    with contextlib.suppress(OSError), locked(memory.dir / LOCK_NAME, root=memory.dir):
        old = plainfile.read_text(path, encoding="utf-8").splitlines() if path.exists() else []
        last = next((ln.split(" ", 1)[1] for ln in reversed(old) if " would retire " in ln), "")
        if last != line:
            with plainfile.open_write(
                plainfile.inside(memory.dir, path), "a", encoding="utf-8"
            ) as log:
                log.write(f"{stamp(now())} {line}\n")
    return found


# --- "auto" mode: report first, then turn on by itself unless a retire was undone ---


def undone(memory: Memory) -> list[dict]:
    """Retires by auto-tidy that a person or an agent later set back to active."""
    out = []
    for state in memory.states.values():
        history = state.get("history", [])
        for i, change in enumerate(history):
            if change.get("writer") != WRITER or change.get("status") not in (
                "superseded",
                "expired",
            ):
                continue
            later = next((c for c in history[i + 1 :] if c.get("status") == "active"), None)
            if later:
                out.append(
                    {
                        "id": state["id"],
                        "text": " ".join(str(state.get("text", "")).split())[:SNIPPET],
                        "case": change.get("case", "unknown"),
                        "reason": change.get("reason", ""),
                        "undone_at": later.get("at", ""),
                    }
                )
    return sorted(out, key=lambda u: (u["undone_at"], u["id"]))


def _state(memory: Memory) -> dict:
    try:
        data = json.loads(plainfile.read_text(memory.dir / STATE_NAME, encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(memory: Memory, data: dict) -> None:
    with contextlib.suppress(OSError):
        path = plainfile.inside(memory.dir, memory.dir / STATE_NAME)
        plainfile.write_text(path, json.dumps(data, sort_keys=True), encoding="utf-8")


def _resume(memory: Memory, turn: Round) -> None:
    """Go on with the round that the last run left open, when there is one that can be read."""
    data = _state(memory).get(ROUND)
    start, seen = (data.get("start"), data.get("seen")) if isinstance(data, dict) else ("", [])
    turn.start = start if isinstance(start, str) else ""
    turn.seen = (
        {item for item in seen if isinstance(item, str)} if isinstance(seen, list) else set()
    )


def _save_round(memory: Memory, turn: Round, timed: bool) -> None:
    """Keep an open round for the next run, and take a whole one out of the state.

    With `timed`, record the time in the same write: of a whole tidy, or of one that was cut. The
    caller holds the lock since it read the round.
    """
    old = _state(memory)
    data = {key: value for key, value in old.items() if key != ROUND}
    if not turn.whole:
        data[ROUND] = {"start": turn.start, "seen": sorted(turn.seen)}
    if timed:
        data["last_tidy_at" if turn.whole else "tidy_cut_at"] = stamp(now())
    if data != old:
        _save(memory, data)


def open_undos(memory: Memory) -> list[dict]:
    """The undone retires that nobody has released yet (see `release`)."""
    released = _state(memory).get("released_at")
    return [
        u
        for u in undone(memory)
        if not released or parse_time(u["undone_at"]) > parse_time(released)
    ]


@dataclass
class Decision:
    mode: str  # "on" or "report"
    notes: list[str] = field(default_factory=list)  # always shown: it turned on, or it is held
    status: str = ""  # shown with a report: how long until it turns on


def decide(memory: Memory, *, count_session: bool = True) -> Decision:
    """Count this session start and say whether the hook retires or only reports.

    It turns on after WINDOW_SESSIONS session starts and WINDOW_DAYS days, and
    only while no retire is undone. An undo returns it to report only.

    A git push or merge passes `count_session=False`. That reads the same gate.
    It does not add a session, and it does not write the state file.
    """
    moment = now()
    with locked(memory.dir / LOCK_NAME, root=memory.dir):
        data = _state(memory)
        if count_session:
            data.setdefault("started_at", stamp(moment))
            data["sessions"] = int(data.get("sessions", 0)) + 1
        elif not data.get("started_at"):
            return Decision("report")
        days = (moment - parse_time(data["started_at"])).total_seconds() / 86400
        sessions = int(data.get("sessions", 0))
        notes = []
        status = ""
        if open_undos(memory):
            if count_session:
                data["on"] = False
            notes.append(
                "held report only: a retire was undone, so an agent task in "
                "proposals/tidy-followups.md says which rule to review"
            )
            mode = "report"
        elif data.get("on") or (sessions >= WINDOW_SESSIONS and days >= WINDOW_DAYS):
            mode = "on"
            if count_session and not data.get("on"):
                data["on"] = True
                notes.append(
                    f"turned itself on after {sessions} session starts and {int(days)} "
                    "days with no retire undone"
                )
        else:
            mode = "report"
            left_sessions = max(WINDOW_SESSIONS - sessions, 0)
            left_days = max(math.ceil(WINDOW_DAYS - days), 0)
            status = (
                f"report only; it turns itself on after {left_sessions} more session start(s) "
                f"and {left_days} more day(s) if no retire is undone"
            )
        if count_session:
            _save(memory, data)
    return Decision(mode, notes, status)


def release(memory: Memory) -> None:
    """After a review: forget the undos and start a new window."""
    moment = stamp(now())
    with locked(memory.dir / LOCK_NAME, root=memory.dir):
        _save(
            memory,
            {"started_at": moment, "sessions": 0, "on": False, "released_at": moment},
        )


def periodic_due(memory: Memory) -> bool:
    """True when the tidy state is older than a day, so a long session still tidies.

    A tidy that ran out of time goes on here, but only an hour after the last try, so that not
    each turn end pays for it.
    """
    data = _state(memory)
    age = _age_days(data, memory)
    with contextlib.suppress(ValueError, TypeError, KeyError):
        if 0 <= (now() - parse_time(data["tidy_cut_at"])).total_seconds() < 3600:
            return False
    return age is not None and age >= 1


def _age_days(data: dict, memory: Memory) -> float | None:
    mark = data.get("last_tidy_at") or data.get("started_at")
    if isinstance(mark, str) and mark:
        try:
            return (now() - parse_time(mark)).total_seconds() / 86400
        except (ValueError, TypeError):
            return None
    if "tidy_cut_at" in data:  # no tidy was ever whole, and each cut one renews the file's time
        return math.inf
    path = memory.dir / STATE_NAME
    if not path.exists():
        return None
    return (now().timestamp() - path.stat().st_mtime) / 86400


def run_auto(memory: Memory, dry_run: bool) -> int:
    turn = Round()
    found = retire(memory, dry_run, turn=turn)
    print_unknown(memory)
    if turn.skipped:
        print(not_sure("this command", f"{turn.skipped} note(s) were not checked."))
    if turn.changed:
        print(
            f"{turn.changed} note(s) stay for now: a note, its branch or a checkout changed during "
            "this run, or Git did not say. The next run checks them again."
        )
    if not found:
        print("Nothing to retire.")
        return 0
    verb = "Would retire" if dry_run else "Retired"
    print(f"{verb} {len(found)} fact(s):")
    for item in found:
        print(clean(f"- {item.id} [{item.case}] {item.reason} {item.text!r}"))
    if not dry_run:
        print(f"Log with the undo command for each: {clean_path(memory.dir / LOG_NAME)}")
    return 0
