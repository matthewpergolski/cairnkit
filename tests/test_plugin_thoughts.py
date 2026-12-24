"""Exercise the installed plugins through their native read-result callbacks."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from conftest import make_fact, write_facts

from cairnkit.cli import main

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

V2 = """
import plugin from "./cairnkit.js";
const directory = process.cwd();
const session = {
  get: async ({sessionID}) => ({location:{directory:sessionID==="other"?"/other":directory}}),
  hook: async (key, fn) => session[key] = fn,
};
const tool = {hook: async (key,fn) => tool[key]=fn};
await plugin.setup({location:{directory},session,tool});
const read = async (path, error, sessionID="session", resultID="r") => {
  await tool["execute.after"]({tool:"read", id:"r", input:{path}, sessionID,
    status:error?"error":"completed", result:{output:{type:"text",content:"FILE-CANARY"}}});
  const event = {sessionID,system:[],messages:[{role:"tool",content:[
    {type:"tool-result", id:resultID, name:"read", result:{type:"text",value:"FILE-CANARY"}}
  ]}]};
  await session.context(event);
  return event.system;
};
console.log(JSON.stringify(await read("README.md",false,"other")));
console.log(JSON.stringify(await read("README.md",false,"session","different")));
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
    if driver == V2:
        assert json.loads(lines[0]) == []
        assert not list(mem.rglob("*.owner.json"))
    else:
        assert all("FILE-CANARY" in line for line in lines)
    assert all(b"FILE-CANARY" not in p.read_bytes() for p in mem.rglob("*") if p.is_file())
