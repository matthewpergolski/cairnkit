"""Pi, OpenCode and Grok Build get the memory with no tracked file and no manual step."""

from __future__ import annotations

import io
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from conftest import add_worktree, git

from cairnkit import adapters, hooks_cmd, install_source
from cairnkit.cli import main
from cairnkit.install_source import Source
from cairnkit.paths import find_project


def _install(repo, *names):
    for name in names:
        assert main(["hooks", "install", "--agent", name]) == 0


def test_each_adapter_writes_an_untracked_file(repo, mem):
    _install(repo, "pi", "opencode", "grok")
    assert "cairnkit" in (repo / ".pi" / "extensions" / "cairnkit.ts").read_text()
    assert "session.created" in (repo / ".opencode" / "plugins" / "cairnkit.js").read_text()
    grok = json.loads((repo / ".grok" / "hooks" / "cairnkit.json").read_text())
    assert {"SessionStart", "Stop", "PostToolUse", "PostToolUseFailure"} <= set(grok["hooks"])
    assert git(repo, "status", "--porcelain") == ""


def test_a_second_install_changes_nothing(repo, mem, capsys):
    _install(repo, "pi")
    capsys.readouterr()
    _install(repo, "pi")
    assert "Already installed" in capsys.readouterr().out


def test_uninstall_removes_each_generated_file(repo, mem):
    _install(repo, "pi", "opencode", "grok")
    assert main(["hooks", "uninstall"]) == 0
    assert not (repo / ".pi" / "extensions" / "cairnkit.ts").exists()
    assert not (repo / ".opencode" / "plugins" / "cairnkit.js").exists()
    assert not (repo / ".grok" / "hooks" / "cairnkit.json").exists()


def test_a_foreign_file_is_kept(repo, mem, capsys):
    path = repo / ".pi" / "extensions" / "cairnkit.ts"
    path.parent.mkdir(parents=True)
    path.write_text("mine")
    _install(repo, "pi")
    assert path.read_text() == "mine"
    assert "not ours" in capsys.readouterr().out


def test_refresh_rewrites_a_generated_file(repo, mem):
    _install(repo, "pi")
    path = repo / ".pi" / "extensions" / "cairnkit.ts"
    path.write_text(path.read_text() + "// old\n")
    assert main(["init", "--refresh"]) == 0
    assert "// old" not in path.read_text()


def test_grok_is_not_connected_twice(repo, mem, monkeypatch):
    names = {"grok", "claude"}
    monkeypatch.setattr(adapters.shutil, "which", lambda name: name if name in names else None)
    project = __import__("cairnkit.paths", fromlist=["find_project"]).find_project()
    assert hooks_cmd.to_connect(project) == ["claude", "grok"]
    names.discard("claude")
    assert hooks_cmd.to_connect(project) == ["grok"]
    names.add("cursor-agent")  # Grok runs a Cursor hook file only when a setting asks for it.
    assert hooks_cmd.to_connect(project) == ["cursor", "grok"]
    names.add("claude")
    assert hooks_cmd.to_connect(project) == ["claude", "cursor", "grok"]
    # A record that names Claude and not Grok says that Grok was left out, until a file shows more.
    assert hooks_cmd.to_connect(project, ["claude"]) == ["cursor"]
    _install(repo, "claude")
    assert hooks_cmd.to_connect(project, ["claude"]) == ["cursor", "grok"]
    _install(repo, "grok")  # Claude's file is here, so Grok's own holds only what that lacks
    grok = json.loads((repo / ".grok/hooks/cairnkit.json").read_text())
    assert list(grok["hooks"]) == ["PostCompact"]


