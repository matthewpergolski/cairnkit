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
import shutil
import sqlite3
import subprocess
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime
from itertools import groupby
from pathlib import Path
from typing import Literal
from urllib.parse import quote

from cairnkit import deadline, helpers, plainfile
from cairnkit.memory import Memory

# A Codex session_meta line holds the system prompt (about 22 KB in 0.153.4).
HEAD_BYTES = 1024 * 1024
# The most that a read of a whole transcript (no `tail`) takes in.
WHOLE_BYTES = 256 * 1024 * 1024
SUMMARY_CHARS = 300
# The longest wait for the `zstd` program, inside the command's own budget (deadline.py).
ZSTD_SECONDS = 5.0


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
class Unread(_Event):
    """A record that the read left out because it is larger than the bytes of the read. Its
    text is not known, so it holds no words, and it ends the agent's message before it."""


@dataclass(frozen=True, kw_only=True)
class Injected(_Event):
    text: str
    kind: Literal[
        "task-notification", "hook", "context", "helper-prompt", "cairnkit", "synthetic", "unknown"
    ]


Event = (
    OwnerPrompt
    | OwnerPick
    | AgentText
    | ToolCall
    | ToolResult
    | HelperStart
    | HelperEnd
    | Injected
    | Unread
)


@dataclass(frozen=True)
class Transcript:
    session: Session
    events: tuple[Event, ...]


Roots = tuple[str, ...] | None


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
    JSON keeps in a string as they are. A `.zst` file is unpacked first (`_unzstd`)."""
    with os.fdopen(plainfile.open_fd(path), "rb") as fh:
        if path.endswith(".zst"):
            data = _unzstd(fh)
            start = 0 if tail is None else max(0, len(data) - tail)
            window, first = data[start:], data[:HEAD_BYTES].split(b"\n", 1)[0]
        else:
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


def _unzstd(fh) -> bytes:
    """The unpacked bytes of a zstd file, at most WHOLE_BYTES. Codex packs a rollout that is 7
    days old. Python 3.14 has `compression.zstd`; an older one runs the `zstd` program."""
    try:
        from compression import zstd
    except ImportError:
        return _unzstd_program(fh)
    packed, out = fh.read(WHOLE_BYTES + 1), bytearray()
    try:
        while packed and len(packed) <= WHOLE_BYTES:
            frame = zstd.ZstdDecompressor()
            out += frame.decompress(packed, max_length=WHOLE_BYTES + 1 - len(out))
            if len(out) > WHOLE_BYTES:
                break
            if not frame.eof:
                raise _Cannot(Unreadable("compressed", "the file ends inside a frame"))
            packed = frame.unused_data
    except zstd.ZstdError as error:
        raise _Cannot(Unreadable("compressed", str(error))) from error
    if len(packed) > WHOLE_BYTES or len(out) > WHOLE_BYTES:
        raise _Cannot(Unreadable("too-large", f"over {WHOLE_BYTES} bytes"))
    return bytes(out)


def _unzstd_program(fh) -> bytes:
    """`zstd -dc` with the file on its stdin. It is stopped past ZSTD_SECONDS or the budget, and
    past WHOLE_BYTES of output, so a packed bomb can neither hang a command nor fill memory."""
    program = shutil.which("zstd")
    if program is None:
        raise _Cannot(Unreadable("compressed", "no compression.zstd and no zstd program"))
    seconds = max(0.0, min(ZSTD_SECONDS, deadline.left()))
    argv = [program, "-dcq"]
    with subprocess.Popen(argv, stdin=fh, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as run:
        timer = threading.Timer(seconds, run.kill)
        timer.start()
        try:
            data = run.stdout.read(WHOLE_BYTES + 1) if run.stdout else b""
            if len(data) > WHOLE_BYTES:
                run.kill()
            code = run.wait()
        finally:
            timer.cancel()
            if run.poll() is None:
                run.kill()
    if len(data) > WHOLE_BYTES:
        raise _Cannot(Unreadable("too-large", f"over {WHOLE_BYTES} bytes"))
    if code != 0:
        raise _Cannot(Unreadable("compressed", f"zstd stopped with {code}"))
    return data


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


def _iso_time(record: dict) -> float | None:
    return _time(record.get("timestamp"))


def _stamped(
    records: list[dict],
    session: Session,
    events_of: Callable[[dict, dict], list[Event]],
    when: Callable[[dict], float | None] = _iso_time,
):
    """The events of each record, with the session, the time and the place of the record. A
    record with no time takes the time of the record before it."""
    found: list[Event] = []
    at = session.started
    for seq, record in enumerate(records):
        at = when(record) or at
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


def _claude(path: str, tail: int | None, roots: Roots = None) -> Transcript:
    """Claude Code: `<config>/projects/<slug>/<session id>.jsonl`, and a helper's own transcript
    at `<session id>/subagents/agent-<agent id>.jsonl`, whose records are `isSidechain`. The
    place of the file tells a helper's transcript, because a window of a main one can start with
    the records of a helper that an older version kept there. No project check (`roots`): a
    record's `cwd` follows each `cd` of the agent, so it names no checkout."""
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
    return Transcript(session, _stamped(lines.records, session, events_of))


