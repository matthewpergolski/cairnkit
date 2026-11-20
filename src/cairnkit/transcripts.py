"""The transcripts of agent sessions, read into one shape: a Session and its events.

Each agent tool has one reader in READERS, keyed as in adapters.ADAPTERS. A reader takes the
transcript that a hook payload names and a byte budget, and gives the session and its events in
source order. A transcript is only read, never written. One that cannot be read gives a session
with an Unreadable reason and no events.

The events are a closed union (Event). A consumer matches on the type, and what is special to one
agent stays in its reader. `seq` is the place of the source record in what the reader read, so the
events of one record share it. `merge` puts the events of many sessions in time order.

A session belongs to this project when its folder is in one of the project's checkouts
(`checkout_of`, `project_roots`): one that git lists, or one that cairnkit recorded, because git no
longer lists a removed worktree. The match uses paths only and reads no transcript text.
"""

from __future__ import annotations

import contextlib
import functools
import heapq
import json
import os
import re
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal

from cairnkit import helpers, plainfile
from cairnkit.memory import Memory

# A Codex session_meta line holds the system prompt (about 22 KB in 0.153.4).
HEAD_BYTES = 1024 * 1024
# The most that a read of a whole transcript (no `tail`) takes in.
WHOLE_BYTES = 256 * 1024 * 1024
SUMMARY_CHARS = 300


@dataclass(frozen=True)
class Unreadable:
    reason: Literal["no-store", "unknown-format", "compressed", "busy", "too-large", "denied"]
    detail: str = ""


@dataclass(frozen=True)
class Session:
    agent: str
    id: str  # the id that the hooks and the shell see
    transcript: str
    cwd: str
    checkout: str | None  # the project checkout that holds cwd, set by a consumer
    parent: str | None  # the parent session of a helper
    kind: Literal["main", "helper"]
    started: float  # UTC seconds
    format: str
    unreadable: Unreadable | None = None


@dataclass(frozen=True, kw_only=True)
class _Event:
    session: str
    agent: str
    at: float  # UTC seconds
    seq: int


@dataclass(frozen=True, kw_only=True)
class OwnerPrompt(_Event):
    text: str
    origin: Literal["typed", "queued", "sdk", "unknown"]


@dataclass(frozen=True, kw_only=True)
class OwnerPick(_Event):
    question: str
    answer: str


@dataclass(frozen=True, kw_only=True)
class AgentText(_Event):
    text: str


@dataclass(frozen=True, kw_only=True)
class ToolCall(_Event):
    call_id: str
    name: str
    input_summary: str


@dataclass(frozen=True, kw_only=True)
class ToolResult(_Event):
    call_id: str
    text: str
    is_error: bool


@dataclass(frozen=True, kw_only=True)
class HelperStart(_Event):
    call_id: str
    helper_session: str
    description: str


@dataclass(frozen=True, kw_only=True)
class HelperEnd(_Event):
    helper_session: str
    status: str
    text: str


@dataclass(frozen=True, kw_only=True)
class Injected(_Event):
    text: str
    kind: Literal[
        "task-notification", "hook", "context", "helper-prompt", "cairnkit", "synthetic", "unknown"
    ]


Event = (
    OwnerPrompt | OwnerPick | AgentText | ToolCall | ToolResult | HelperStart | HelperEnd | Injected
)


@dataclass(frozen=True)
class Transcript:
    session: Session
    events: tuple[Event, ...]


class _Cannot(Exception):
    """The reader cannot read the transcript. args[0] is the Unreadable."""


@dataclass(frozen=True)
class _Lines:
    head: dict | None  # the first record of the file
    records: list[dict]  # the whole records in the window, oldest first
    blank: bool  # the window holds no text


def _records(lines: Iterable[bytes]) -> Iterator[dict]:
    for line in lines:
        try:
            record = json.loads(line.decode("utf-8", "replace"))
        except ValueError:
            continue
        if isinstance(record, dict):
            yield record