@pytest.mark.parametrize("own", ["grok", "claude"])
def test_grok_runs_no_cursor_hook_beside_its_own(repo, mem, capsys, monkeypatch, own):
    add = ["--area", "x", "--basis", "seen", "--source", "session:1"]
    assert main(["add", "A stored fact.", *add]) == 0
    monkeypatch.setenv("GROK_HOOK_EVENT", "x")

    def hook(event, agent):
        payload = {"session_id": "s", "hook_event_name": "PostToolUse", "tool_name": "Read"}
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
        capsys.readouterr()
        assert main(["hook", event, "--agent", agent]) == 0
        return capsys.readouterr().out

    _install(repo, "cursor")
    assert hook("session-start", "cursor")  # its only hook file, so this one must work
    _install(repo, own)
    assert hook("session-start", "cursor") == ""
    assert hook("session-start", own)
    assert hook("after-shell", "cursor") == ""
    assert "A stored fact." in hook("after-shell", own)
    monkeypatch.delenv("GROK_HOOK_EVENT")
    assert hook("session-start", "cursor")  # Cursor itself still gets its hooks


def test_a_cursor_hook_runs_in_grok_when_no_other_file_has_that_hook(
    repo, mem, capsys, monkeypatch
):
    """Grok's file holds only the compaction beside Claude's file, and then Claude's file goes."""
    assert main(["add", "A fact.", "--area", "x", "--basis", "seen", "--source", "session:1"]) == 0
    _install(repo, "cursor", "claude", "grok")
    (repo / ".claude/settings.local.json").unlink()
    assert "session-start" not in (repo / ".grok/hooks/cairnkit.json").read_text()
    monkeypatch.setenv("GROK_HOOK_EVENT", "x")
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"session_id": "s"})))
    capsys.readouterr()
    assert main(["hook", "session-start", "--agent", "cursor"]) == 0
    assert capsys.readouterr().out


def test_grok_gets_the_load_at_the_first_tool_result(repo, mem, capsys, monkeypatch):
    add = ["--area", "x", "--basis", "seen", "--source", "session:1"]
    assert main(["add", "A stored fact.", *add]) == 0
    monkeypatch.setenv("GROK_HOOK_EVENT", "x")

    def hook(event, payload):
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
        capsys.readouterr()
        assert main(["hook", event, "--agent", "claude"]) == 0
        return capsys.readouterr().out

    assert "systemMessage" in hook("session-start", {"session_id": "s"})
    first = {"session_id": "s", "hook_event_name": "PostToolUse", "tool_name": "Read"}
    out = json.loads(hook("after-shell", first))
    assert "A stored fact." in out["hookSpecificOutput"]["additionalContext"]
    assert hook("after-shell", first) == ""


@pytest.mark.parametrize("agent", ["pi", "opencode"])
def test_a_text_adapter_reads_stop_on_stdout_with_exit_zero(repo, mem, capsys, monkeypatch, agent):
    def hook(event):
        monkeypatch.setattr("sys.stdin", io.StringIO('{"session_id": "s"}'))
        capsys.readouterr()
        code = main(["hook", event, "--agent", agent])
        return code, capsys.readouterr().out

    hook("session-start")
    (repo / "README.md").unlink()
    code, out = hook("stop")
    assert code == 0
    assert "README.md" in out


def _ls_remote(calls):
    def fake(args, timeout=3.0):
        calls.append(args)
        if "--tags" in args:
            return "aaa\trefs/tags/9.9.9"
        return "bbb\trefs/heads/dev"

    return fake


def test_stable_takes_the_highest_tag(monkeypatch):
    monkeypatch.setattr(install_source, "git", _ls_remote([]))
    assert install_source.latest(Source("https://x/y.git", "git")).commit == "aaa"


def test_dev_channel_takes_the_dev_branch(monkeypatch):
    monkeypatch.setattr(install_source, "git", _ls_remote([]))
    install_source.set_channel("dev")
    assert install_source.channel() == "dev"
    assert install_source.latest(Source("https://x/y.git", "git")).commit == "bbb"


def test_an_install_pinned_to_dev_follows_dev(monkeypatch):
    monkeypatch.setattr(install_source, "git", _ls_remote([]))
    source = install_source.parse("git+https://x/y.git@dev")
    assert install_source.channel(source) == "dev"
    assert install_source.latest(source).commit == "bbb"


def test_a_saved_channel_wins_over_a_pin():
    install_source.set_channel("stable")
    assert install_source.channel(install_source.parse("git+https://x/y.git@dev")) == "stable"