# --- Codex ----------------------------------------------------------------------------------


# Codex 0.153.4 gives the AGENTS.md of a project to the model as a user message
# `# AGENTS.md instructions for <folder>\n\n<INSTRUCTIONS>...`, with no UserMessage item (measured).
AGENTS_MD = "# AGENTS.md instructions for "


def _codex_events(record: dict, stamp: dict) -> list[Event]:
    """`response_item` records: a message with a role, a reasoning item (no step), or a tool call
    or its output. A user message that starts with `<`, or that holds a project's AGENTS.md
    (`AGENTS_MD`), is context that the tool adds."""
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
        added = any(t.lstrip().startswith(("<", AGENTS_MD)) for t in texts)
        if payload.get("role") == "user" and not added:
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


def _codex(path: str, tail: int | None, roots: Roots = None) -> Transcript:
    """Codex: `<CODEX_HOME>/sessions/YYYY/MM/DD/rollout-<time>-<thread id>.jsonl`. The first line
    is a `session_meta` record (`_codex_helper`). Codex marks no other origin: the context it
    adds is a user message in tags, and real input also gets an `event_msg` UserMessage item,
    which a helper's brief gets too. A rollout older than 7 days is packed: Codex writes
    `<rollout>.jsonl.zst` and deletes the `.jsonl`, whose path the hooks named, so that path
    reads the packed file. It has no project check (`roots`), as before."""
    try:
        lines = _jsonl(path, tail)
    except FileNotFoundError:
        if not path.endswith(".jsonl"):
            raise
        lines = _jsonl(path + ".zst", tail)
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
    return Transcript(session, _stamped(lines.records, session, _codex_events))


def _mine(cwd: str, roots: Roots) -> None:
    """A session of another project proves nothing here, so no text of it is read. With no
    roots, every session counts."""
    if roots is not None and checkout_of(cwd, roots) is None:
        raise _Cannot(Unreadable("denied", f"{cwd!r} is in no checkout of this project"))


def _known(found: object, detail: str) -> None:
    """A record of a known type must have its known shape. Any other shape makes the whole
    transcript unreadable, so a reader never guesses which text is the owner's."""
    if not found:
        raise _Cannot(Unreadable("unknown-format", detail))


def _json_object(text: object, detail: str) -> dict:
    try:
        data = json.loads(text) if isinstance(text, str) else None
    except ValueError:
        data = None
    _known(isinstance(data, dict), detail)
    return data


def _strings(*values: object) -> bool:
    return all(isinstance(value, str) and value for value in values)


def _dict(value: object) -> dict:
    return value if isinstance(value, dict) else {}


# --- Grok Build -----------------------------------------------------------------------------

