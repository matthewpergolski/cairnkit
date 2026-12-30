"""Exercise the installed plugins through their native read-result callbacks."""

import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import make_fact, write_facts

from cairnkit.cli import main

REAL_PYTHON = sys.executable

PI = """
import setup from "./cairnkit.ts";
const handlers = {};
setup({on: (name, fn) => handlers[name] = fn});
const ctx = {cwd: process.cwd(), sessionManager: {
  getSessionFile: () => "session",
  getEntries: () => [],
}};
await handlers.session_start({reason:"startup"}, ctx);
const read = async (path, isError) => {
  const event = {toolName:"read", isError, input:{path},
                 content:[{type:"text", text:"FILE-CANARY"}]};
  return (await handlers.tool_result(event, ctx))?.content ?? event.content;
};
"""

V1 = """
import {CairnkitMemory} from "./cairnkit.js";
const plugin = await CairnkitMemory({
  directory: process.cwd(), client:{session:{prompt:async()=>{}}},
});
await plugin.event({event:{type:"session.created",properties:{sessionID:"session"}}});
const read = async (filePath, error) => {
  const input = {tool:"read", args:{filePath}, sessionID:"session"};
  const output = {output:"FILE-CANARY",metadata:{error}};
  await plugin["tool.execute.after"](input, output);
  return output.output;
};
"""

# The event of OpenCode 2.6.7. A plugin may change `result`, and the model gets its `content`.
V2 = """
import plugin from "./cairnkit.js";
const directory = process.cwd();
const session = {
  get: async ({sessionID}) => ({location:{directory:sessionID==="other"?"/other":directory}}),
  hook: async (key, fn) => session[key] = fn,
};
const tools = [{id:"read", name:"read"}];
const tool = {hook: async (key,fn) => tool[key]=fn, list: async () => tools};
await plugin.setup({location:{directory},session,tool});
const read = async (path, error, sessionID="session", content="Read file\\nFILE-CANARY") => {
  const call = {tool:"read", id:"call_1", input:{path}, sessionID, agent:"build",
                messageID:"msg_1", codemode:false};
  const event = error ? {...call, status:"error", error:new Error("File not found")}
    : {...call, status:"completed", result:{content, metadata:{truncated:false},
       output:{type:"text",offset:1,content:"FILE-CANARY"}}};
  await tool["execute.after"](event);
  return event.result?.content ?? "FILE-CANARY not read";
};
"""

REPLAY = """
for (const [path,error] of [["README.md",true],[".gitignore",false],["README.md",false],
                            ["README.md",false]]) {
  console.log(JSON.stringify(await read(path,error)));
}
"""


@pytest.mark.parametrize("driver", [PI, V1, V2], ids=["pi", "opencode1", "opencode2"])
def test_plugins_deliver_one_cited_read_reminder(repo, mem, driver):
    node = shutil.which("node")
    if not node:
        pytest.skip("node needed to run the installed plugins")
    (mem / "config.toml").write_text("thoughts = true\n")
    target = make_fact(
        "f-20260101-0001",
        "Stored rule for invoices." + " line" * 100,
        kind="decision",
        files=["README.md"],
    )
    recent = [
        make_fact(
            f"f-20260501-{i:04d}",
            f"Newer note {i} " * 24,
            learned_at="2026-11-01T12:00:00+00:00",
            kind="trap",
        )
        for i in range(25)
    ]
    write_facts(mem, [target, *recent])
    agent = "pi" if driver == PI else "opencode"
    assert main(["hooks", "install", "--agent", agent]) == 0
    folder = ".pi/extensions" if agent == "pi" else ".opencode/plugins"
    script = repo / folder / "driver.mjs"
    script.write_text(driver + REPLAY)
    args = [node, "--experimental-strip-types"] if agent == "pi" else [node]
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
    result = subprocess.run(
        [*args, str(script)], cwd=repo, text=True, capture_output=True, env=env, timeout=45
    )
    if "bad option" in result.stderr:
        pytest.skip("node cannot load TypeScript")
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    assert result.stdout.count(target["id"]) == 1
    assert "Stored rule for invoices." in lines[-2] and target["id"] in lines[-2]
    assert "(no approval)" in lines[-2]
    assert all("FILE-CANARY" in line for line in lines)
    if driver == V2:
        assert not list(mem.rglob("*.owner.json"))
    assert all(b"FILE-CANARY" not in p.read_bytes() for p in mem.rglob("*") if p.is_file())


