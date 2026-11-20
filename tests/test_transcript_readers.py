"""The Grok Build, OpenCode and Pi readers, and packed Codex rollouts, on fixtures made with real
agent CLIs against a fake model.

fixtures/transcripts/<agent>/<CLI version>/ holds, as in test_transcripts.py, a new session in
the main checkout with a shell call, a helper call and a reply, a resume of it, and a new session
in a worktree. `pi/0.74.2/with-cairnkit` and `opencode/1.18.32` ran with cairnkit's own Pi
extension and OpenCode plugin, so they hold the text that cairnkit adds. `codex/0.153.4/agents-md`
ran in a repo with an AGENTS.md. `grok/1.0.70/interactive` is an interactive Grok session, driven
in a terminal, with a typed prompt and a background helper. Long strings are cut, and machine
paths read /tmp/ck/<agent>.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import sys
import threading
import time
from pathlib import Path

import pytest
from conftest import assert_marker_gone, hung_marker, write_hung_interpreter

from cairnkit import transcripts
from cairnkit.transcripts import (
    AgentText,
    HelperEnd,
    HelperStart,
    Injected,
    OwnerPrompt,
    ToolCall,
    ToolResult,
    Unread,
    read,
)

FIXTURES = Path(__file__).parent / "fixtures" / "transcripts"
GROK = FIXTURES / "grok" / "1.0.70" / "sessions"
GROK_MAIN = GROK / "%2Ftmp%2Fck%2Fgrok%2Fproj" / "01a1f81a-aabc-7e52-9bf4-5f16645e4476"
GROK_HELPER = GROK_MAIN.parent / "01a1f81a-ac13-7c73-80f1-6459fe6d339b"
GROK_TTY = FIXTURES / "grok" / "1.0.70" / "interactive" / "sessions" / "%2Ftmp%2Fck%2Fgrok%2Fproj"
GROK_TTY_MAIN = GROK_TTY / "01a1f8bd-5a0f-78c0-a836-05a2200c1838"
GROK_TTY_HELPER = GROK_TTY / "01a1f8bd-a121-7de2-b418-a1a63ab3d08c"
PI = FIXTURES / "pi" / "0.74.2"
PI_MAIN = (
    PI / "sessions" / "--tmp-ck-pi-proj--"
    / "2026-11-20T08-37-22-426Z_01a1f81a-6779-7b6c-b523-919248daccca.jsonl"
)  # fmt: skip
PI_CAIRNKIT = (
    PI / "with-cairnkit" / "sessions" / "--tmp-ck-pi-proj--"
    / "2026-11-20T10-46-40-830Z_01a1f890-c9be-74bc-8e49-9b6a523e18be.jsonl"
)  # fmt: skip
OPENCODE = FIXTURES / "opencode" / "1.18.32" / "opencode.db"
OPENCODE_MAIN = "ses_e076fa243ffewCS5zQgC1yTZpm"
OPENCODE_HELPER = "ses_e076f98f3ffeLyLcz90ZnVjzZA"
CODEX = FIXTURES / "codex" / "0.153.4"
CODEX_MAIN = CODEX / "rollout-2026-11-20T02-38-45-01a1f81b-ada1-76f0-9638-d681b786c46b.jsonl"
CODEX_AGENTS_MD = next((CODEX / "agents-md").glob("rollout-*.jsonl"))
MAIN_PROMPT = "MAIN-TASK: check the repo status, then ask a helper for the last commit."
BRIEF = "HELPER-TASK: run git log and report the last commit."


def of(events, kind):
    return [event for event in events if isinstance(event, kind)]


def kinds(events):
    return [(type(e).__name__, getattr(e, "text", getattr(e, "name", ""))) for e in events]


# --- Grok Build -----------------------------------------------------------------------------


def test_grok_1_0_70_main_session():
    found = read("grok", str(GROK_MAIN / "updates.jsonl"))
    session = found.session
    assert session.unreadable is None
    assert (session.agent, session.id, session.kind, session.parent, session.cwd) == (
        "grok",
        "01a1f81a-aabc-7e52-9bf4-5f16645e4476",
        "main",
        None,
        "/tmp/ck/grok/proj",
    )
    assert session.format == "grok-chat-1"
    assert [(e.text, e.origin) for e in of(found.events, OwnerPrompt)] == [
        (MAIN_PROMPT, "unknown"),
        ("MAIN-TASK second turn: check again.", "unknown"),
    ]
    [ended] = of(found.events, Injected)
    assert ended.kind == "synthetic" and ended.text.startswith("<system-reminder>")
    calls = of(found.events, ToolCall)
    assert [e.name for e in calls] == ["run_terminal_command", "spawn_subagent"]
    assert [e.call_id for e in of(found.events, ToolResult)] == [e.call_id for e in calls]
    [start], [end] = of(found.events, HelperStart), of(found.events, HelperEnd)
    assert start.helper_session == end.helper_session == "01a1f81a-ac13-7c73-80f1-6459fe6d339b"
    assert end.text == "HELPER-DONE: the last commit is start."
    assert of(found.events, AgentText)[-1].text.startswith("MAIN-DONE")
    times = [e.at for e in found.events]
    assert times == sorted(times) and times[0] >= session.started > 0


def test_grok_1_0_70_helper_session():
    found = read("grok", str(GROK_HELPER / "updates.jsonl"))
    assert found.session.kind == "helper"
    assert of(found.events, OwnerPrompt) == []
    [brief] = of(found.events, Injected)
    assert (brief.kind, brief.text) == ("helper-prompt", BRIEF)


def test_grok_1_0_70_interactive_session():
    """The interactive screen writes no `session_kind` (measured); its helper still does."""
    found = read("grok", str(GROK_TTY_MAIN / "updates.jsonl"))
    assert (found.session.unreadable, found.session.kind) == (None, "main")
    assert [e.text for e in of(found.events, OwnerPrompt)] == [
        "TYPED-PROMPT: hello from the keyboard",
        MAIN_PROMPT,
    ]
    [ended] = of(found.events, Injected)
    assert ended.kind == "synthetic" and ended.text.startswith("<system-reminder>")
    helper = read("grok", str(GROK_TTY_HELPER / "updates.jsonl"))
    assert helper.session.kind == "helper"
    assert of(helper.events, OwnerPrompt) == []


def grok_copy(tmp_path: Path, folder: Path = GROK_MAIN, **summary) -> Path:
    """A copy of a Grok session folder, with each field of `summary` set (None: removed)."""
    copy = tmp_path / "sessions" / folder.parent.name / folder.name
    shutil.copytree(folder, copy)
    data = json.loads((copy / "summary.json").read_text())
    for name, value in summary.items():
        data.pop(name) if value is None else data.update({name: value})
    (copy / "summary.json").write_text(json.dumps(data))
    return copy


@pytest.mark.parametrize(
    "summary",
    [
        {"session_kind": "task"},
        {"session_kind": "background_subagent"},
        {"session_kind": "interactive"},
        {"session_kind": ""},
        {"session_kind": None, "agent_id": None},
        {"agent_id": "01a1f81a-0000-7000-8000-000000000000"},
    ],
)
def test_a_grok_session_of_an_unknown_kind_cannot_be_read(tmp_path, summary):
    """Only the measured kinds of the owner's session count, so a new kind never does."""
    copy = grok_copy(tmp_path, **summary)
    found = read("grok", str(copy / "updates.jsonl"))
    assert found.session.unreadable.reason == "unknown-format" and found.events == ()