def _jsonl(path: str, tail: int | None) -> _Lines:
    """The records in the last `tail` bytes of a JSON lines file (all with None), and its first.
    A line ends only at a newline byte: str.splitlines also ends one at U+2028 and others, which
    JSON keeps in a string as they are."""
    if path.endswith(".zst"):
        raise _Cannot(Unreadable("compressed", path))
    with os.fdopen(plainfile.open_fd(path), "rb") as fh:
        size = os.fstat(fh.fileno()).st_size
        if tail is None and size > WHOLE_BYTES:
            raise _Cannot(Unreadable("too-large", f"{size} bytes"))
        start = 0 if tail is None else max(0, size - tail)
        fh.seek(start)
        window = fh.read(tail)
        fh.seek(0)
        first = fh.readline(HEAD_BYTES)
    lines = window.split(b"\n")
    records = list(_records(lines[1:] if start else lines))
    return _Lines(next(_records([first]), None), records, blank=not window.strip())


def _time(value: object) -> float | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value).timestamp()
    except ValueError:
        return None


def _started(lines: _Lines) -> float:
    found = (
        _time(r.get("timestamp")) for r in [*([lines.head] if lines.head else []), *lines.records]
    )
    return next((at for at in found if at is not None), 0.0)


def _summary(value: object) -> str:
    text = value if isinstance(value, str) else json.dumps(value) if value is not None else ""
    return text[:SUMMARY_CHARS]


def block_texts(content: object, kinds: tuple[str, ...]) -> list[str]:
    """The text of each content block of one of `kinds`. A string is one text."""
    if isinstance(content, str):
        return [content]
    if not isinstance(content, list):
        return []
    return [
        str(block.get("text") or "")
        for block in content
        if isinstance(block, dict) and block.get("type") in kinds
    ]


def _stamped(lines: _Lines, session: Session, events_of: Callable[[dict, dict], list[Event]]):
    """The events of each record, with the session, the time and the place of the record. A
    record with no time takes the time of the record before it."""
    found: list[Event] = []
    at = session.started
    for seq, record in enumerate(lines.records):
        at = _time(record.get("timestamp")) or at
        found += events_of(
            record, {"session": session.id, "agent": session.agent, "at": at, "seq": seq}
        )
    return tuple(_from_parent(found) if session.kind == "helper" else found)


def _from_parent(events: list[Event]) -> list[Event]:
    """No person types into a helper session. Its first prompt is the parent agent's brief, and
    a later one is a message that the parent agent sent on (Claude Code SendMessage, Codex
    send_input). Every tool records them as prompts of a person, so only the session's kind
    tells them apart."""
    return [
        Injected(
            session=e.session, agent=e.agent, at=e.at, seq=e.seq, text=e.text, kind="helper-prompt"
        )
        if isinstance(e, OwnerPrompt)
        else e
        for e in events
    ]


# --- Claude Code ----------------------------------------------------------------------------

PROMPT_SOURCE = {"typed": "typed", "queued": "queued", "sdk": "sdk"}
# Who started a turn (`turnOrigin`). Only a person (`human`: typed or pasted at the prompt,
# measured in an interactive 2.1.329 session), or a script that runs the CLI for one (`sdk`),
# gives owner text. An unknown mark is no person's, so a new kind of injected turn never counts
# as the owner's words. An older version writes no mark. A version that writes it leaves it out
# of the records that it adds itself (a compact summary, a slash command and its output,
# measured), so there a missing mark is no person's either.
PERSON_TURNS = ("human", "sdk")
MARKED_FROM = (2, 1, 329)
# Text that Claude Code writes as a user record but that no person typed in this turn.
NOT_TYPED_RECORD = ("isMeta", "isCompactSummary", "isVisibleInTranscriptOnly")
# The record types that each Claude Code session writes. A window with none is no transcript.
CLAUDE_TYPES = ("user", "assistant", "attachment", "system")
TURN_ORIGIN = {
    "task_notification": "task-notification",
    "scheduled": "synthetic",
    "auto_continuation": "synthetic",
    "peer": "synthetic",
    "host_synthetic": "synthetic",
    "system": "synthetic",
}
# Marks of a queued message that no person typed in this session (Claude Code 2.1.325).
NOT_TYPED_QUEUED = (
    "isMeta",
    "textNotTyped",
    "promptRewritten",
    "verifiedSlackHumanTurn",
    "fromConnector",
    "forwardedIntent",
)