APPS = pytest.mark.parametrize("driver", [PI, V1, V2], ids=["pi", "opencode1", "opencode2"])


def note(number, *files):
    """Too long for the first load, which would make a reminder needless."""
    text = f"Stored rule {number}." + " line" * 100
    return make_fact(f"f-20260101-{number:04d}", text, kind="decision", files=list(files))


def play(repo, mem, monkeypatch, driver, script, facts, thoughts=True, delay=0, recall=False):
    """Run the installed plugin. Return each printed value, and the events that started Python."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node needed to run the installed plugins")
    (mem / "config.toml").write_text(
        f"thoughts = {str(thoughts).lower()}\nproactive_recall = {str(recall).lower()}\n"
    )
    write_facts(mem, [*facts, *newer()])
    starts = repo.parent / "starts"
    starts.write_text("")
    python = repo.parent / "counting-python"
    python.write_text(
        f'#!/bin/sh\necho "$5" >> {shlex.quote(str(starts))}\nsleep {delay}\n'
        f'exec {shlex.quote(REAL_PYTHON)} "$@"\n'
    )
    python.chmod(0o755)
    monkeypatch.setattr(sys, "executable", str(python))
    agent = "pi" if driver == PI else "opencode"
    assert main(["hooks", "install", "--agent", agent]) == 0
    folder = ".pi/extensions" if agent == "pi" else ".opencode/plugins"
    path = repo / folder / "driver.mjs"
    path.write_text(driver + "const say = (x) => console.log(JSON.stringify(x));\n" + script)
    args = [node, "--experimental-strip-types"] if agent == "pi" else [node]
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
    result = subprocess.run(
        [*args, str(path)], cwd=repo, text=True, capture_output=True, env=env, timeout=45
    )
    if "bad option" in result.stderr:
        pytest.skip("node cannot load TypeScript")
    assert result.returncode == 0, result.stderr
    return [json.loads(line) for line in result.stdout.splitlines()], starts.read_text().split()


def newer():
    """Enough newer notes that the first load leaves no room for the linked ones."""
    return [
        make_fact(
            f"f-20260501-{i:04d}",
            f"Newer note {i} " * 24,
            learned_at="2026-11-01T12:00:00+00:00",
            kind="trap",
        )
        for i in range(25)
    ]


SIDE_BY_SIDE = """
say(await Promise.all([read("README.md", false), read("b.md", false)]));
"""


@pytest.mark.alone
@APPS
def test_reads_made_side_by_side_each_keep_their_reminder(repo, mem, monkeypatch, driver):
    (repo / "b.md").write_text("b\n")
    facts = [note(1, "README.md"), note(2, "b.md")]
    [[first, second]], _ = play(repo, mem, monkeypatch, driver, SIDE_BY_SIDE, facts)
    assert "Stored rule 1." in str(first) and "Stored rule 2." not in str(first)
    assert "Stored rule 2." in str(second) and "Stored rule 1." not in str(second)


@pytest.mark.alone
@APPS
def test_reads_made_side_by_side_share_one_reminder(repo, mem, monkeypatch, driver):
    (repo / "b.md").write_text("b\n")
    out, _ = play(repo, mem, monkeypatch, driver, SIDE_BY_SIDE, [note(1, "README.md", "b.md")])
    assert str(out).count("Stored rule 1.") == 1


def test_opencode2_adds_the_reminder_to_a_list_of_parts(repo, mem, monkeypatch):
    script = """say(await read("README.md", false, "session", [{type:"text",text:"FIRST"}]));"""
    [parts], _ = play(repo, mem, monkeypatch, V2, script, [note(1, "README.md")])
    assert parts[0] == {"type": "text", "text": "FIRST"}
    assert parts[1]["type"] == "text" and "Stored rule 1." in parts[1]["text"]


def test_opencode2_stays_quiet_in_another_project(repo, mem, monkeypatch):
    script = """say(await read("README.md", false, "other"));say(await read("README.md", false));"""
    [other, ours], _ = play(repo, mem, monkeypatch, V2, script, [note(1, "README.md")])
    assert "Stored rule" not in other and "Stored rule 1." in ours


def test_opencode2_with_a_cd_tool_trusts_only_a_full_path(repo, mem, monkeypatch):
    script = """