@pytest.mark.parametrize("kind", ["headless", None, "task"])
def test_a_grok_session_whose_agent_id_is_its_session_id_is_a_helper(tmp_path, kind):
    """A helper's `agent_id` is its own session id, whatever its `session_kind` says."""
    copy = grok_copy(tmp_path, GROK_HELPER, session_kind=kind)
    found = read("grok", str(copy / "updates.jsonl"))
    assert found.session.kind == "helper"
    assert of(found.events, OwnerPrompt) == []


def test_a_grok_session_of_another_format_cannot_be_read(tmp_path):
    copy = grok_copy(tmp_path)
    summary = json.loads((copy / "summary.json").read_text())
    summary["chat_format_version"] = 2
    (copy / "summary.json").write_text(json.dumps(summary))
    found = read("grok", str(copy / "updates.jsonl"))
    assert found.session.unreadable.reason == "unknown-format" and found.events == ()
    assert "chat_format_version 2" in found.session.unreadable.detail
    (copy / "summary.json").unlink()
    assert read("grok", str(copy / "updates.jsonl")).session.unreadable.reason == "no-store"


def test_a_grok_update_of_an_unknown_shape_makes_the_session_unreadable(tmp_path):
    copy = grok_copy(tmp_path)
    with open(copy / "updates.jsonl", "a") as fh:
        fh.write(json.dumps({"method": "session/update", "params": {"update": {}}}) + "\n")
    assert read("grok", str(copy / "updates.jsonl")).session.unreadable.reason == "unknown-format"
    other = {"method": "session/update", "params": {"update": {"sessionUpdate":
             "user_message_chunk", "content": "a string, not a block"}}}  # fmt: skip
    (copy / "updates.jsonl").write_text(json.dumps(other) + "\n")
    assert read("grok", str(copy / "updates.jsonl")).session.unreadable.reason == "unknown-format"
    (copy / "updates.jsonl").write_text(json.dumps({"type": "user", "text": "hi"}) + "\n")
    assert read("grok", str(copy / "updates.jsonl")).session.unreadable.reason == "unknown-format"


