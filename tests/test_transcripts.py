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