GROK_FORMAT = 1  # `chat_format_version` in summary.json (1.0.70)
GROK_METHODS = ("session/update", "_x.ai/session/update")
GROK_CHUNKS = ("user_message_chunk", "agent_message_chunk")
# The `session_kind` of the owner's own session (measured in 1.0.70): `headless` for `grok -p`,
# and none at all (no key) for the interactive screen. A helper's is `subagent`. Any other kind
# cannot be read, so a new kind of session never counts as the owner's.
GROK_MAIN_KINDS = ("headless", None)
GROK_HELPER_KIND = "subagent"
# The `agent_id` of the owner's own session; a helper's is its session id (measured).
GROK_MAIN_AGENT = re.compile(r"ag1\.[0-9a-f]+")
# A user chunk with one of these marks is text that Grok adds (measured: the note that a
# background helper ended has both).
GROK_INJECTED = ("syntheticPrompt", "hideFromScrollback")


def _number(value: object) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _grok_time(record: dict) -> float | None:
    ms = _number(_dict(record["params"].get("_meta")).get("agentTimestampMs"))
    return ms / 1000 if ms is not None else _number(record.get("timestamp"))


def _grok_records(records: list[dict]) -> list[dict]:
    """The updates, with each streamed message joined from its chunks. Grok streams a message
    as `user_message_chunk` or `agent_message_chunk` updates in a row, of one prompt
    (`promptIndex`, `promptId`). Injected text is a user chunk with a mark of GROK_INJECTED in
    its `_meta`. A record of another method is skipped."""
    found: list[dict] = []
    for record in records:
        if record.get("method") not in GROK_METHODS:
            continue
        params = _dict(record.get("params"))
        update = params.get("update")
        _known(
            isinstance(update, dict) and isinstance(update.get("sessionUpdate"), str),
            "an update with no sessionUpdate",
        )
        kind = update["sessionUpdate"]
        if kind not in GROK_CHUNKS:
            found.append({"kind": kind, "update": update, "at": _grok_time(record)})
            continue
        content, meta = update.get("content"), _dict(update.get("_meta"))
        _known(isinstance(content, dict), f"a {kind} with no content")
        text = content.get("text") if content.get("type") == "text" else ""
        _known(isinstance(text, str), f"a {kind} whose text is no string")
        synthetic = any(meta.get(mark) is True for mark in GROK_INJECTED)
        turn = (meta.get("promptIndex"), _dict(params.get("_meta")).get("promptId"))
        key = (kind, *turn, synthetic)
        if found and found[-1].get("key") == key:
            found[-1]["text"] += text
            continue
        at = _grok_time(record)
        found.append({"kind": kind, "key": key, "text": text, "synthetic": synthetic, "at": at})
    return found


def _grok_events(record: dict, stamp: dict) -> list[Event]:
    kind = record["kind"]
    if kind == "user_message_chunk" and record["synthetic"]:
        return [Injected(**stamp, text=record["text"], kind="synthetic")]
    if kind == "user_message_chunk":
        return [OwnerPrompt(**stamp, text=record["text"], origin="unknown")]
    if kind == "agent_message_chunk":
        return [AgentText(**stamp, text=record["text"])]
    update = record["update"]
    call_id = str(update.get("toolCallId") or "")
    if kind == "tool_call":
        tool = _dict(_dict(update.get("_meta")).get("x.ai/tool"))
        name = str(tool.get("name") or update.get("title") or "")
        summary = _summary(update.get("rawInput"))
        return [ToolCall(**stamp, call_id=call_id, name=name, input_summary=summary)]
    if kind == "tool_call_update" and update.get("status") in ("completed", "failed"):
        blocks = update.get("content") if isinstance(update.get("content"), list) else []
        text = "\n".join(block_texts([_dict(block).get("content") for block in blocks], ("text",)))
        failed = update["status"] == "failed"
        return [ToolResult(**stamp, call_id=call_id, text=text, is_error=failed)]
    child = str(update.get("child_session_id") or "")
    if kind == "subagent_spawned":
        about = str(update.get("description") or "")
        return [HelperStart(**stamp, call_id="", helper_session=child, description=about)]
    if kind == "subagent_finished":
        status, text = str(update.get("status") or ""), str(update.get("output") or "")
        return [HelperEnd(**stamp, helper_session=child, status=status, text=text)]
    return []


