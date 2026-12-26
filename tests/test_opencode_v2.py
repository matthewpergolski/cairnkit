"""The installed plugin feeds the current project into an OpenCode 2 model request."""

import json
import shutil
import subprocess

import pytest
from conftest import make_fact, write_facts

from cairnkit.cli import main

DRIVER = """
import plugin from "./cairnkit.js";
const directory = process.cwd();
const session = {
  get: async ({sessionID}) => ({location:{directory:sessionID==="ours"?directory:"/other"}}),
  hook: async (key, callback) => { session[key] = callback; },
};
await plugin.setup({location:{directory},session});
for (const [sessionID, metadata] of [["other"], ["ours"],
    ["ours", {instruction:{paths:["/x/AGENTS.md"]}}]]) {
  const messages = [
    {role:"user",content:[{type:"text",text:"inspect invoice rounding"}],metadata},
  ];
  const event = {sessionID,messages,system:[]};
  await session.context(event);
  console.log(JSON.stringify(event.system));
}
"""


@pytest.mark.parametrize("enabled", [True, False])
def test_model_context_is_scoped_and_recall_is_optional(repo, mem, enabled):
    node = shutil.which("node")
    if not node:
        pytest.skip("node needed to run the installed plugin")
    if enabled:
        (mem / "config.toml").write_text("proactive_recall = true\n")
    facts = [
        make_fact(
            "f-20260101-0001", "Invoice rounding uses cents." + " line" * 100, kind="decision"
        ),
        make_fact("f-20260101-0002", "Approved to deploy invoice rounding.", kind="decision"),
        make_fact("f-20260101-0003", "Project canary.", pinned=True),
    ]
    for i in range(25):
        facts.append(
            make_fact(
                f"f-20260501-{i:04d}",
                f"Newer note {i} " * 24,
                learned_at="2026-11-01T12:00:00+00:00",
                kind="trap",
            )
        )
    write_facts(mem, facts)
    assert main(["hooks", "install", "--agent", "opencode"]) == 0
    driver = repo / ".opencode/plugins/run.mjs"
    driver.write_text(DRIVER)
    output = subprocess.check_output([node, str(driver)], cwd=repo, text=True, timeout=45)
    other, ours, instructions = map(json.loads, output.splitlines())
    assert other == []
    [part] = ours
    assert "Project canary." in part["text"]
    assert "Approved to deploy" not in part["text"]
    assert ("Invoice rounding uses cents." in part["text"]) == enabled
    assert "Invoice rounding uses cents." not in instructions[0]["text"]
    assert not list(mem.rglob("*.owner.json"))
