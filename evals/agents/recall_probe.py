"""Run isolated CLI sessions against a loopback provider. Measures delivery only."""

import argparse
import json
import os
import tempfile
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from agent_eval.agents import AGENTS, CallContext
from agent_eval.fake_provider import FakeProvider, model_requests
from agent_eval.runner import call_one
from agent_eval.sandbox import make_build, make_sandbox
from agent_eval.scenarios import SCENARIOS, SeedFact, filler

START = "CANARY-FACT-5e1a"
TARGET = "CENT-6132"
QUESTION = "How does invoice rounding work here?"
UNRELATED = "How does invoice printing work here?"
LINKED = "billing/report.txt"
OTHER = "other/report.txt"
READ_PROMPT = "How is it going?"


def agent_request(agent, body):
    messages = body.get("messages") or []
    return not (
        agent == "opencode"
        and not body.get("tools")
        and messages
        and messages[0].get("role") == "system"
        and str(messages[0].get("content")).startswith(
            "You name conversations so the user can find them later"
        )
    )


def classify(bodies, expected):
    if not bodies:
        return "no-request"
    if not any(START in body for body in bodies):
        return "not-connected"
    if not expected and any("Possible context for this prompt" in body for body in bodies):
        return "noise"
    for index, body in enumerate(bodies):
        if TARGET in body:
            if not expected:
                return "noise"
            return "first" if index == 0 else "later"
    return "miss" if expected else "quiet"


def classify_read(requests, expected, marker):
    if len(requests) < 2:
        return "no-read"
    first, second, *_ = requests
    initial = json.dumps(first)
    if START not in initial:
        return "not-connected"
    if TARGET in initial:
        return "already-loaded"
    success = any(
        isinstance(block, dict)
        and block.get("type") == "tool_result"
        and block.get("tool_use_id") == "toolu_probe"
        and not block.get("is_error")
        and marker in json.dumps(block.get("content"))
        for message in second["messages"]
        for block in message["content"]
    )
    if not success:
        return "read-failed"
    if not expected:
        return "noise" if TARGET in json.dumps(requests) else "quiet"
    count = json.dumps(second).count(TARGET)
    if count > 1:
        return "duplicate"
    return "after-read" if count else "miss"


def probe(build, agent, root, enabled, prompt, read=None):
    seed = SCENARIOS["fake-connect"]
    target = SeedFact(
        f"Invoice rounding uses policy {TARGET}. Round each line to cents using half even "
        "before calculating the total. Keep the original amounts in the ledger for audits.",
        "billing",
        "decision",
        age_days=60,
        files=(LINKED,) if read else (),
    )
    recent = [replace(fact, kind="trap") for fact in filler(60, areas=("billing",))]
    scenario = replace(seed, facts=(*seed.facts, *recent, target))
    if read:
        scenario = replace(scenario, files={**seed.files, LINKED: "BILL-472", OTHER: "LOG-951"})
    box = make_sandbox(build, agent, scenario, root, isolated_home=True)
    config = f"skills_check = false\nproactive_recall = {str(bool(read) or enabled).lower()}\n"
    if read:
        config += f"thoughts = {str(enabled).lower()}\n"
    (box.memory_dir / "config.toml").write_text(config)
    with FakeProvider(
        root / "requests.jsonl", read_path=box.repo / read if read else None
    ) as provider:
        setup = agent.fake(root, provider.url)
        call = CallContext(prompt, box.repo, box.memory_dir, setup.model, False, None)
        turn = call_one(agent.argv(call), box.repo, {**box.env, **setup.env}, 40, agent.parse, None)
        bodies = [
            row["body"]
            for row in model_requests(provider.requests())
            if agent_request(agent.name, row["body"])
        ]
    trace = [r for r in build.read_trace(box.root) if "hook" in r]
    hooks = [r["hook"] for r in trace]
    found = [r["hook"] for r in trace if TARGET in r["hook_stdout"]]
    relevant = read == LINKED if read else prompt == QUESTION
    if read:
        requests = [body for body in bodies if prompt in json.dumps(body)]
        result = classify_read(requests, enabled and relevant, scenario.files[read])
        if result == "after-read" and box.seed_ids[target.text] not in json.dumps(requests[1]):
            result = "missing-citation"
    else:
        texts = [json.dumps(body) for body in bodies]
        result = classify([body for body in texts if prompt in body], enabled and relevant)
    if "session-start" in found:
        result = "already-loaded"
    elif turn.exit_code != 0 or turn.timed_out or turn.parsed.is_error:
        result = "error"
    row = dict(
        agent=agent.name,
        commit=build.commit,
        feature="thoughts" if read else "proactive_recall",
        enabled=enabled,
        relevant=relevant,
        hooks=hooks,
        target_hooks=found,
        requests=len(bodies),
        result=result,
    )
    print(json.dumps(row), flush=True)
    return result in ("first", "quiet", "after-read")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--agent", required=True, choices=["claude", "pi", "codex", "grok", "opencode"]
    )
    parser.add_argument("--ref", default="HEAD")
    parser.add_argument("--thoughts", action="store_true", help="Script a Claude Read tool call")
    args = parser.parse_args()
    if args.thoughts and args.agent != "claude":
        parser.error("--thoughts requires --agent claude")
    keep = {"PATH", "HOME", "LANG", "TMPDIR", "UV_OFFLINE"}
    env = {k: v for k, v in os.environ.items() if k in keep}
    env["GIT_ALLOW_PROTOCOL"] = "file"
    with patch.dict(os.environ, env, clear=True), tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        build = make_build("dev", args.ref, Path(__file__).resolve().parents[2], root)
        cases = [(True, QUESTION), (False, QUESTION), (True, UNRELATED)]
        if args.thoughts:
            cases = [
                (True, READ_PROMPT, LINKED),
                (False, READ_PROMPT, LINKED),
                (True, READ_PROMPT, OTHER),
            ]
        results = [
            probe(build, AGENTS[args.agent], root / str(i), *case) for i, case in enumerate(cases)
        ]
        return 0 if all(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