def _grok(path: str, tail: int | None, roots: Roots = None) -> Transcript:
    """Grok Build: `<GROK_HOME>/sessions/<URL-encoded cwd>/<session id>/updates.jsonl`, the
    `transcript_path` of its hooks. `summary.json` beside it gives the format, the cwd and the
    kind. A helper runs in its own session folder with `session_kind: subagent`, and its
    `agent_id` is its session id: either mark makes it a helper. The owner's session has a kind
    of GROK_MAIN_KINDS and an `agent_id` of GROK_MAIN_AGENT; any other session cannot be read.
    The helper's folder does not name the parent (the parent's `subagents/<id>/meta.json`
    does), so `parent` stays None. Grok marks no origin of a prompt but GROK_INJECTED, and no
    paste."""
    summary_file = Path(path).parent / "summary.json"
    summary = _json_object(
        plainfile.read_text(summary_file, encoding="utf-8", limit=HEAD_BYTES), "summary.json"
    )
    version = summary.get("chat_format_version")
    if version != GROK_FORMAT:
        raise _Cannot(Unreadable("unknown-format", f"chat_format_version {version}"))
    info, kind = _dict(summary.get("info")), summary.get("session_kind")
    _known(_strings(info.get("id"), info.get("cwd")), "summary.json: no id or cwd")
    agent_id = summary.get("agent_id")
    helper = kind == GROK_HELPER_KIND or agent_id == info["id"]
    main = kind in GROK_MAIN_KINDS and GROK_MAIN_AGENT.fullmatch(str(agent_id))
    if not helper and not main:
        raise _Cannot(Unreadable("unknown-format", f"session_kind {kind}, agent_id {agent_id}"))
    _mine(info["cwd"], roots)
    lines = _jsonl(path, tail)
    if not lines.blank and not any(r.get("method") in GROK_METHODS for r in lines.records):
        raise _Cannot(Unreadable("unknown-format", "no session/update record"))
    session = Session(
        agent="grok",
        id=info["id"],
        transcript=path,
        cwd=info["cwd"],
        checkout=None,
        parent=None,
        kind="helper" if helper else "main",
        started=_time(summary.get("created_at")) or 0.0,
        format=f"grok-chat-{GROK_FORMAT}",
    )
    records = _grok_records(lines.records)
    return Transcript(session, _stamped(records, session, _grok_events, lambda r: r["at"]))


# --- Pi -------------------------------------------------------------------------------------

PI_FORMAT = 3  # the `version` of the `type: session` header (0.74.2)


def _on_leaf_path(records: list[dict]) -> list[dict]:
    """The entries on the path from the newest entry back to the root. Pi keeps a session as a
    tree (`id`, `parentId`): after a branch the file still holds the older path, which is no
    longer the session's. A path that leaves the window ends there."""
    entries = [r for r in records if r.get("type") != "session" and isinstance(r.get("id"), str)]
    by_id = {r["id"]: r for r in entries}
    path: set[str] = set()
    at = entries[-1]["id"] if entries else None
    while at in by_id and at not in path:
        path.add(at)
        at = by_id[at].get("parentId")
    return [r for r in entries if r["id"] in path]


def _pi_events(record: dict, stamp: dict) -> list[Event]:
    """A `message` entry holds a user, assistant or toolResult message. A `custom_message` is
    text that an extension adds (cairnkit's has `customType: cairnkit`, measured). Any other
    message role, and a summary of a compaction or a branch, is no person's words."""
    kind = record.get("type")
    if kind == "custom_message":
        texts = block_texts(record.get("content"), ("text",))
        origin = "cairnkit" if record.get("customType") == "cairnkit" else "hook"
        return [Injected(**stamp, text="\n".join(texts), kind=origin)]
    if kind in ("compaction", "branch_summary"):
        return [Injected(**stamp, text=str(record.get("summary") or ""), kind="context")]
    if kind != "message":
        return []
    message = record.get("message")
    _known(isinstance(message, dict), "a message entry with no message")
    role, content = message.get("role"), message.get("content")
    if role == "user":
        texts = block_texts(content, ("text",))
        return [OwnerPrompt(**stamp, text=text, origin="unknown") for text in texts or [""]]
    if role == "assistant":
        _known(isinstance(content, list), "an assistant message with no content blocks")
        return [
            AgentText(**stamp, text=str(block.get("text") or ""))
            if block.get("type") == "text"
            else ToolCall(
                **stamp,
                call_id=str(block.get("id") or ""),
                name=str(block.get("name") or ""),
                input_summary=_summary(block.get("arguments")),
            )
            for block in content
            if isinstance(block, dict) and block.get("type") in ("text", "toolCall")
        ]
    if role == "toolResult":
        return [
            ToolResult(
                **stamp,
                call_id=str(message.get("toolCallId") or ""),
                text="\n".join(block_texts(content, ("text",))),
                is_error=message.get("isError") is True,
            )
        ]
    return [Injected(**stamp, text="\n".join(block_texts(content, ("text",))), kind="unknown")]


