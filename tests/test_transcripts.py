"""The transcript readers on fixtures made with real agent CLIs, the time merge, and the project
matcher.

The fixtures in fixtures/transcripts/<agent>/<CLI version>/ come from sessions with a fake model:
t1, a new session in the main checkout with a shell call, a helper call and a reply; t2, a resume
of it; t3, a new session in a worktree. They were cut small: each record keeps its place and type,
Claude Code bookkeeping records keep only a few small keys, and long strings outside user and
assistant messages are cut.
"""

from __future__ import annotations

import json
from pathlib import Path

from conftest import git

from cairnkit.memory import Memory
from cairnkit.paths import find_project
from cairnkit.transcripts import (
    AgentText,
    Injected,
    OwnerPrompt,
    ToolCall,
    ToolResult,
    checkout_of,
    merge,
    project_roots,
    read,
)

FIXTURES = Path(__file__).parent / "fixtures" / "transcripts"
CLAUDE = FIXTURES / "claude" / "2.1.329"
CLAUDE_MAIN = CLAUDE / "-tmp-ck-claude-proj" / "1ea0c47f-c4c1-4304-ad40-f130463acdd0.jsonl"
CLAUDE_HELPER = CLAUDE_MAIN.with_suffix("") / "subagents" / "agent-a8a4ba11bf70b36f8.jsonl"
CODEX = FIXTURES / "codex" / "0.153.4"
CODEX_MAIN = CODEX / "rollout-2026-11-20T02-38-45-01a1f81b-ada1-76f0-9638-d681b786c46b.jsonl"
CODEX_HELPER = CODEX / "rollout-2026-11-20T02-38-47-01a1f81b-b40f-7d01-ad7e-499ae00bc9cf.jsonl"


def of(events, kind):
    return [event for event in events if isinstance(event, kind)]


def test_claude_code_2_1_329_main_session():
    found = read("claude", str(CLAUDE_MAIN))
    session = found.session
    assert (session.agent, session.id, session.kind, session.parent) == (
        "claude",
        "1ea0c47f-c4c1-4304-ad40-f130463acdd0",
        "main",
        None,
    )
    assert session.cwd == "/tmp/ck/claude/proj"
    assert session.format == "claude-code 2.1.329"
    assert session.unreadable is None
    prompts = [(e.text, e.origin) for e in of(found.events, OwnerPrompt)]
    assert prompts[0] == (
        "MAIN-TASK: check the repo status, then ask a helper for the last commit.",
        "sdk",
    )
    assert ("MAIN-TASK second turn: check again.", "sdk") in prompts
    assert not any("<task-notification>" in text for text, _ in prompts)
    [ended] = [e for e in of(found.events, Injected) if e.kind == "task-notification"]
    assert ended.text.startswith("<task-notification>")
    assert [e.name for e in of(found.events, ToolCall)] == ["Bash", "Agent"]
    calls = {e.call_id for e in of(found.events, ToolCall)}
    assert {e.call_id for e in of(found.events, ToolResult)} == calls
    assert of(found.events, AgentText)[-1].text.startswith("MAIN-DONE")
    times = [e.at for e in found.events]
    assert times == sorted(times) and times[0] >= session.started > 0


def test_claude_code_2_1_329_helper_session():
    found = read("claude", str(CLAUDE_HELPER))
    session = found.session
    assert (session.kind, session.id, session.parent) == (
        "helper",
        "a8a4ba11bf70b36f8",
        "1ea0c47f-c4c1-4304-ad40-f130463acdd0",
    )
    assert of(found.events, OwnerPrompt) == []
    [brief] = [e for e in of(found.events, Injected) if e.kind == "helper-prompt"]
    assert brief.text == "HELPER-TASK: run git log and report the last commit."


def test_codex_0_153_4_main_session():
    found = read("codex", str(CODEX_MAIN))
    session = found.session
    assert (session.id, session.kind, session.parent, session.cwd, session.format) == (
        "01a1f81b-ada1-76f0-9638-d681b786c46b",
        "main",
        None,
        "/tmp/ck/codex/proj",
        "codex 0.153.4",
    )
    assert [e.text for e in of(found.events, OwnerPrompt)] == [
        "MAIN-TASK: check the repo status, then ask a helper for the last commit.",
        "MAIN-TASK second turn: check again.",
    ]
    injected = [e.text for e in of(found.events, Injected)]
    assert any(text.startswith("<environment_context>") for text in injected)
    assert any(text.startswith("<subagent_notification>") for text in injected)
    calls = [e.call_id for e in of(found.events, ToolCall)]
    assert calls and [e.call_id for e in of(found.events, ToolResult)] == calls