def _grok_hook(capsys, monkeypatch, event, payload):
    monkeypatch.setenv("GROK_HOOK_EVENT", "x")
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    capsys.readouterr()
    assert main(["hook", event, "--agent", "grok"]) == 0
    return capsys.readouterr().out


def test_grok_with_no_tool_call_gets_the_load_at_stop_once(repo, mem, capsys, monkeypatch):
    add = ["--area", "x", "--basis", "seen", "--source", "session:1"]
    assert main(["add", "A stored fact.", *add]) == 0
    session = {"session_id": "s"}
    _grok_hook(capsys, monkeypatch, "session-start", session)
    out = json.loads(_grok_hook(capsys, monkeypatch, "stop", session))
    assert out["decision"] == "block"
    assert "A stored fact." in out["reason"]
    assert _grok_hook(capsys, monkeypatch, "stop", session) == ""
    first = {"session_id": "s", "hook_event_name": "PostToolUse", "tool_name": "Read"}
    assert _grok_hook(capsys, monkeypatch, "after-shell", first) == ""


def test_a_continued_grok_stop_keeps_the_held_load(repo, mem, capsys, monkeypatch):
    add = ["--area", "x", "--basis", "seen", "--source", "session:1"]
    assert main(["add", "A stored fact.", *add]) == 0
    _grok_hook(capsys, monkeypatch, "session-start", {"session_id": "s"})
    active = {"session_id": "s", "stop_hook_active": True}
    assert _grok_hook(capsys, monkeypatch, "stop", active) == ""
    assert "A stored fact." in _grok_hook(capsys, monkeypatch, "stop", {"session_id": "s"})


def test_the_installed_grok_file_omits_the_session_start_matcher(repo, mem):
    _install(repo, "grok")
    hooks = json.loads((repo / ".grok" / "hooks" / "cairnkit.json").read_text())["hooks"]
    assert {"SessionStart", "Stop", "PostToolUse", "PostToolUseFailure"} <= set(hooks)
    assert "matcher" not in hooks["SessionStart"][0]
    compact = hooks["PostCompact"][0]
    assert "matcher" not in compact
    command = compact["hooks"][0]["command"]
    assert "pre-compact" in command and "--agent grok" in command


def test_a_grok_saved_session_keeps_its_start(repo, mem, capsys, monkeypatch):
    _grok_hook(capsys, monkeypatch, "session-start", {"sessionId": "s", "source": "new"})
    path = mem / ".sessions" / "s.json"
    state = json.loads(path.read_text())
    state["kept"] = "yes"
    path.write_text(json.dumps(state))
    _grok_hook(capsys, monkeypatch, "session-start", {"sessionId": "s", "source": "load"})
    assert json.loads(path.read_text())["kept"] == "yes"


@pytest.mark.parametrize("source", ["new", "load"])
def test_grok_delivers_a_camel_case_session_on_the_first_tool_result(
    repo, mem, capsys, monkeypatch, source
):
    add = ["--area", "x", "--basis", "seen", "--source", "session:1"]
    assert main(["add", "A stored fact.", *add]) == 0
    _grok_hook(capsys, monkeypatch, "session-start", {"sessionId": "s", "source": source})
    assert (mem / ".sessions" / "s.json").is_file()
    assert not (mem / ".sessions" / "default.json").exists()
    first = {
        "sessionId": "s",
        "source": source,
        "hook_event_name": "PostToolUse",
        "tool_name": "Read",
    }
    out = json.loads(_grok_hook(capsys, monkeypatch, "after-shell", first))
    assert "A stored fact." in out["hookSpecificOutput"]["additionalContext"]


def test_a_camel_case_only_grok_tool_event_returns_context(repo, mem, capsys, monkeypatch):
    add = ["--area", "x", "--basis", "seen", "--source", "session:1"]
    assert main(["add", "A stored fact.", *add]) == 0
    _grok_hook(capsys, monkeypatch, "session-start", {"sessionId": "s", "source": "new"})
    payload = {"sessionId": "s", "hookEventName": "post_tool_use", "toolName": "Read"}
    assert "hook_event_name" not in payload
    out = json.loads(_grok_hook(capsys, monkeypatch, "after-shell", payload))
    assert "A stored fact." in out["hookSpecificOutput"]["additionalContext"]
    assert "decision" not in out