def _pi(path: str, tail: int | None, roots: Roots = None) -> Transcript:
    """Pi: `<PI_CODING_AGENT_DIR>/sessions/--<cwd>--/<time>_<id>.jsonl`. cairnkit's Pi extension
    gives this path as the session id. The header line has the format and the cwd. It is read
    alone first, so no text of another project's session is read. Pi has no helpers, and marks
    no origin of a prompt and no paste: an expanded `/template` and an extension's
    sendUserMessage() are user messages too. cairnkit's extension keeps no prompt for them (it
    reads Pi's `input` event), so the evidence that the proof looks for never holds them."""
    head = _jsonl(path, 0).head or {}
    if head.get("type") != "session" or head.get("version") != PI_FORMAT:
        raise _Cannot(Unreadable("unknown-format", f"session version {head.get('version')}"))
    _known(_strings(head.get("id"), head.get("cwd")), "the session header has no id or cwd")
    _mine(head["cwd"], roots)
    lines = _jsonl(path, tail)
    session = Session(
        agent="pi",
        id=path,
        transcript=path,
        cwd=head["cwd"],
        checkout=None,
        parent=None,
        kind="main",
        started=_time(head.get("timestamp")) or 0.0,
        format=f"pi-session-{PI_FORMAT}",
    )
    return Transcript(session, _stamped(_on_leaf_path(lines.records), session, _pi_events))


# --- OpenCode -------------------------------------------------------------------------------

OPENCODE_MAJOR = 1  # the major version in `session.version` (1.18.32)
# The wait for a lock of the database, and the most that the whole read takes. Both stay inside
# the command's budget (deadline.py).
SQLITE_BUSY_SECONDS = 0.2
SQLITE_SECONDS = 1.0
# A read of the last `tail` bytes takes the newest tail // MESSAGE_BYTES messages, each one
# whole while its rows still fit in `tail` bytes (WHOLE_BYTES with no tail; `_newest_rows`).
MESSAGE_BYTES = 1024
# Each query names its tables and columns. The database also holds account and credential
# tables with access tokens: no query reads them, and none selects `*`.
OPENCODE_SESSION = (
    "SELECT id, parent_id, directory, version, time_created FROM session WHERE id = ?"
)
OPENCODE_MESSAGES = (
    "SELECT message.id, message.time_created, message.data, part.data"
    " FROM message LEFT JOIN part ON part.message_id = message.id"
    " WHERE message.session_id = ? AND message.id IN"
    " (SELECT id FROM message WHERE session_id = ? ORDER BY time_created DESC, id DESC LIMIT ?)"
    " ORDER BY message.time_created DESC, message.id DESC, part.id DESC"
)
# `opencode run` joins its words, and puts each word with a space in double quotes, with a
# backslash before each double quote in it (read in the 1.18.32 binary; measured: the hook and
# the database both get `"MAIN-TASK: ..."`).
RUN_QUOTED = re.compile(r'"((?:[^"\\]|\\.)* (?:[^"\\]|\\.)*)"', re.DOTALL)


def _opencode_typed(text: str) -> str:
    """The prompt of `opencode run "<prompt>"` as the owner typed it: one pair of double quotes
    that wraps the whole prompt goes, and so does the backslash before a double quote in it."""
    found = RUN_QUOTED.fullmatch(text)
    return found.group(1).replace('\\"', '"') if found else text