def _typed_queued(attachment: object) -> bool:
    """A message that the owner typed while the agent worked. Claude Code gives it to the agent
    between tool calls and records it as `{"type": "queued_command", "prompt": text or blocks,
    "commandMode": "prompt", "origin": {"kind": "human"}}`. Claude Code itself counts a queued
    message as a human turn only with that origin. Another origin, or none, is another sender: a
    peer agent, a task or a channel."""
    if not isinstance(attachment, dict) or attachment.get("type") != "queued_command":
        return False
    origin = attachment.get("origin")
    human = isinstance(origin, dict) and origin.get("kind") == "human"
    return (
        human
        and attachment.get("commandMode") == "prompt"
        and not any(attachment.get(name) for name in NOT_TYPED_QUEUED)
    )


def _version(value: str) -> tuple[int, ...] | None:
    """The leading numbers of a version, such as (2, 1, 330) for "2.1.330-beta". None when it
    starts with no number, so an odd version string never counts as an old one."""
    match = re.match(r"\d+(?:\.\d+)*", value)
    return tuple(int(part) for part in match.group().split(".")) if match else None


def _unmarked_person(version: object, marked: set) -> bool:
    """A record with no `turnOrigin` is a person's only in a version older than the one that
    writes the mark, and only when no record of its version in the window has the mark."""
    if version in marked:
        return False
    if version is None:
        return True
    found = _version(str(version))
    return found is not None and found < MARKED_FROM


def _claude_events(record: dict, stamp: dict, *, helper: bool, marked: set) -> list[Event]:
    """`type: assistant` records hold text, tool_use or thinking blocks. A `type: user` record is
    a prompt, or tool results. A message that the owner typed during a turn is a
    `type: attachment` record (`_typed_queued`). Other record types are the tool's bookkeeping.
    An `isSidechain` record is a helper's: in a main transcript (an older version kept a helper
    there) it is no text of this session. `marked` holds the versions that write `turnOrigin`."""
    kind = record.get("type")
    message = record.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    blocks = (
        [block for block in content if isinstance(block, dict)] if isinstance(content, list) else []
    )
    if kind in ("user", "assistant") and record.get("isSidechain") is True and not helper:
        texts = block_texts(content, ("text",))
        return [Injected(**stamp, text="\n".join(texts), kind="helper-prompt")]
    if kind == "assistant" and isinstance(content, str):
        return [AgentText(**stamp, text=content)]
    if kind == "assistant":
        return [
            AgentText(**stamp, text=str(block.get("text") or ""))
            if block.get("type") == "text"
            else ToolCall(
                **stamp,
                call_id=str(block.get("id") or ""),
                name=str(block.get("name") or ""),
                input_summary=_summary(block.get("input")),
            )
            for block in blocks
            if block.get("type") in ("text", "tool_use", "server_tool_use")
        ]
    if kind == "user" and any(record.get(name) for name in NOT_TYPED_RECORD):
        return [Injected(**stamp, text="\n".join(block_texts(content, ("text",))), kind="context")]
    if kind == "user":
        results = [block for block in blocks if block.get("type") == "tool_result"]
        if results:
            return [
                ToolResult(
                    **stamp,
                    call_id=str(block.get("tool_use_id") or ""),
                    text="\n".join(block_texts(block.get("content"), ("text",))),
                    is_error=bool(block.get("is_error")),
                )
                for block in results
            ]
        texts = block_texts(content, ("text",))
        turn = record.get("turnOrigin")
        version = record.get("version")
        unmarked = turn is None and _unmarked_person(version, marked)
        if turn not in PERSON_TURNS and not unmarked:
            kind = TURN_ORIGIN.get(str(turn), "helper-prompt" if helper else "unknown")
            return [Injected(**stamp, text="\n".join(texts), kind=kind)]
        origin = PROMPT_SOURCE.get(str(record.get("promptSource")), "unknown")
        # A prompt of only an image is a prompt too: it ends the agent's message before it.
        return [OwnerPrompt(**stamp, text=text, origin=origin) for text in texts or [""]]
    attachment = record.get("attachment")
    if kind != "attachment" or record.get("isMeta") or not isinstance(attachment, dict):
        return []
    texts = block_texts(attachment.get("prompt"), ("text",))
    if _typed_queued(attachment):
        return [OwnerPrompt(**stamp, text=text, origin="queued") for text in texts]
    if attachment.get("type") == "queued_command":
        return [Injected(**stamp, text="\n".join(texts), kind="unknown")]
    return []