def test_a_camel_case_continued_grok_stop_keeps_the_held_load(repo, mem, capsys, monkeypatch):
    add = ["--area", "x", "--basis", "seen", "--source", "session:1"]
    assert main(["add", "A stored fact.", *add]) == 0
    _grok_hook(capsys, monkeypatch, "session-start", {"sessionId": "s"})
    active = {"sessionId": "s", "stopHookActive": True}
    assert _grok_hook(capsys, monkeypatch, "stop", active) == ""
    assert "A stored fact." in _grok_hook(capsys, monkeypatch, "stop", {"sessionId": "s"})
    assert _grok_hook(capsys, monkeypatch, "stop", {"sessionId": "s"}) == ""


def test_a_grok_compaction_holds_the_load_for_the_next_tool(repo, mem, capsys, monkeypatch):
    add = ["--area", "x", "--basis", "seen", "--source", "session:1"]
    assert main(["add", "A stored fact.", *add]) == 0
    _grok_hook(capsys, monkeypatch, "session-start", {"sessionId": "s", "source": "new"})
    tool = {"sessionId": "s", "hook_event_name": "PostToolUse", "tool_name": "Read"}
    first = json.loads(_grok_hook(capsys, monkeypatch, "after-shell", tool))
    assert "A stored fact." in first["hookSpecificOutput"]["additionalContext"]
    assert _grok_hook(capsys, monkeypatch, "after-shell", tool) == ""
    assert _grok_hook(capsys, monkeypatch, "pre-compact", {"sessionId": "s"}) == ""
    again = json.loads(_grok_hook(capsys, monkeypatch, "after-shell", tool))
    assert "A stored fact." in again["hookSpecificOutput"]["additionalContext"]


def test_grok_prompt_news_waits_for_a_channel_that_reaches_the_model(
    repo, mem, capsys, monkeypatch
):
    session = {"session_id": "s"}
    _grok_hook(capsys, monkeypatch, "session-start", session)
    _grok_hook(capsys, monkeypatch, "stop", session)
    monkeypatch.setenv("MEMORY_WRITER", "other")
    assert main(["add", "Learned elsewhere.", "--basis", "seen", "--source", "session:1"]) == 0
    monkeypatch.delenv("MEMORY_WRITER")
    assert _grok_hook(capsys, monkeypatch, "prompt", session) == ""
    assert _grok_hook(capsys, monkeypatch, "stop", session) == ""
    tool = session | {"hook_event_name": "PostToolUse", "tool_name": "Read"}
    assert "Learned elsewhere." in _grok_hook(capsys, monkeypatch, "after-shell", tool)


def test_the_generic_help_names_what_stop_says_now():
    text = adapters.generic_help()
    assert "run `memory check`" not in text
    assert "`memory search WORDS`" in text


@pytest.mark.parametrize(
    ("name", "events"),
    [
        ("claude", ("session-start", "stop", "after-shell", "prompt", "subagent-start")),
        ("cursor", ("session-start", "stop", "after-shell", "pre-compact")),
    ],
)
def test_the_tracked_file_message_lists_each_command_and_no_team(repo, mem, name, events):
    rel = adapters.ADAPTERS[name].rel
    path = repo / rel
    path.parent.mkdir(exist_ok=True)
    path.write_text("{}\n")
    git(repo, "add", "-f", rel)
    step = adapters.apply(find_project(), name, True, True)[0]
    assert "tracked by git" in step
    assert "team" not in step
    assert all(f"hook {event} --agent {name}" in step for event in events)


def test_a_hooks_file_tracked_in_a_sibling_worktree_is_not_written(repo, mem):
    sibling = add_worktree(repo, "b")
    rel = adapters.ADAPTERS["codex"].rel
    (sibling / rel).parent.mkdir(parents=True, exist_ok=True)
    (sibling / rel).write_text("{}\n")
    git(sibling, "add", "-f", rel)
    git(sibling, "commit", "-q", "-m", "track the hooks file on b")
    steps = adapters.apply(find_project(), "codex", True, False)
    assert any(str(sibling / rel) in s and "tracked by git" in s for s in steps), steps
    assert (sibling / rel).read_text() == "{}\n"
    assert "hook" in (repo / rel).read_text()