def _sqlite(path: str) -> sqlite3.Connection:
    """A read-only connection. `mode=ro`, not `immutable=1`, which misses the rows that are
    still in the WAL file (measured). Each file that SQLite can open must be a regular file, so
    a pipe or a device there cannot hang the hook. A lock is waited on for SQLITE_BUSY_SECONDS,
    and a query still running at the end of SQLITE_SECONDS, or of the budget, is stopped."""
    for name in ("", "-wal", "-shm", "-journal"):
        try:
            os.close(plainfile.open_fd(path + name))
        except FileNotFoundError:
            if not name:
                raise
    seconds = max(0.0, min(SQLITE_SECONDS, deadline.left()))
    end = time.monotonic() + seconds
    uri = Path(path).absolute().as_uri() + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True, timeout=min(SQLITE_BUSY_SECONDS, seconds))
    connection.set_progress_handler(lambda: int(time.monotonic() > end), 1000)
    return connection


def _opencode_tool(part: dict, stamp: dict) -> list[Event]:
    """A tool part holds the call and, once done, its result. A `task` part starts a helper in a
    child session (`state.metadata.sessionId`)."""
    state = part.get("state")
    _known(isinstance(state, dict), "a tool part with no state")
    call_id, status = str(part.get("callID") or ""), state.get("status")
    done = status in ("completed", "error")
    text = str(state.get("output") or state.get("error") or "")
    child = _dict(state.get("metadata")).get("sessionId")
    if part.get("tool") == "task" and isinstance(child, str):
        about = str(_dict(state.get("input")).get("description") or "")
        start = HelperStart(**stamp, call_id=call_id, helper_session=child, description=about)
        end = HelperEnd(**stamp, helper_session=child, status=str(status), text=text)
        return [start, end] if done else [start]
    summary = _summary(state.get("input"))
    call = ToolCall(
        **stamp, call_id=call_id, name=str(part.get("tool") or ""), input_summary=summary
    )
    result = ToolResult(**stamp, call_id=call_id, text=text, is_error=status == "error")
    return [call, result] if done else [call]


def _opencode_events(record: dict, stamp: dict) -> list[Event]:
    """A message with its parts. In a user message a text part with `synthetic: true` is text
    that OpenCode or a plugin adds; cairnkit's plugin marks its own (measured in 1.18.32). A
    `/command` template and a plugin's client.session.prompt() have no mark, so cairnkit's
    plugin keeps no prompt for them."""
    if record["unread"]:
        return [Unread(**stamp)]
    role, parts = record["role"], record["parts"]
    if role == "user":
        found: list[Event] = [
            Injected(**stamp, text=str(part.get("text") or ""), kind="synthetic")
            if part.get("synthetic") is True
            else OwnerPrompt(
                **stamp, text=_opencode_typed(str(part.get("text") or "")), origin="unknown"
            )
            for part in parts
            if part.get("type") == "text"
        ]
        # A prompt of only a file is a prompt too: it ends the agent's message before it.
        return found or [OwnerPrompt(**stamp, text="", origin="unknown")]
    found = []
    for part in parts:
        if part.get("type") == "text":
            found.append(AgentText(**stamp, text=str(part.get("text") or "")))
        elif part.get("type") == "tool":
            found += _opencode_tool(part, stamp)
    return found


def _newest_rows(rows: Iterable[tuple], budget: int) -> list[tuple]:
    """The rows of the newest whole messages whose data fits in `budget` bytes, oldest first,
    from rows newest first. A message that does not fit gives one row with no data in its place
    (an Unread event), and the older messages still come: one large tool output must not hide
    the owner's prompts before it."""
    found: list[tuple] = []
    for message_id, group in groupby(rows, key=lambda row: row[0]):
        message = list(group)
        size = len(str(message[0][2] or "").encode())
        size += sum(len(str(row[3] or "").encode()) for row in message)
        if size > budget:
            message = [(message_id, message[0][1], None, None)]
        else:
            budget -= size
        found += message
    return found[::-1]


