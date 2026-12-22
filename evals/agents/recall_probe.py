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


def probe(build, agent, root, enabled, prompt):
    seed = SCENARIOS["fake-connect"]
    target = SeedFact(
        f"Invoice rounding uses policy {TARGET}. Round each line to cents using half even "
        "before calculating the total. Keep the original amounts in the ledger for audits.",
        "billing",
        "decision",
        age_days=60,
    )
    recent = [replace(fact, kind="trap") for fact in filler(60, areas=("billing",))]
    scenario = replace(seed, facts=(*seed.facts, *recent, target))
    box = make_sandbox(build, agent, scenario, root, isolated_home=True)
    (box.memory_dir / "config.toml").write_text(
        f"skills_check = false\nproactive_recall = {str(enabled).lower()}\n"
    )
    with FakeProvider(root / "requests.jsonl") as provider:
        setup = agent.fake(root, provider.url)
        call = CallContext(prompt, box.repo, box.memory_dir, setup.model, False, None)
        turn = call_one(agent.argv(call), box.repo, {**box.env, **setup.env}, 40, agent.parse, None)
        bodies = [
            json.dumps(row["body"])
            for row in model_requests(provider.requests())
            if agent_request(agent.name, row["body"])
        ]
    trace = [r for r in build.read_trace(box.root) if "hook" in r]
    hooks = [r["hook"] for r in trace]
    found = [r["hook"] for r in trace if TARGET in r["hook_stdout"]]
    relevant = prompt == QUESTION
    result = classify([body for body in bodies if prompt in body], enabled and relevant)
    if "session-start" in found:
        result = "already-loaded"
    elif turn.exit_code != 0 or turn.timed_out or turn.parsed.is_error:
        result = "error"
    row = dict(
        agent=agent.name,
        commit=build.commit,
        enabled=enabled,
        relevant=relevant,
        hooks=hooks,
        target_hooks=found,
        requests=len(bodies),
        result=result,
    )
    print(json.dumps(row), flush=True)
    return result in ("first", "quiet")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--agent", required=True, choices=["claude", "pi", "codex", "grok", "opencode"]
    )
    parser.add_argument("--ref", default="HEAD")
    args = parser.parse_args()
    keep = {"PATH", "HOME", "LANG", "TMPDIR", "UV_OFFLINE"}
    env = {k: v for k, v in os.environ.items() if k in keep}
    env["GIT_ALLOW_PROTOCOL"] = "file"
    with patch.dict(os.environ, env, clear=True), tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        build = make_build("dev", args.ref, Path(__file__).resolve().parents[2], root)
        cases = [(True, QUESTION), (False, QUESTION), (True, UNRELATED)]
        results = [
            probe(build, AGENTS[args.agent], root / str(i), enabled, prompt)
            for i, (enabled, prompt) in enumerate(cases)
        ]
        return 0 if all(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