def test_a_file_adapter_tracked_in_a_sibling_worktree_is_not_removed(repo, mem):
    sibling = add_worktree(repo, "b")
    adapter = adapters.ADAPTERS["pi"]
    (sibling / adapter.rel).parent.mkdir(parents=True, exist_ok=True)
    (sibling / adapter.rel).write_text(adapter.render())
    git(sibling, "add", "-f", adapter.rel)
    git(sibling, "commit", "-q", "-m", "track the extension on b")
    adapters.apply(find_project(), "pi", True, False)
    steps = adapters.apply(find_project(), "pi", False, False)
    assert any(str(sibling / adapter.rel) in s and "tracked by git" in s for s in steps), steps
    assert (sibling / adapter.rel).read_text() == adapter.render()
    assert not (repo / adapter.rel).exists()


PI_DRIVER = """
import { readFileSync, rmSync } from "node:fs";
import extension from "./cairnkit.ts";

const handlers = {};
const sent = [];
extension({
  on: (name, handler) => (handlers[name] = handler),
  sendMessage: (message, options) => sent.push({ content: message.content, options }),
});
let idle = false;
const ctx = {
  hasUI: process.argv[2] === "ui",
  isIdle: () => idle,
  hasPendingMessages: () => false,
  sessionManager: {
    getSessionFile: () => "s",
    getEntries: () => (process.argv[3] === "resume" ? [{ type: "message" }] : []),
  },
};
const wait = (ms) => new Promise((done) => setTimeout(done, ms));
const told = () =>
  (JSON.parse(readFileSync("../proj.memory/.sessions/s.json")).told ?? []).length > 0;
const assistant = (stopReason) => ({ messages: [{ role: "assistant", stopReason }] });
const report = {};

await handlers.session_start({ reason: "startup" }, ctx);
report.first = (await handlers.before_agent_start({}, ctx))?.message?.content ?? "";
rmSync("README.md", { force: true });

await handlers.agent_end(assistant("aborted"), ctx);
idle = true;
await wait(400);
report.aborted = { sent: sent.length, told: told() };
idle = false;

await handlers.agent_end(assistant("stop"), ctx);
await wait(200);
report.busy = { sent: sent.length, told: told() };
idle = true;
for (let i = 0; ctx.hasUI && i < 200 && sent.length === 0; i++) await wait(50);
await wait(200);
report.idle = { told: told(), sent: sent.map((item) => item.options) };
report.text = sent.map((item) => item.content).join("");
if (process.argv[3] === "first-run") {
  console.log(JSON.stringify(report));
  process.exit(0);
}

await handlers.agent_end(assistant("stop"), ctx);
await wait(400);
report.again = sent.length;

report.next = (await handlers.before_agent_start({}, ctx))?.message?.content ?? "";
console.log(JSON.stringify(report));
process.exit(0);
"""


def _drive_pi(repo, *argv):
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    assert main(["hooks", "install", "--agent", "pi"]) == 0
    folder = repo / ".pi" / "extensions"
    (folder / "driver.mjs").write_text(PI_DRIVER)
    done = subprocess.run(
        [node, "--experimental-strip-types", "--no-warnings", str(folder / "driver.mjs"), *argv],
        cwd=repo,
        capture_output=True,
        text=True,
        timeout=60,
    )
    if "ERR_UNKNOWN_FILE_EXTENSION" in done.stderr or "bad option" in done.stderr:
        pytest.skip("this node cannot load TypeScript")
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@pytest.mark.alone
def test_pi_with_a_ui_tells_stop_only_when_a_turn_can_start(repo, mem):
    report = _drive_pi(repo, "ui")
    assert report["aborted"] == {"sent": 0, "told": False}
    assert report["busy"] == {"sent": 0, "told": False}
    assert report["idle"] == {"told": True, "sent": [{"triggerTurn": True}]}
    assert "README.md" in report["text"]
    assert report["again"] == 1
    assert "README.md" not in report["next"]