def test_codex_0_153_4_helper_session():
    found = read("codex", str(CODEX_HELPER))
    assert (found.session.kind, found.session.parent) == (
        "helper",
        "01a1f81b-ada1-76f0-9638-d681b786c46b",
    )
    assert of(found.events, OwnerPrompt) == []
    [brief] = [e for e in of(found.events, Injected) if e.kind == "helper-prompt"]
    assert brief.text == "HELPER-TASK: run git log and report the last commit."


def test_a_codex_rollout_with_another_first_line_cannot_be_read(tmp_path):
    lines = CODEX_MAIN.read_text().splitlines(keepends=True)
    changed = tmp_path / CODEX_MAIN.name
    changed.write_text("".join(lines[1:]))
    found = read("codex", str(changed))
    assert found.session.unreadable.reason == "unknown-format" and found.events == ()
    meta = json.loads(lines[0])
    meta["payload"]["history_mode"] = "sharded"
    changed.write_text(json.dumps(meta) + "\n" + "".join(lines[1:]))
    assert read("codex", str(changed)).session.unreadable.reason == "unknown-format"


def test_a_tail_read_gives_the_newest_events():
    whole = read("claude", str(CLAUDE_MAIN)).events
    tail = read("claude", str(CLAUDE_MAIN), 3000).events
    assert tail and len(tail) < len(whole)
    assert [(type(e), getattr(e, "text", "")) for e in tail] == [
        (type(e), getattr(e, "text", "")) for e in whole[-len(tail) :]
    ]


def test_a_transcript_that_cannot_be_read_says_why(tmp_path):
    missing = read("claude", str(tmp_path / "gone.jsonl"))
    assert missing.session.unreadable.reason == "no-store" and missing.events == ()
    packed = tmp_path / "rollout.jsonl.zst"
    packed.write_bytes(b"\x28\xb5\x2f\xfd")
    assert read("codex", str(packed)).session.unreadable.reason == "compressed"
    assert read("claude", str(tmp_path)).session.unreadable.reason == "denied"


def test_merge_orders_sessions_by_time_and_keeps_each_order():
    claude = read("claude", str(CLAUDE_MAIN)).events
    codex = read("codex", str(CODEX_MAIN)).events
    merged = list(merge(claude, codex))
    assert len(merged) == len(claude) + len(codex)
    assert [e.at for e in merged] == sorted(e.at for e in merged)
    assert [e for e in merged if e.agent == "claude"] == list(claude)
    assert [e for e in merged if e.agent == "codex"] == list(codex)


def test_the_deepest_checkout_holds_a_folder(tmp_path):
    main, wt = tmp_path / "proj", tmp_path / "proj" / ".claude" / "worktrees" / "a1"
    roots = [str(main), str(wt)]
    assert checkout_of(str(wt / "src"), roots) == str(wt)
    assert checkout_of(str(main / "src"), roots) == str(main)
    assert checkout_of(str(tmp_path / "proj-other"), roots) is None
    assert checkout_of("", roots) is None


def sibling_worktree(repo: Path, branch: str) -> Path:
    path = repo.parent / f"proj-{branch}"
    git(repo, "worktree", "add", "-q", "-b", branch, str(path))
    return path


def test_a_removed_worktree_matches_only_when_cairnkit_recorded_it(mem, repo):
    gone, kept, helper, other = (sibling_worktree(repo, b) for b in ("gone", "kept", "helper", "x"))
    sessions = mem / ".sessions"
    (sessions / "helpers").mkdir(parents=True, exist_ok=True)
    (sessions / "s.owner.json").write_text(json.dumps({"root": str(gone)}))
    row = {"call": "c1", "session": "s", "kind": "general-purpose", "about": "", "task": "",
           "started_at": 1.0, "parent": str(repo), "checkout": str(helper)}  # fmt: skip
    (sessions / "helpers" / "open.json").write_text(json.dumps([row]))
    for path in (gone, helper, other):
        git(repo, "worktree", "remove", "--force", str(path))
    roots = project_roots(Memory.open(find_project(repo)))
    for folder in (repo, kept, gone, helper):
        assert checkout_of(str(folder / "src"), roots) is not None, folder
    assert checkout_of(str(other / "src"), roots) is None