def _claude(path: str, tail: int | None) -> Transcript:
    """Claude Code: `<config>/projects/<slug>/<session id>.jsonl`, and a helper's own transcript
    at `<session id>/subagents/agent-<agent id>.jsonl`, whose records are `isSidechain`. The
    place of the file tells a helper's transcript, because a window of a main one can start with
    the records of a helper that an older version kept there."""
    lines = _jsonl(path, tail)
    if not lines.blank and not any(r.get("type") in CLAUDE_TYPES for r in lines.records):
        raise _Cannot(Unreadable("unknown-format", "no record of a Claude Code type"))
    turns = [r for r in lines.records if r.get("type") in ("user", "assistant")]
    turn = turns[0] if turns else {}
    file = Path(path)
    helper = file.parent.name == "subagents" or file.stem.startswith("agent-")
    parent = str(turn.get("sessionId") or "")
    version = turn.get("version")
    session = Session(
        agent="claude",
        id=str(turn.get("agentId") or Path(path).stem.removeprefix("agent-"))
        if helper
        else parent or Path(path).stem,
        transcript=path,
        cwd=str(turn.get("cwd") or ""),
        checkout=None,
        parent=(parent or None) if helper else None,
        kind="helper" if helper else "main",
        started=_started(lines),
        format=f"claude-code {version}" if isinstance(version, str) else "claude-code",
    )
    marked = {r.get("version") for r in turns if "turnOrigin" in r} - {None}
    events_of = functools.partial(_claude_events, helper=helper, marked=marked)
    return Transcript(session, _stamped(lines, session, events_of))


# --- Codex ----------------------------------------------------------------------------------


def _codex_events(record: dict, stamp: dict) -> list[Event]:
    """`response_item` records: a message with a role, a reasoning item (no step), or a tool call
    or its output. A user message that starts with `<` is context that the tool adds."""
    payload = record.get("payload")
    if record.get("type") != "response_item" or not isinstance(payload, dict):
        return []
    kind = str(payload.get("type"))
    if kind == "reasoning":
        return []
    # A message of only an image still ends the message before it.
    if kind == "message" and payload.get("role") == "assistant":
        texts = block_texts(payload.get("content"), ("output_text",))
        return [AgentText(**stamp, text=text) for text in texts or [""]]
    if kind == "message":
        texts = block_texts(payload.get("content"), ("input_text",))
        if payload.get("role") == "user" and not any(t.lstrip().startswith("<") for t in texts):
            return [OwnerPrompt(**stamp, text=text, origin="unknown") for text in texts or [""]]
        return [Injected(**stamp, text="\n".join(texts), kind="context")]
    call_id = str(payload.get("call_id") or "")
    if kind.endswith("_output"):
        output = payload.get("output")
        text = output if isinstance(output, str) else json.dumps(output)
        return [ToolResult(**stamp, call_id=call_id, text=text, is_error=False)]
    summary = _summary(payload.get("arguments") or payload.get("input") or payload.get("action"))
    name = str(payload.get("name") or kind)
    return [ToolCall(**stamp, call_id=call_id, name=name, input_summary=summary)]


def _codex_helper(meta: dict) -> bool:
    """The owner's own thread has `thread_source: user` (0.153.4), or, in a version that writes
    no `thread_source`, a `source` that names no `subagent`. Any other thread is a helper's, so a
    new kind of thread never counts as the owner's."""
    if "thread_source" in meta:
        return meta["thread_source"] != "user"
    source = meta.get("source")
    return isinstance(source, dict) and "subagent" in source