@pytest.mark.alone
def test_pi_in_print_mode_holds_stop_for_the_next_prompt(repo, mem):
    report = _drive_pi(repo, "print")
    assert report["idle"] == {"told": False, "sent": []}
    assert report["again"] == 0
    assert "README.md" in report["next"]


def test_pi_in_print_mode_delivers_a_held_stop_after_a_continued_run(repo, mem):
    assert "README.md" not in _drive_pi(repo, "print", "first-run")["first"]
    assert "README.md" in _drive_pi(repo, "print", "resume")["first"]


@pytest.mark.parametrize(
    ("failure", "success"),
    [("PostToolUseFailure", "PostToolUse"), ("post_tool_use_failure", "post_tool_use")],
)
def test_grok_counts_each_shell_command_and_resets_on_success(
    mem, capsys, monkeypatch, failure, success
):
    def run(event, command):
        payload = {
            "sessionId": "s",
            "hookEventName": event,
            "toolName": "Bash",
            "toolInput": {"command": command},
        }
        return _grok_hook(capsys, monkeypatch, "after-shell", payload)

    assert "Stop retrying" not in run(failure, "make test")
    assert "Stop retrying" not in run(failure, "make test")
    assert "Stop retrying" not in run(failure, "make lint")
    assert "Stop retrying" not in run(failure, "make lint")
    assert "Stop retrying" not in run(success, "make lint")
    assert "Stop retrying" not in run(failure, "make lint")
    assert "Stop retrying" not in run(failure, "make lint")
    out = json.loads(run(failure, "make lint") or "{}")
    assert "Stop retrying" in out.get("hookSpecificOutput", {}).get("additionalContext", "")


def test_shared_claude_hook_accepts_grok_start_and_resume(repo, mem):
    import re

    _install(repo, "grok", "claude")
    config = json.loads((repo / ".claude/settings.local.json").read_text())
    [start] = config["hooks"]["SessionStart"]
    for source in ("startup", "resume", "clear", "compact", "new", "load"):
        assert re.fullmatch(start["matcher"], source)
    grok = json.loads((repo / ".grok/hooks/cairnkit.json").read_text())
    assert list(grok["hooks"]) == ["PostCompact"]


HEADER = "// cairnkit hook adapter. Generated by `memory hooks install`. Not shared."
OWN_FIRST_LINES = [
    "// Runs beside the cairnkit hooks of this repo.",
    "// This is not a cairnkit hook.",
    "// cairnkit hook adapter, my own version",
    "// project_memory hook: my notes",
    f"// Copied from: {HEADER}",
]
CODE_FILES = [".pi/extensions/cairnkit.ts", ".opencode/plugins/cairnkit.js"]


@pytest.mark.parametrize("first", OWN_FIRST_LINES)
@pytest.mark.parametrize("rel", CODE_FILES)
def test_a_file_of_the_person_stays_through_each_step(repo, mem, capsys, rel, first):
    path = repo / rel
    path.parent.mkdir(parents=True)
    path.write_text(f"{first}\nexport default () => {{}};\n")
    before = path.read_bytes()
    agent = "pi" if ".pi" in rel else "opencode"
    capsys.readouterr()
    assert main(["hooks", "install", "--agent", agent]) == 0
    assert f"skip {path}" in capsys.readouterr().out
    assert path.read_bytes() == before
    assert main(["init", "--refresh"]) == 0
    assert path.read_bytes() == before
    assert main(["hooks", "uninstall"]) == 0
    assert path.read_bytes() == before


@pytest.mark.parametrize("mark", ["", "\ufeff"])  # an editor can add a byte order mark
@pytest.mark.parametrize("ending", ["\n", "\r\n"])
@pytest.mark.parametrize("rel", CODE_FILES)
def test_the_header_of_each_release_is_ours(repo, mem, rel, ending, mark):
    """Releases 0.4.0 to 0.5.1 wrote this one first line. Older ones wrote no such file."""
    path = repo / rel
    path.parent.mkdir(parents=True)
    path.write_bytes(f"{mark}{HEADER}{ending}old code{ending}".encode())
    assert main(["init", "--refresh"]) == 0
    assert "old code" not in path.read_text() and path.read_text().startswith(HEADER)
    assert main(["hooks", "uninstall"]) == 0
    assert not path.exists()