def _opencode_records(rows: list[tuple]) -> list[dict]:
    """One record for each message, with its parts in order. A message with no data is one that
    `_newest_rows` left out."""
    records: list[dict] = []
    for message_id, created, message, part in rows:
        if not records or records[-1]["id"] != message_id:
            unread, role, at = message is None, None, _number(created)
            if not unread:
                role = _json_object(message, "a message that is no JSON object").get("role")
                _known(role in ("user", "assistant"), f"a message of role {role!r}")
            record = {"id": message_id, "at": at and at / 1000, "role": role, "unread": unread}
            records.append({**record, "parts": []})
        if part is not None:
            data = _json_object(part, "a part that is no JSON object")
            _known(isinstance(data.get("type"), str), "a part with no type")
            records[-1]["parts"].append(data)
    return records


def _opencode(locator: str, tail: int | None, roots: Roots = None) -> Transcript:
    """OpenCode: one SQLite database for all projects, `<XDG_DATA_HOME>/opencode/opencode.db`.
    A transcript is `<db path>#<session id>`, because cairnkit's plugin gives only the session
    id. The session row is read first, and a session in no checkout of this project gives no
    text. A helper is a child session (`parent_id`). OpenCode marks no origin of a prompt and no
    paste. `opencode run` keeps its prompt in double quotes (`_opencode_typed`)."""
    path, mark, session_id = locator.rpartition("#")
    if not mark or not path or not session_id:
        raise _Cannot(Unreadable("unknown-format", "no <database>#<session id>"))
    limit = -1 if tail is None else max(1, tail // MESSAGE_BYTES)
    try:
        with contextlib.closing(_sqlite(path)) as db:
            row = db.execute(OPENCODE_SESSION, (session_id,)).fetchone()
            if row is None:
                raise _Cannot(Unreadable("no-store", f"no session {session_id}"))
            _, parent, cwd, version, started = row
            major = _version(str(version))
            if not major or major[0] != OPENCODE_MAJOR:
                raise _Cannot(Unreadable("unknown-format", f"session version {version}"))
            _known(_strings(cwd), "a session with no directory")
            _mine(cwd, roots)
            found = db.execute(OPENCODE_MESSAGES, (session_id, session_id, limit))
            rows = _newest_rows(found, WHOLE_BYTES if tail is None else tail)
    except sqlite3.OperationalError as error:
        busy = any(word in str(error) for word in ("locked", "busy", "interrupted"))
        raise _Cannot(Unreadable("busy" if busy else "unknown-format", str(error))) from error
    except sqlite3.DatabaseError as error:
        raise _Cannot(Unreadable("unknown-format", str(error))) from error
    begun = _number(started)
    session = Session(
        agent="opencode",
        id=session_id,
        transcript=locator,
        cwd=cwd,
        checkout=None,
        parent=parent if _strings(parent) else None,
        kind="helper" if _strings(parent) else "main",
        started=begun / 1000 if begun else 0.0,
        format=f"opencode {version}",
    )
    records = _opencode_records(rows)
    return Transcript(session, _stamped(records, session, _opencode_events, lambda r: r["at"]))


Reader = Callable[[str, int | None, Roots], Transcript]
# A tool whose transcript format is not here has no transcript to read.
READERS: dict[str, Reader] = {
    "claude": _claude,
    "codex": _codex,
    "grok": _grok,
    "opencode": _opencode,
    "pi": _pi,
}


def read(
    agent: str, transcript: str, tail: int | None = None, roots: Iterable[str] | None = None
) -> Transcript:
    """The session and the events of a transcript of `agent`: of its last `tail` bytes, or of all
    of it up to WHOLE_BYTES. An agent with no reader in READERS has no transcript to read. With
    `roots` (`project_roots`), a Grok, OpenCode or Pi session whose folder is in none of them
    cannot be read, and none of its text is read."""
    try:
        if agent not in READERS:
            raise _Cannot(Unreadable("unknown-format", f"no reader for {agent}"))
        return READERS[agent](transcript, tail, None if roots is None else tuple(roots))
    except _Cannot as cannot:
        why = cannot.args[0]
    except FileNotFoundError as error:
        why = Unreadable("no-store", str(error))
    except (OSError, ValueError) as error:
        why = Unreadable("denied", str(error))
    except RecursionError:
        why = Unreadable("unknown-format", "a record nests too deep")
    return Transcript(Session(agent, "", transcript, "", None, None, "main", 0.0, "", why), ())


# The session id that a Grok or OpenCode hook names, as a part of a path (measured: UUIDs and
# `ses_` ids). Any other id names no transcript.
SESSION_ID = re.compile(r"[A-Za-z0-9_-]+")


def _session_id(payload: dict) -> str | None:
    found = payload.get("session_id")
    return found if isinstance(found, str) and SESSION_ID.fullmatch(found) else None


def _grok_transcript(payload: dict) -> str | None:
    """Grok names its transcript in most hook payloads, but not in each first prompt of a new
    session nor in a helper's prompt (measured in 1.0.70). The folder is the session's cwd,
    URL-encoded as `quote` does (measured with a space and a non-ASCII letter)."""
    cwd, session = payload.get("cwd"), _session_id(payload)
    if not isinstance(cwd, str) or not cwd.startswith("/") or session is None:
        return None
    home = Path(os.environ.get("GROK_HOME") or Path.home() / ".grok")
    return str(home / "sessions" / quote(cwd, safe="") / session / "updates.jsonl")


def _opencode_transcript(payload: dict) -> str | None:
    """The plugin gives only the session id. OpenCode keeps all sessions in one database in
    XDG_DATA_HOME, which is ~/.local/share also on macOS."""
    session = _session_id(payload)
    if session is None:
        return None
    data = os.environ.get("XDG_DATA_HOME", "")
    folder = Path(data) if data.startswith("/") else Path.home() / ".local" / "share"
    return f"{folder / 'opencode' / 'opencode.db'}#{session}"


def _pi_sessions() -> list[Path]:
    """Where Pi 0.74.2 keeps session files: PI_CODING_AGENT_SESSION_DIR, and the `sessions`
    folder of PI_CODING_AGENT_DIR (else ~/.pi/agent). A `--session-dir` or a `sessionDir`
    setting can name another folder, which the hook cannot see."""
    found = [os.environ.get("PI_CODING_AGENT_SESSION_DIR", "")]
    found.append(str(Path(os.environ.get("PI_CODING_AGENT_DIR") or "~/.pi/agent") / "sessions"))
    return [Path(os.path.expanduser(item)).resolve() for item in found if item]


def _pi_transcript(payload: dict) -> str | None:
    """cairnkit's Pi extension gives the session file as the session id. Only a file in Pi's
    sessions folder (`_pi_sessions`) counts."""
    session = payload.get("session_id")
    if not isinstance(session, str) or not session.endswith(".jsonl"):
        return None
    path = _absolute(session)
    if path is None or not any(path.is_relative_to(folder) for folder in _pi_sessions()):
        return None
    return session


# How a tool changes the owner's prompt before the hook and the transcript get it.
TYPED_FORMS: dict[str, Callable[[str], str]] = {"opencode": _opencode_typed}


def as_typed(agent: str, prompt: str) -> str:
    """The prompt that a hook got, as the owner typed it, the same way the reader gives it."""
    form = TYPED_FORMS.get(agent)
    return form(prompt) if form else prompt


# How to find the transcript of a hook's session when its payload names none.
LOCATORS: dict[str, Callable[[dict], str | None]] = {
    "grok": _grok_transcript,
    "opencode": _opencode_transcript,
    "pi": _pi_transcript,
}


def locate(agent: str, payload: dict) -> tuple[str | None, bool]:
    """The transcript of the session of a hook payload, for `read`, and whether cairnkit built
    it: the payload's `transcript_path` (not built), else the place that LOCATORS gives (built),
    else None."""
    named = payload.get("transcript_path")
    if isinstance(named, str) and named:
        return named, False
    find = LOCATORS.get(agent)
    found = find(payload) if find else None
    return found, found is not None


def same_session(agent: str, built: str, named: str) -> bool:
    """A transcript path that a hook built and one that a later payload named are of one
    session: one file, or, for Grok, the folder of one session id. The built path can differ:
    GROK_HOME of the hook is not always Grok's, and the file may not exist yet."""
    with contextlib.suppress(OSError, ValueError):
        if os.path.samefile(built, named):
            return True
    return agent == "grok" and Path(built).parent.name == Path(named).parent.name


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