def _codex(path: str, tail: int | None) -> Transcript:
    """Codex: `<CODEX_HOME>/sessions/YYYY/MM/DD/rollout-<time>-<thread id>.jsonl`. The first line
    is a `session_meta` record (`_codex_helper`). Codex marks no other origin: the context it
    adds is a user message in tags, and real input also gets an `event_msg` UserMessage item,
    which a helper's brief gets too."""
    lines = _jsonl(path, tail)
    head = lines.head or {}
    meta = head.get("payload")
    # Only session_meta tells a helper's thread from the owner's, so no rollout without it is read.
    if head.get("type") != "session_meta" or not isinstance(meta, dict):
        raise _Cannot(Unreadable("unknown-format", "the first line is no session_meta"))
    if meta.get("history_mode") not in (None, "paginated"):
        raise _Cannot(Unreadable("unknown-format", f"history_mode {meta.get('history_mode')}"))
    helper = _codex_helper(meta)
    version = meta.get("cli_version")
    session = Session(
        agent="codex",
        id=str(meta.get("id") or ""),
        transcript=path,
        cwd=str(meta.get("cwd") or ""),
        checkout=None,
        parent=(str(meta.get("parent_thread_id") or "") or None) if helper else None,
        kind="helper" if helper else "main",
        started=_started(lines),
        format=f"codex {version}" if isinstance(version, str) else "codex",
    )
    return Transcript(session, _stamped(lines, session, _codex_events))


Reader = Callable[[str, int | None], Transcript]
# A tool whose transcript format is not here has no transcript to read.
READERS: dict[str, Reader] = {"claude": _claude, "codex": _codex}


def read(agent: str, transcript: str, tail: int | None = None) -> Transcript:
    """The session and the events of a transcript of `agent`: of its last `tail` bytes, or of all
    of it up to WHOLE_BYTES. An agent with no reader in READERS has no transcript to read."""
    try:
        if agent not in READERS:
            raise _Cannot(Unreadable("unknown-format", f"no reader for {agent}"))
        return READERS[agent](transcript, tail)
    except _Cannot as cannot:
        why = cannot.args[0]
    except FileNotFoundError as error:
        why = Unreadable("no-store", str(error))
    except (OSError, ValueError) as error:
        why = Unreadable("denied", str(error))
    except RecursionError:
        why = Unreadable("unknown-format", "a record nests too deep")
    return Transcript(Session(agent, "", transcript, "", None, None, "main", 0.0, "", why), ())


def merge(*streams: Iterable[Event]) -> Iterator[Event]:
    """The events of many sessions in time order. Each stream keeps its own order."""
    return heapq.merge(*streams, key=lambda event: (event.at, event.agent, event.seq))


def _absolute(value: str) -> Path | None:
    """The path resolved, when it is absolute and holds no NUL (Path.resolve refuses a NUL)."""
    return Path(value).resolve() if value.startswith("/") and "\0" not in value else None


def checkout_of(cwd: str, roots: Iterable[str]) -> str | None:
    """The deepest root that is `cwd` or holds it, or None."""
    here = _absolute(cwd)
    if here is None:
        return None
    found = [
        (len(path.parts), root)
        for root in roots
        if (path := _absolute(root)) is not None and here.is_relative_to(path)
    ]
    return max(found, default=(0, None))[1]


def _recorded_root(value: str, main: Path) -> bool:
    """A recorded checkout that can be this project's: not `/`, the home folder, or another
    folder that holds the main checkout, because each of those holds other projects too."""
    path = _absolute(value)
    if path is None or path == Path.home().resolve():
        return False
    return path == main or not main.is_relative_to(path)


def project_roots(memory: Memory) -> list[str]:
    """The project's checkouts that git lists, then each that cairnkit recorded for this memory:
    the `root` of a session's evidence file, and the parent and own checkout of a helper record."""
    recorded = []
    for path in plainfile.files_in(memory.dir, memory.dir / ".sessions", "*.json"):
        with contextlib.suppress(OSError, ValueError):
            data = json.loads(plainfile.read_text(path, encoding="utf-8", limit=1_000_000))
            if isinstance(data, dict) and isinstance(data.get("root"), str) and data["root"]:
                recorded.append(data["root"])
    main = Path(memory.project.main_root).resolve()
    recorded = [r for r in [*recorded, *helpers.checkouts(memory)] if _recorded_root(r, main)]
    listed = [str(path) for path in memory.project.checkouts]
    return list(dict.fromkeys([*listed, *recorded]))