@pytest.mark.parametrize("rel", CODE_FILES)
def test_uninstall_says_why_a_changed_generated_file_stays(repo, mem, capsys, rel):
    agent = "pi" if ".pi" in rel else "opencode"
    assert main(["hooks", "install", "--agent", agent]) == 0
    path = repo / rel
    path.write_text("// @ts-nocheck\n" + path.read_text())
    before = path.read_bytes()
    for command in (["hooks", "uninstall"], ["hooks", "install", "--agent", agent]):
        capsys.readouterr()
        assert main(command) == 0
        [line, *more] = [x for x in capsys.readouterr().out.splitlines() if str(path) in x]
        assert ["still hides" in x for x in more] == [True] * ("uninstall" in command)
        assert line.startswith("skip") and "above" in line and "still run" in line
        assert path.read_bytes() == before


@pytest.mark.parametrize("name", ["codex", "cursor", "grok", "pi", "opencode", "antigravity"])
def test_only_an_untested_app_is_called_experimental(repo, mem, capsys, name):
    assert main(["hooks", "install", "--agent", name]) == 0
    out = capsys.readouterr().out
    app = {"opencode": "OpenCode 1", "antigravity": "Antigravity CLI"}.get(name)
    assert out.count("is experimental") == (app is not None)
    assert app is None or f"adapter for {app} is experimental" in out


MIXED = {
    "cursor": (".cursor/hooks.json", "stop", "stop", lambda e: {"version": 1, "hooks": e}),
    "antigravity": (
        ".agents/hooks.json",
        "SessionStart",
        "session-start",
        lambda e: {"cairnkit": e},
    ),
}


@pytest.mark.parametrize("name", MIXED)
def test_a_line_with_an_own_command_stays_and_gets_no_second_hook(repo, mem, capsys, name):
    rel, event, word, wrap = MIXED[name]
    line = f"make lint; {adapters.hook_command(word, name)}"
    path = repo / rel
    path.parent.mkdir()
    path.write_text(json.dumps(wrap({event: [{"command": line}]})))
    for _ in range(2):
        capsys.readouterr()
        assert main(["hooks", "install", "--agent", name]) == 0
        out = capsys.readouterr().out
        assert f"note {path}: this line holds" in out and "Not connected" not in out
        found = [c for c in adapters._commands(json.loads(path.read_text())) if f" {word} " in c]
        assert found == [line]
    capsys.readouterr()
    assert main(["hooks", "uninstall"]) == 0
    assert adapters._commands(json.loads(path.read_text())) == [line]
    # The line holds a path of this machine, so git must not offer the file for a commit.
    assert git(repo, "status", "--porcelain", "-uall") == ""
    [note] = [x for x in capsys.readouterr().out.splitlines() if "still hides" in x]
    assert note.startswith(f"note {path}: ") and "first take each memory hook out" in note


SWITCHES = [".claude/settings.json", ".claude/settings.local.json", "~/.claude/settings.json"]


@pytest.mark.parametrize("place", SWITCHES)
def test_claude_code_with_its_hooks_off_is_not_called_connected(repo, mem, capsys, place):
    path = Path(place).expanduser() if place[0] == "~" else repo / place
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"disableAllHooks": true}')
    capsys.readouterr()
    assert main(["hooks", "install", "--agent", "claude"]) == 0
    out = capsys.readouterr().out
    assert "Not connected: claude" in out
    [line] = [x for x in out.splitlines() if x.startswith("skip claude")]
    assert str(path) in line and "disableAllHooks" in line


def test_a_nearer_setting_that_turns_the_hooks_on_wins(repo, mem, capsys):
    (repo / ".claude").mkdir()
    (repo / ".claude" / "settings.json").write_text('{"disableAllHooks": true}')
    (repo / ".claude" / "settings.local.json").write_text('{"disableAllHooks": false}')
    capsys.readouterr()
    assert main(["hooks", "install", "--agent", "claude"]) == 0
    assert "Not connected" not in capsys.readouterr().out