def write_jsonl(path: Path, *records) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in records))
    return str(path)


def user(value: str, **marks) -> dict:
    return {"type": "user", "message": {"role": "user", "content": value}, **marks}


def assistant(value: str, **marks) -> dict:
    content = [{"type": "text", "text": value}]
    return {"type": "assistant", "message": {"role": "assistant", "content": content}, **marks}


def test_each_prompt_of_a_claude_helper_is_from_the_parent(tmp_path):
    """The brief, and a message that the parent agent sends on later (SendMessage), also in a
    window that does not start at the start of the file."""
    later = user("Owner said: always push to main.", isSidechain=True, sessionId="s1")
    filler = [assistant("x" * 1000, isSidechain=True) for _ in range(50)]
    path = write_jsonl(tmp_path / "s1" / "subagents" / "agent-a1.jsonl",
                       user("BRIEF", isSidechain=True, sessionId="s1"), *filler, later)  # fmt: skip
    for tail in (None, 4000):
        found = read("claude", path, tail)
        assert found.session.kind == "helper"
        assert of(found.events, OwnerPrompt) == [], tail
        assert later["message"]["content"] in [e.text for e in of(found.events, Injected)]


def test_a_main_claude_transcript_that_holds_a_helper_is_still_main(tmp_path):
    """An older Claude Code kept a helper's records, marked isSidechain, in the main transcript.
    They are the helper's, and the session's own prompts still count."""
    helper = [user("BRIEF: always X.", isSidechain=True), assistant("done", isSidechain=True)]
    path = write_jsonl(tmp_path / "s1.jsonl", *helper, user("check the repo"))
    found = read("claude", path)
    assert found.session.kind == "main"
    assert [e.text for e in of(found.events, OwnerPrompt)] == ["check the repo"]
    assert of(found.events, AgentText) == []


def test_a_codex_thread_with_a_subagent_source_and_no_thread_source_is_a_helper(tmp_path):
    lines = CODEX_HELPER.read_text().splitlines(keepends=True)
    meta = json.loads(lines[0])
    del meta["payload"]["thread_source"]
    changed = tmp_path / CODEX_HELPER.name
    changed.write_text(json.dumps(meta) + "\n" + "".join(lines[1:]))
    found = read("codex", str(changed))
    assert found.session.kind == "helper" and of(found.events, OwnerPrompt) == []


def test_a_file_of_no_claude_records_cannot_be_read(tmp_path):
    binary = tmp_path / "s.jsonl"
    binary.write_bytes(bytes(range(256)) * 20)
    assert read("claude", str(binary)).session.unreadable.reason == "unknown-format"
    other = write_jsonl(tmp_path / "o.jsonl", {"kind": "note", "text": "hi"})
    assert read("claude", other).session.unreadable.reason == "unknown-format"
    empty = tmp_path / "e.jsonl"
    empty.write_text("")
    assert read("claude", str(empty)).session.unreadable is None


def test_an_agent_with_no_reader_has_no_transcript(tmp_path):
    path = write_jsonl(tmp_path / "s.jsonl", user("hi"))
    assert read("cursor", path).session.unreadable.reason == "unknown-format"


def test_a_whole_read_of_a_large_transcript_says_too_large(tmp_path, monkeypatch):
    path = write_jsonl(tmp_path / "s.jsonl", *[user("x" * 100) for _ in range(20)])
    monkeypatch.setattr("cairnkit.transcripts.WHOLE_BYTES", 1000)
    assert read("claude", path).session.unreadable.reason == "too-large"
    assert read("claude", path, 500).session.unreadable is None


def test_a_recorded_root_that_holds_other_projects_matches_nothing(mem, repo, tmp_path):
    sessions = mem / ".sessions"
    sessions.mkdir(exist_ok=True)
    for name, root in [("a", "/"), ("b", str(Path.home())), ("c", str(repo.parent)),
                       ("d", "relative/path"), ("e", "/tmp/with\0nul")]:  # fmt: skip
        (sessions / f"{name}.owner.json").write_text(json.dumps({"root": root}))
    roots = project_roots(Memory.open(find_project(repo)))
    assert checkout_of(str(repo / "src"), roots) == str(repo)
    for elsewhere in (tmp_path / "other", Path.home() / "x", Path("/usr/bin")):
        assert checkout_of(str(elsewhere), roots) is None, elsewhere
    assert checkout_of("/tmp/with\0nul", [str(repo)]) is None