tools.push({id:"cd", name:"cd"});
say(await read("README.md", false));
say(await read(directory + "/README.md", false));
"""
    [relative, full], _ = play(repo, mem, monkeypatch, V2, script, [note(1, "README.md")])
    assert "Stored rule" not in relative and "Stored rule 1." in full


READ_TWICE = """
await read("README.md", false);
say(await read("README.md", false));
"""


@APPS
def test_thoughts_off_starts_no_python_for_a_read(repo, mem, monkeypatch, driver):
    def count(**options):
        return play(repo, mem, monkeypatch, driver, READ_TWICE, [note(1, "README.md")], **options)

    out, starts = count(thoughts=False)
    assert "Stored rule" not in str(out)
    assert starts == ([] if driver == V2 else ["session-start"])
    _, starts = count()
    assert len([event for event in starts if event != "session-start"]) == 2


def test_a_plugin_finds_the_setting_of_a_memory_in_another_place(repo, mem, monkeypatch):
    """The link is gone here. With no memory folder in sight, Python decides."""
    script = 'import {unlinkSync} from "node:fs"; unlinkSync("memory-bank");' + READ_TWICE

    def reads(**options):
        facts = [note(1, "README.md")]
        _, starts = play(repo, mem, monkeypatch, V2, script, facts, **options)
        return len(starts)

    assert reads(thoughts=False) == 2
    (repo / ".memory-path").write_text("../proj.memory\n")
    assert reads(thoughts=False) == 0
    assert reads(thoughts=True) == 2
    (repo / ".memory-path").unlink()
    monkeypatch.setenv("MEMORY_DIR", str(mem))
    assert reads(thoughts=False) == 0


@pytest.mark.alone
@APPS
def test_the_app_goes_on_while_a_read_waits(repo, mem, monkeypatch, driver):
    script = """
let ticks = 0;
const timer = setInterval(() => ticks++, 20);
await read("README.md", false);
clearInterval(timer);
say(ticks);
"""
    [ticks], _ = play(repo, mem, monkeypatch, driver, script, [note(1, "README.md")], delay=0.5)
    assert ticks >= 5


@pytest.mark.parametrize("thoughts", [True, False])
def test_pi_still_reports_shell_results(repo, mem, monkeypatch, thoughts):
    script = """
const shell = {toolName:"bash", isError:false, input:{command:"ls"}, content:[]};
await handlers.tool_result(shell, ctx);
"""
    _, starts = play(repo, mem, monkeypatch, PI, script, [], thoughts=thoughts)
    assert starts == ["session-start", "after-shell"]


@pytest.mark.parametrize("path", ["@README.md", "~/proj/README.md", "@~/proj/README.md"])
def test_pi_reads_a_path_as_pi_itself_does(repo, mem, monkeypatch, path):
    monkeypatch.setenv("HOME", str(repo.parent))
    script = f"say(await read({json.dumps(path)}, false));"
    [out], _ = play(repo, mem, monkeypatch, PI, script, [note(1, "README.md")])
    assert "Stored rule 1." in str(out)