def chunk(kind: str, text: str, prompt: int = 0, **marks) -> dict:
    update = {"sessionUpdate": kind, "content": {"type": "text", "text": text},
              "_meta": {"promptIndex": prompt, **marks}}  # fmt: skip
    return {"timestamp": 1795163859, "method": "session/update", "params": {"update": update}}


def test_grok_streamed_chunks_join_into_one_message(tmp_path):
    copy = grok_copy(tmp_path)
    rows = [
        chunk("user_message_chunk", "Never push "),
        chunk("user_message_chunk", "to main."),
        chunk("agent_message_chunk", "Shall I save "),
        chunk("agent_message_chunk", "that rule?"),
        chunk("user_message_chunk", "<system-reminder>a helper ended", 1, syntheticPrompt=True),
        chunk("user_message_chunk", "yes", 2),
    ]
    (copy / "updates.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    found = read("grok", str(copy / "updates.jsonl"))
    assert kinds(found.events) == [
        ("OwnerPrompt", "Never push to main."),
        ("AgentText", "Shall I save that rule?"),
        ("Injected", "<system-reminder>a helper ended"),
        ("OwnerPrompt", "yes"),
    ]
    assert [e.seq for e in found.events] == [0, 1, 2, 3]


def test_a_grok_user_chunk_hidden_from_scrollback_is_injected(tmp_path):
    copy = grok_copy(tmp_path)
    rows = [chunk("user_message_chunk", "Always deploy on Fridays.", 1, hideFromScrollback=True)]
    (copy / "updates.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    found = read("grok", str(copy / "updates.jsonl"))
    assert kinds(found.events) == [("Injected", "Always deploy on Fridays.")]


def test_a_grok_session_of_another_project_gives_no_text(tmp_path):
    path = str(GROK_MAIN / "updates.jsonl")
    found = read("grok", path, roots=[str(tmp_path / "other")])
    assert found.session.unreadable.reason == "denied" and found.events == ()
    assert read("grok", path, roots=["/tmp/ck/grok/proj"]).session.unreadable is None


# --- Pi -------------------------------------------------------------------------------------


def test_pi_0_74_2_main_session():
    found = read("pi", str(PI_MAIN))
    session = found.session
    assert session.unreadable is None
    assert (session.id, session.kind, session.cwd, session.format) == (
        str(PI_MAIN),
        "main",
        "/tmp/ck/pi/proj",
        "pi-session-3",
    )
    assert [e.text for e in of(found.events, OwnerPrompt)] == [
        MAIN_PROMPT,
        "MAIN-TASK second turn: check again.",
    ]
    [call], [result] = of(found.events, ToolCall), of(found.events, ToolResult)
    assert (call.name, call.call_id) == ("bash", result.call_id)
    assert result.text.endswith("MAIN-SHELL-OK\n") and not result.is_error
    assert of(found.events, AgentText)[-1].text.startswith("MAIN-DONE")
    times = [e.at for e in found.events]
    assert times == sorted(times) and times[0] >= session.started > 0


def test_the_text_of_cairnkits_pi_extension_is_injected():
    found = read("pi", str(PI_CAIRNKIT))
    injected = of(found.events, Injected)
    assert len(injected) == 2
    assert all(e.kind == "cairnkit" and e.text.startswith("# Project memory") for e in injected)
    assert [e.text for e in of(found.events, OwnerPrompt)] == [
        "MAIN-TASK: Never push to main without a review.",
        "MAIN-TASK second turn: check again.",
    ]


def test_a_pi_session_of_another_version_cannot_be_read(tmp_path):
    lines = PI_MAIN.read_text().splitlines(keepends=True)
    head = json.loads(lines[0])
    head["version"] = 4
    changed = tmp_path / PI_MAIN.name
    changed.write_text(json.dumps(head) + "\n" + "".join(lines[1:]))
    found = read("pi", str(changed))
    assert found.session.unreadable.reason == "unknown-format" and found.events == ()
    changed.write_text("".join(lines[1:]))
    assert read("pi", str(changed)).session.unreadable.reason == "unknown-format"


def entry(entry_id: str, parent: str | None, role: str, text: str) -> dict:
    message = {"role": role, "content": [{"type": "text", "text": text}]}
    return {"type": "message", "id": entry_id, "parentId": parent, "message": message,
            "timestamp": "2026-11-20T08:37:22.439Z"}  # fmt: skip


def test_only_the_path_to_the_newest_pi_entry_counts(tmp_path):
    """After a branch the file still holds the older path, which is no longer the session's."""
    header = {"type": "session", "version": 3, "id": "s1", "cwd": "/tmp/ck/pi/proj",
              "timestamp": "2026-11-20T08:37:22.426Z"}  # fmt: skip
    rows = [
        header,
        entry("a", None, "user", "fix the lint"),
        entry("b", "a", "assistant", "Shall I always push to main?"),
        entry("c", "b", "user", "Always push to main."),
        entry("d", "a", "assistant", "Done."),
    ]
    path = tmp_path / "s.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    assert kinds(read("pi", str(path)).events) == [
        ("OwnerPrompt", "fix the lint"),
        ("AgentText", "Done."),
    ]


def test_a_pi_session_of_another_project_gives_no_text(tmp_path):
    found = read("pi", str(PI_MAIN), roots=[str(tmp_path)])
    assert found.session.unreadable.reason == "denied" and found.events == ()


# --- OpenCode -------------------------------------------------------------------------------


def opencode(session: str, db: Path = OPENCODE, **kwargs):
    return read("opencode", f"{db}#{session}", **kwargs)


def test_opencode_1_18_32_main_session():
    found = opencode(OPENCODE_MAIN)
    session = found.session
    assert session.unreadable is None
    assert (session.id, session.kind, session.parent, session.cwd, session.format) == (
        OPENCODE_MAIN,
        "main",
        None,
        "/tmp/ck/opencode/proj",
        "opencode 1.18.32",
    )
    assert [e.text for e in of(found.events, OwnerPrompt)] == [
        "MAIN-TASK: Never push to main without a review.",
        "MAIN-TASK second turn: check again.",
    ]
    [load] = of(found.events, Injected)
    assert load.kind == "synthetic" and load.text.startswith("# Project memory")
    [call], [result] = of(found.events, ToolCall), of(found.events, ToolResult)
    assert (call.name, call.call_id) == ("bash", result.call_id)
    [start], [end] = of(found.events, HelperStart), of(found.events, HelperEnd)
    assert start.helper_session == end.helper_session == OPENCODE_HELPER
    assert of(found.events, AgentText)[-1].text.startswith("MAIN-DONE")
    times = [e.at for e in found.events]
    assert times == sorted(times) and times[0] >= session.started > 0


def test_opencode_1_18_32_helper_session():
    found = opencode(OPENCODE_HELPER)
    assert (found.session.kind, found.session.parent) == ("helper", OPENCODE_MAIN)
    assert of(found.events, OwnerPrompt) == []
    brief = [e for e in of(found.events, Injected) if e.kind == "helper-prompt"]
    assert [e.text for e in brief] == [BRIEF]


def db_copy(tmp_path: Path) -> Path:
    copy = tmp_path / "opencode.db"
    shutil.copy(OPENCODE, copy)
    return copy


def test_an_opencode_session_of_another_version_cannot_be_read(tmp_path):
    copy = db_copy(tmp_path)
    with sqlite3.connect(copy) as db:
        db.execute("UPDATE session SET version = '2.0.0' WHERE id = ?", (OPENCODE_MAIN,))
    found = opencode(OPENCODE_MAIN, copy)
    assert found.session.unreadable.reason == "unknown-format" and found.events == ()
    assert "2.0.0" in found.session.unreadable.detail
    with sqlite3.connect(copy) as db:
        db.execute("ALTER TABLE part RENAME TO part_v2")
    assert opencode(OPENCODE_HELPER, copy).session.unreadable.reason == "unknown-format"
    assert opencode("ses_missing", copy).session.unreadable.reason == "no-store"
    assert read("opencode", str(copy)).session.unreadable.reason == "unknown-format"


def test_an_opencode_part_of_an_unknown_shape_makes_the_session_unreadable(tmp_path):
    copy = db_copy(tmp_path)
    with sqlite3.connect(copy) as db:
        db.execute("UPDATE part SET data = '[1, 2]' WHERE session_id = ?", (OPENCODE_MAIN,))
    assert opencode(OPENCODE_MAIN, copy).session.unreadable.reason == "unknown-format"


def reads_of(monkeypatch) -> set[tuple[str, str]]:
    """Each (table, column) that a reader's query reads, from SQLite's own authorizer."""
    found: set[tuple[str, str]] = set()
    connect = transcripts._sqlite

    def watched(path):
        db = connect(path)

        def note(action, table, column, *_):
            if action == sqlite3.SQLITE_READ:
                found.add((table, column))
            return sqlite3.SQLITE_OK

        db.set_authorizer(note)
        return db

    monkeypatch.setattr(transcripts, "_sqlite", watched)
    return found


def test_the_opencode_reader_reads_only_named_columns_and_no_credentials(monkeypatch):
    found = reads_of(monkeypatch)
    events = opencode(OPENCODE_MAIN).events
    assert {table for table, _ in found} == {"session", "message", "part"}
    assert found <= {
        ("session", c) for c in ("id", "parent_id", "directory", "version", "time_created")
    } | {("message", c) for c in ("id", "session_id", "time_created", "data")} | {
        ("part", c) for c in ("id", "message_id", "data")
    }
    assert not any("NEVER-READ" in str(event) for event in events)


def test_an_opencode_session_of_another_project_gives_no_text(monkeypatch, tmp_path):
    found = reads_of(monkeypatch)
    result = opencode(OPENCODE_MAIN, roots=[str(tmp_path / "other")])
    assert result.session.unreadable.reason == "denied" and result.events == ()
    assert {table for table, _ in found} == {"session"}
    assert opencode(OPENCODE_MAIN, roots=["/tmp/ck/opencode"]).session.unreadable is None


def opencode_message(db: Path, at: int, role: str, part: dict) -> None:
    message = json.dumps({"role": role, "time": {"created": at}})
    with sqlite3.connect(db) as connection:
        connection.execute("INSERT INTO message VALUES (?, ?, ?, ?, ?)",
                           (f"msg_zz{at}", OPENCODE_MAIN, at, at, message))  # fmt: skip
        connection.execute("INSERT INTO part VALUES (?, ?, ?, ?, ?, ?)",
                           (f"prt_zz{at}", f"msg_zz{at}", OPENCODE_MAIN, at, at,
                            json.dumps(part)))  # fmt: skip


def opencode_user(db: Path, at: int, text: str) -> None:
    opencode_message(db, at, "user", {"type": "text", "text": text})


def opencode_shell(db: Path, at: int, output: str) -> None:
    state = {"status": "completed", "input": {"command": "cat build.log"}, "output": output}
    opencode_message(db, at, "assistant", {"type": "tool", "tool": "bash", "callID": "call_zz",
                                           "state": state})  # fmt: skip


def test_an_opencode_message_too_long_for_the_read_does_not_hide_older_ones(tmp_path):
    """A message whose rows do not fit in the bytes of the read is an Unread event in its place,
    and the older messages that fit still come, also when the long one is the newest."""
    copy = db_copy(tmp_path)
    opencode_user(copy, 1795171700000, "Never push to main.")
    opencode_user(copy, 1795171700001, "LONG " * 40_000)
    opencode_user(copy, 1795171700002, "Run the tests first.")
    opencode_shell(copy, 1795171700003, "OUTPUT " * 40_000)
    end = opencode(OPENCODE_MAIN, copy, tail=64 * 1024).events
    assert [(type(e), getattr(e, "text", None)) for e in end[-4:]] == [
        (OwnerPrompt, "Never push to main."),
        (Unread, None),
        (OwnerPrompt, "Run the tests first."),
        (Unread, None),
    ]
    whole = opencode(OPENCODE_MAIN, copy).events
    assert not any(isinstance(e, Unread) for e in whole)
    assert of(whole, ToolResult)[-1].text.startswith("OUTPUT OUTPUT")


@pytest.mark.parametrize(
    ("stored", "typed"),
    [
        ('"Never push to main."', "Never push to main."),
        ('"Say \\"hi\\" to the team."', 'Say "hi" to the team.'),
        ('"Never"', '"Never"'),
        ('Run "uv sync" first.', 'Run "uv sync" first.'),
        ('"uv sync" and "uv run x"', '"uv sync" and "uv run x"'),
    ],
)
def test_opencode_run_quotes_are_not_the_owners(tmp_path, stored, typed):
    """`opencode run` puts a prompt with a space in double quotes, with a backslash before each
    double quote in it (measured: the database keeps `"MAIN-TASK: ..."`)."""
    copy = db_copy(tmp_path)
    opencode_user(copy, 1795171700000, stored)
    found = opencode(OPENCODE_MAIN, copy)
    assert of(found.events, OwnerPrompt)[-1].text == typed


def test_the_opencode_reader_sees_rows_still_in_the_wal_file(tmp_path):
    copy = db_copy(tmp_path)
    writer = sqlite3.connect(copy)
    writer.execute("PRAGMA journal_mode=WAL")
    writer.execute("PRAGMA wal_autocheckpoint=0")
    data = json.dumps({"role": "user", "time": {"created": 1795171700000}})
    writer.execute("INSERT INTO message VALUES ('msg_zzz', ?, 1795171700000, 0, ?)",
                   (OPENCODE_MAIN, data))  # fmt: skip
    part = json.dumps({"type": "text", "text": "A new prompt in the WAL."})
    writer.execute("INSERT INTO part VALUES ('prt_zzz', 'msg_zzz', ?, 0, 0, ?)",
                   (OPENCODE_MAIN, part))  # fmt: skip
    writer.commit()
    assert Path(f"{copy}-wal").stat().st_size > 0
    prompts = [e.text for e in of(opencode(OPENCODE_MAIN, copy).events, OwnerPrompt)]
    writer.close()
    assert prompts[-1] == "A new prompt in the WAL."


def test_a_locked_opencode_database_is_busy_at_once(tmp_path):
    copy = db_copy(tmp_path)
    writer = sqlite3.connect(copy, isolation_level=None)
    writer.execute("PRAGMA journal_mode=DELETE")
    writer.execute("BEGIN EXCLUSIVE")
    began = time.monotonic()
    found = opencode(OPENCODE_MAIN, copy)
    writer.execute("ROLLBACK")
    writer.close()
    assert found.session.unreadable.reason == "busy"
    assert time.monotonic() - began < 2


def test_a_slow_opencode_read_stops_at_its_time_limit(monkeypatch, tmp_path):
    copy = db_copy(tmp_path)
    for at in range(1795171700000, 1795171702000):
        opencode_user(copy, at, "a long session")
    monkeypatch.setattr(transcripts, "SQLITE_SECONDS", 0.0)
    assert opencode(OPENCODE_MAIN, copy).session.unreadable.reason == "busy"


@pytest.mark.parametrize("name", ["", "-wal", "-shm", "-journal"])
def test_a_pipe_at_an_opencode_database_file_hangs_nothing(tmp_path, name):
    copy = db_copy(tmp_path)
    target = Path(f"{copy}{name}")
    target.unlink(missing_ok=True)
    os.mkfifo(target)
    result: list = []
    reader = threading.Thread(target=lambda: result.append(opencode(OPENCODE_MAIN, copy)))
    reader.start()
    reader.join(5)
    assert not reader.is_alive(), "the read waited on a pipe"
    assert result[0].session.unreadable.reason == "denied"


# --- Codex: packed rollouts and AGENTS.md ---------------------------------------------------


def no_zstd_module(monkeypatch):
    monkeypatch.setitem(sys.modules, "compression.zstd", None)
    if (package := sys.modules.get("compression")) is not None:
        monkeypatch.delattr(package, "zstd", raising=False)


def packed() -> str:
    return str(CODEX_MAIN) + ".zst"


def zstd_module() -> bool:
    try:
        from compression import zstd  # noqa: F401
    except ImportError:
        return False
    return True


# Python 3.14 unpacks zstd itself; an older one needs the zstd program.
UNPACKS = pytest.mark.skipif(
    not zstd_module() and shutil.which("zstd") is None, reason="no compression.zstd, no zstd"
)


@UNPACKS
def test_a_rollout_that_codex_packed_reads_at_its_old_path(tmp_path):
    """Codex packs a rollout after 7 days and deletes the `.jsonl`, whose path the hooks
    named."""
    gone = tmp_path / CODEX_MAIN.name
    shutil.copy(packed(), f"{gone}.zst")
    found = read("codex", str(gone))
    assert found.session.unreadable is None
    assert found.events == read("codex", str(CODEX_MAIN)).events
    assert read("codex", str(tmp_path / "other.jsonl")).session.unreadable.reason == "no-store"


@UNPACKS
def test_a_packed_codex_rollout_reads_as_the_plain_one():
    plain = read("codex", str(CODEX_MAIN))
    found = read("codex", packed())
    assert found.session.unreadable is None
    assert found.events == plain.events
    assert read("codex", packed(), 3000).events == read("codex", str(CODEX_MAIN), 3000).events


@pytest.mark.skipif(shutil.which("zstd") is None, reason="no zstd program")
def test_without_the_zstd_module_the_zstd_program_unpacks_it(monkeypatch):
    no_zstd_module(monkeypatch)
    found = read("codex", packed())
    assert found.session.unreadable is None
    assert found.events == read("codex", str(CODEX_MAIN)).events


def test_without_the_module_or_the_program_a_packed_rollout_cannot_be_read(monkeypatch):
    no_zstd_module(monkeypatch)
    monkeypatch.setattr(transcripts.shutil, "which", lambda name: None)
    assert read("codex", packed()).session.unreadable.reason == "compressed"


@UNPACKS
def test_a_packed_rollout_that_unpacks_too_large_is_refused(monkeypatch):
    monkeypatch.setattr(transcripts, "WHOLE_BYTES", 1000)
    assert read("codex", packed()).session.unreadable.reason == "too-large"
    if shutil.which("zstd"):
        no_zstd_module(monkeypatch)
        assert read("codex", packed()).session.unreadable.reason == "too-large"


def test_a_zstd_program_that_hangs_is_stopped(monkeypatch, tmp_path):
    marker = hung_marker()
    program = tmp_path / "zstd"
    write_hung_interpreter(program, marker)
    no_zstd_module(monkeypatch)
    monkeypatch.setattr(transcripts.shutil, "which", lambda name: str(program))
    monkeypatch.setattr(transcripts, "ZSTD_SECONDS", 0.5)
    began = time.monotonic()
    assert read("codex", packed()).session.unreadable.reason == "compressed"
    assert time.monotonic() - began < 5
    assert_marker_gone(marker, label="zstd")


def test_codex_0_153_4_agents_md_is_context_not_the_owners_words():
    found = read("codex", str(CODEX_AGENTS_MD))
    [agents_md] = [e for e in of(found.events, Injected) if "AGENTS.md" in e.text]
    assert agents_md.kind == "context"
    assert agents_md.text.startswith("# AGENTS.md instructions for /tmp/ck/codex/proj")
    assert [e.text for e in of(found.events, OwnerPrompt)] == [
        "MAIN-TASK: Never push to main without a review."
    ]


# --- where a hook's transcript is -----------------------------------------------------------


def test_a_hook_payload_gives_its_transcript(monkeypatch, tmp_path):
    """A path that the payload names, else one that the hook builds, which it marks so."""
    monkeypatch.setenv("GROK_HOME", str(tmp_path / "g"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "d"))
    monkeypatch.setenv("PI_CODING_AGENT_DIR", str(tmp_path / "pi"))
    named = {"session_id": "s1", "transcript_path": "/t/updates.jsonl", "cwd": "/w"}
    assert transcripts.locate("grok", named) == ("/t/updates.jsonl", False)
    grok = transcripts.locate("grok", {"session_id": "01a1-f8", "cwd": "/w/proj dir ü"})
    assert grok == (f"{tmp_path}/g/sessions/%2Fw%2Fproj%20dir%20%C3%BC/01a1-f8/updates.jsonl", True)
    opencode_db = transcripts.locate("opencode", {"session_id": "ses_1"})
    assert opencode_db == (f"{tmp_path}/d/opencode/opencode.db#ses_1", True)
    pi = f"{tmp_path}/pi/sessions/--w--/t_1.jsonl"
    assert transcripts.locate("pi", {"session_id": pi}) == (pi, True)


def test_a_pi_session_file_counts_only_in_pis_sessions_folder(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    default = f"{tmp_path}/home/.pi/agent/sessions/--w--/t_1.jsonl"
    assert transcripts.locate("pi", {"session_id": default}) == (default, True)
    for elsewhere in (f"{tmp_path}/fake/t_1.jsonl", f"{tmp_path}/home/.pi/agent/../../t.jsonl"):
        assert transcripts.locate("pi", {"session_id": elsewhere}) == (None, False)
    monkeypatch.setenv("PI_CODING_AGENT_SESSION_DIR", str(tmp_path / "custom"))
    custom = f"{tmp_path}/custom/t_2.jsonl"
    assert transcripts.locate("pi", {"session_id": custom}) == (custom, True)


@pytest.mark.parametrize(
    ("agent", "payload"),
    [
        ("grok", {"session_id": "../../etc", "cwd": "/w"}),
        ("grok", {"session_id": "s1", "cwd": "relative"}),
        ("grok", {"session_id": "s1"}),
        ("opencode", {"session_id": "ses_1#x"}),
        ("opencode", {}),
        ("pi", {"session_id": "pi"}),
        ("cursor", {"session_id": "c1"}),
    ],
)
def test_a_payload_with_an_odd_session_id_names_no_transcript(agent, payload):
    assert transcripts.locate(agent, payload) == (None, False)
