"""Does a Thoughts reminder reach the next model request in a real installed app?

One session per run. A scripted loopback model asks for one tool call per request, and each file
has its own linked decision, so a token in a request names the read that caused it. Everything
lives in a temp folder with made-up credentials. Measures delivery only, never a model's use of it.

    uv run python evals/agents/thoughts_apps_probe.py --app codex
    uv run python evals/agents/thoughts_apps_probe.py --app grok --binary PATH --route claude
    uv run python evals/agents/thoughts_apps_probe.py --app opencode --off
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from agent_eval import fake_provider as fp
from agent_eval.agents import AGENTS, CallContext
from agent_eval.runner import call_one
from agent_eval.sandbox import make_build, make_sandbox
from agent_eval.scenarios import SCENARIOS, SeedFact, filler

PROMPT = "How is it going?"
CALL = "call_probe_"
START = "CANARY-FACT-5e1a"
REAL = Path.home()

# No keychain, no network past loopback, and none of the owner's own agent settings.
SEATBELT = f"""(version 1)
(allow default)
(deny mach-lookup (global-name "com.apple.SecurityServer") (global-name "com.apple.securityd.xpc"))
(deny process-exec (literal "/usr/bin/security"))
(deny network-outbound (remote ip "*:*"))
(allow network-outbound (remote ip "localhost:*"))
(deny file-read* (subpath "{REAL}/Library/Keychains") (subpath "{REAL}/.grok")
  (subpath "{REAL}/.claude") (literal "{REAL}/.claude.json") (subpath "{REAL}/.cursor")
  (subpath "{REAL}/.codex") (subpath "{REAL}/.config") (subpath "{REAL}/.pi")
  (subpath "{REAL}/.local/share/opencode") (subpath "{REAL}/.local/state/opencode"))
(allow file-read* (subpath "{REAL}/.grok/downloads"))
"""

STDIN_TRACE = """\
import atexit, json, os, sys, time
if "cairnkit" in " ".join(sys.orig_argv) and "hook" in sys.orig_argv:
    class _In:
        def __init__(self, inner): self.inner, self.seen = inner, ""
        def read(self, *a):
            text = self.inner.read(*a); self.seen += text; return text
        def __getattr__(self, name): return getattr(self.inner, name)
    _tee = sys.stdin = _In(sys.stdin)
    def _save():
        with open(__PATH__, "a") as f:
            row = {"argv": sys.orig_argv[-3:], "at": time.time(), "in": _tee.seen}
            f.write(json.dumps(row) + "\\n")
    atexit.register(_save)
"""

READS = [
    ("unlinked", "other/plain.txt"),
    ("unlinked", "other/plain.txt"),  # Grok can still be starting during the first one
    ("failed", "billing/locked.txt"),
    ("missing", "billing/missing.txt"),
    ("long", "billing/long.txt"),
    ("linked", "billing/report.txt"),
    ("again", "billing/report.txt"),
]
# Pi and OpenCode: two reads in one step, a folder with its own AGENTS.md, and Pi's `@` path.
PLUGIN_READS = [
    ("unlinked", ["other/plain.txt"]),
    ("missing", ["billing/missing.txt"]),
    ("beside", ["billing/left.txt", "billing/right.txt"]),
    ("nested", ["nested/rule.txt"]),
    ("at", ["@billing/at.txt"]),
    ("linked", ["billing/report.txt"]),
    ("again", ["billing/report.txt"]),
]
PLUGIN_FILES = {
    "other/plain.txt": "BODY-plain\n",
    "billing/left.txt": "BODY-beside\n",
    "billing/right.txt": "BODY-beside\n",
    "nested/rule.txt": "BODY-nested\n",
    "nested/AGENTS.md": "NESTED-AGENTS: made-up folder instructions.\n",
    "billing/at.txt": "BODY-at\n",
    "billing/report.txt": "BODY-linked\n",
}
PLUGIN_LINKS = {
    "billing/missing.txt": "missing",
    "billing/left.txt": "left",
    "billing/right.txt": "right",
    "nested/rule.txt": "nested",
    "billing/at.txt": "at",
    "billing/report.txt": "linked",
}
# Long enough that an app may shorten it before the hook sees it.
LONG = "".join(f"BODY-long line {n} of the made-up report\n" for n in range(1, 4001))
READ_FILES = {
    "other/plain.txt": "BODY-plain\n",
    "billing/locked.txt": "BODY-failed\n",
    "billing/long.txt": LONG,
    "billing/report.txt": "BODY-linked\n",
}
LINKS = {path: name for name, path in READS if name not in ("unlinked", "again")}
# `{f}` is a file with its own linked decision, so each form is judged by itself.
SHELL_FORMS = {
    "cat": "cat {f}",
    "cat-abs": "cat {root}/{f}",
    "cat-n": "cat -n {f}",
    "cat-quoted": "cat '{f}'",
    "sed": "sed -n '1,200p' {f}",
    "head": "head -n 40 {f}",
    "tail": "tail -n 40 {f}",
    "nl-pipe": "nl -ba {f} | sed -n '1,120p'",
    "cat-pipe": "cat {f} | head -n 40",
    "and": "pwd && cat {f}",
    "batched": "cat {f}; cat other/plain.txt",
    "two-files": "cat {f} other/plain.txt",
    "rg": "rg -n BODY {f}",
    "long-cat": "cat {f}",
    "long-sed": "sed -n '1,3900p' {f}",
    "long-cat-n": "cat -n {f}",
    "short-head": "head -5 {f}",
    "sed-one": "sed -n 1p {f}",
    "lines": "git status --short\nsed -n '1,40p' {f}",
    "good-bad": "cat {f}; cat other/none.txt",
    "bad-good": "cat other/none.txt; cat {f}",
    "pipe-beside": "ls | head -n 2; cat {f}",
}
# The output holds the text of the linked file, but another file gave it.
WRONG_FILE = {
    "skipped": "test -f other/none.txt && cat {f}; cat other/{f}",
    "cd": "cd other && cat {f}",
    "workdir": "cat {f}",  # the call itself asks for the folder `other`
}
SHELL_FORMS |= WRONG_FILE
# Three equal failures must bring the retry warning. Three equal successes must not.
RETRY = "failed 3 times in a row"
LOOP = [("fail", {"shell": "cat billing/missing.txt"})] * 3 + [
    ("ok", {"shell": "cat other/plain.txt"})
] * 3


def token(name):
    return "CENT-" + re.sub(r"\W", "", name).upper() + "-61"


def linked_scenario(files, links):
    """A project where each file in `links` has its own decision, too old for the first load."""
    facts = [
        SeedFact(
            f"{path} follows policy {token(name)}. Round each line to cents using half even "
            "before calculating the total. Keep the original amounts for audits.",
            "billing",
            "decision",
            age_days=60,
            files=(path,),
        )
        for path, name in links.items()
    ]
    seed = SCENARIOS["fake-connect"]
    recent = [replace(fact, kind="trap") for fact in filler(60, areas=("billing",))]
    return replace(seed, facts=(*seed.facts, *recent, *facts), files={**seed.files, **files})


def tool_call(tools, step, root):
    """(name, arguments) for this step, in the shape the app itself offered."""
    offered = {t.get("name") or (t.get("function") or {}).get("name"): t for t in tools}
    if "shell" in step:
        command = step["shell"]
        folder = {"workdir": step["workdir"]} if "workdir" in step else {}
        for name, key in (("exec_command", "cmd"), ("shell_command", "command")):
            if name in offered:
                return name, {key: command, **folder}
        if "exec" in offered:  # Codex code mode: the tool input is JavaScript
            return "exec", (
                f"const r = await tools.exec_command({json.dumps({'cmd': command, **folder})}); "
                "text(JSON.stringify(r));"
            )
        raise LookupError(f"no shell tool in {sorted(map(str, offered))}")
    path = step["read"] if step["read"].startswith("@") else str(root / step["read"])
    for name, key in (("read_file", "target_file"), ("Read", "path"), ("read", "path")):
        if name in offered:
            schema = json.dumps(offered[name])
            key = next((k for k in (key, "path", "file_path") if f'"{k}"' in schema), key)
            return name, {key: path}
    raise LookupError(f"no read tool in {sorted(map(str, offered))}")


def chat_call(model, index, *calls):
    def chunk(delta, finish=None):
        choice = {"index": 0, "delta": delta, "finish_reason": finish}
        base = {"id": "chatcmpl-fake", "object": "chat.completion.chunk", "model": model}
        return {**base, "created": int(time.time()), "choices": [choice]}

    made = [
        {
            "index": n,
            "id": f"{CALL}{index + n}",
            "type": "function",
            "function": {"name": name, "arguments": json.dumps(args)},
        }
        for n, (name, args) in enumerate(calls)
    ]
    rows = [chunk({"role": "assistant", "tool_calls": made}), chunk({}, "tool_calls"), "[DONE]"]
    return fp._sse([(None, row) for row in rows])


def responses_call(model, index, name, args):
    item = {"id": f"fc_{index}", "call_id": f"{CALL}{index}", "name": name, "status": "completed"}
    if isinstance(args, str):
        item |= {"type": "custom_tool_call", "input": args}
    else:
        item |= {"type": "function_call", "arguments": json.dumps(args)}
    base = {"id": f"resp_{index}", "object": "response", "model": model, "created_at": 0}
    usage = {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2}
    done = {**base, "status": "completed", "output": [item], "usage": usage}
    events = [
        ("response.created", {"response": {**base, "status": "in_progress", "output": []}}),
        ("response.output_item.added", {"output_index": 0, "item": item}),
        ("response.output_item.done", {"output_index": 0, "item": item}),
        ("response.completed", {"response": done}),
    ]
    return fp._sse([(name, {"type": name, **body}) for name, body in events])


def tools_of(body):
    """Codex code mode sends its tools inside an input item, in a namespace."""
    found = list(body.get("tools") or [])
    for item in body.get("input") or []:
        found += item.get("tools") or [] if isinstance(item, dict) else []
    return found + [tool for space in found for tool in space.get("tools") or []]


def anthropic_call(model, index, name, args):
    block = {"type": "tool_use", "id": f"{CALL}{index}", "name": name, "input": {}}
    part = {"type": "input_json_delta", "partial_json": json.dumps(args)}
    start = {**fp.anthropic_message(model, ""), "content": [], "stop_reason": None}
    stop = {"stop_reason": "tool_use", "stop_sequence": None}
    events = [
        ("message_start", {"message": start}),
        ("content_block_start", {"index": 0, "content_block": block}),
        ("content_block_delta", {"index": 0, "delta": part}),
        ("content_block_stop", {"index": 0}),
        ("message_delta", {"delta": stop, "usage": {"output_tokens": 1}}),
        ("message_stop", {}),
    ]
    return fp._sse([(name, {"type": name, **body}) for name, body in events])


class Scripted(fp._Handler):
    """The next step is the number of probe calls the request already holds, so a retry is safe."""

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.headers.get("Content-Encoding") == "zstd":
            raw = subprocess.run(["zstd", "-dc"], input=raw, stdout=-1, check=True).stdout
        try:
            body = json.loads(raw)
        except ValueError:
            body = {"unparsed": raw.decode("utf-8", "replace")}
        self._record(body)
        path = self.path.split("?")[0]
        model = str(body.get("model") or "fake-small")
        steps, root = self.server.steps, self.server.repo
        index = len(set(re.findall(CALL + r"\d+", json.dumps(body))))
        main = PROMPT in json.dumps(body) and tools_of(body)
        chat, claude = path.endswith("/chat/completions"), path.endswith("/messages")
        if main and index < len(steps) and (chat or claude or path.endswith("/responses")):
            try:
                step = steps[index]
                each = [{"read": path} for path in step["reads"]] if "reads" in step else [step]
                calls = [tool_call(tools_of(body), one, root) for one in each]
                if not index:
                    time.sleep(self.server.delay)
            except LookupError as exc:
                self.server.problems.append(str(exc))
            else:
                make = chat_call if chat else anthropic_call if claude else responses_call
                sent = make(model, index, *calls) if chat else make(model, index, *calls[0])
                self._send(sent, "text/event-stream")
                return
        if chat and not body.get("stream"):
            self._json(fp.chat_completion(model, "READY"))
        elif chat:
            self._send(fp.chat_stream(model, "READY"), "text/event-stream")
        elif claude and body.get("stream"):
            self._send(fp.anthropic_stream(model, "READY"), "text/event-stream")
        elif claude:
            self._json(fp.anthropic_message(model, "READY"))
        elif path.endswith("/responses"):
            self._send(fp.responses_stream(model, "READY"), "text/event-stream")
        else:
            self._json({})


def trust_codex(box, env):
    """Record the hook trust that a person gives in /hooks, in this throwaway CODEX_HOME."""
    config = Path(env["CODEX_HOME"]) / "config.toml"
    text = config.read_text()
    text = 'cli_auth_credentials_store = "file"\nmcp_oauth_credentials_store = "file"\n' + text
    text += f'[projects."{box.repo}"]\ntrust_level = "trusted"\n'
    config.write_text(text)
    asks = [
        {"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "p", "version": "0"}}},
        {"method": "initialized"},
        {"id": 2, "method": "hooks/list", "params": {"cwds": [str(box.repo)]}},
    ]
    with subprocess.Popen(
        ["codex", "app-server"], cwd=box.repo, env=env, stdin=-1, stdout=-1, stderr=-3, text=True
    ) as server:
        server.stdin.write("".join(json.dumps(a) + "\n" for a in asks))
        server.stdin.flush()
        hooks = []
        for line in server.stdout:
            row = json.loads(line)
            if row.get("id") == 2:
                hooks = row["result"]["data"][0]["hooks"]
                break
        server.terminate()
    for hook in hooks:
        text += f"[hooks.state.{json.dumps(hook['key'])}]\n"
        text += f"trusted_hash = {json.dumps(hook['currentHash'])}\n"
    config.write_text(text)
    return len(hooks)


def run(build, app, root, log, *, thoughts, forms, args):
    agent = AGENTS[app]
    if args.route:
        agent = replace(agent, hook_agent=args.route)
    if app == "codex" and forms:
        links = {f"billing/{name}.txt": name for name in SHELL_FORMS}
        body = "BODY-{}\nA second line, so the text is long enough for a joined command.\n"
        files = {p: LONG if "long" in name else body.format(name) for p, name in links.items()}
        files |= READ_FILES
        files |= {f"other/billing/{name}.txt": body.format(name) for name in WRONG_FILE}
        steps = [
            (name, {"shell": SHELL_FORMS[name].format(f=path, root="{root}")})
            for path, name in links.items()
        ]
        for name, step in steps:
            if name == "workdir":
                step["workdir"] = "{root}/other"
    else:
        links, files, key = LINKS, READ_FILES, "shell" if app == "codex" else "read"
        steps = [(name, {key: f"cat {path}" if app == "codex" else path}) for name, path in READS]
    if app in ("pi", "opencode"):
        links, files = PLUGIN_LINKS, PLUGIN_FILES
        # One place for each call: `Scripted` finds the next step by the number of calls so far.
        steps = [
            (name, {"reads": paths})
            for name, paths in PLUGIN_READS
            for _ in paths
            if name != "at" or app == "pi"
        ]
    if args.loop:
        steps = LOOP
    if args.linked_first:
        steps = [step for step in steps if step[0] in ("linked", "again")]
    scenario = linked_scenario(files, links)
    box = make_sandbox(build, agent, scenario, root, isolated_home=True)
    if args.beside:
        box.memory_cmd("hooks", "install", "--agent", args.beside)
    (box.memory_dir / "config.toml").write_text(
        f"skills_check = false\nthoughts = {str(thoughts).lower()}\n"
    )
    if "billing/locked.txt" in files:
        (box.repo / "billing/locked.txt").chmod(0)
    for _, step in steps:
        if "shell" in step:
            step |= {key: text.replace("{root}", str(box.repo)) for key, text in step.items()}
    provider = fp.FakeProvider(root / "requests.jsonl")
    server = provider._server
    server.RequestHandlerClass = Scripted
    server.steps, server.repo, server.problems = [s for _, s in steps], box.repo, []
    server.delay = args.delay
    with provider:
        setup = agent.fake(root, provider.url)
        env = {**box.env, **setup.env, "DISABLE_AUTOUPDATER": "1", "GROK_DISABLE_AUTOUPDATER": "1"}
        env |= {"HTTPS_PROXY": "http://127.0.0.1:9", "NO_PROXY": "127.0.0.1,localhost"}
        argv = agent.argv(CallContext(PROMPT, box.repo, None, args.model or setup.model))
        if app == "opencode":  # never the background service, which can be the owner's own
            argv.insert(2, "--standalone")
        trusted = None
        if app == "codex":
            trusted = trust_codex(box, env)
            argv[2:2] = args.extra
        else:
            profile = root / "seatbelt.sb"
            profile.write_text(SEATBELT)
            argv = ["sandbox-exec", "-f", str(profile), args.binary or argv[0], *argv[1:]]
            argv += args.extra
            if args.format:
                argv[argv.index("--output-format") + 1] = args.format
            env |= dict(pair.split("=", 1) for pair in args.env)
        turn = call_one(argv, box.repo, env, args.timeout, agent.parse, None)
        rows = [r["body"] for r in fp.model_requests(provider.requests())]
    texts = [json.dumps(b) for b in rows if PROMPT in json.dumps(b) and tools_of(b)]
    # The first request that holds N probe calls. A title request holds none of them.
    by_calls = {}
    for body in texts:
        if "session_title" not in body[-3000:] or CALL in body:
            by_calls.setdefault(len(set(re.findall(CALL + r"\d+", body))), body)
    print(
        json.dumps(
            {
                "argv": argv[-8:],
                "exit": turn.exit_code,
                "timed_out": turn.timed_out,
                "requests": len(texts),
                "trusted_hooks": trusted,
                "thoughts": thoughts,
                "problems": server.problems[:1],
                "start_loaded": bool(texts) and START in texts[0],
            }
        )
    )
    if turn.exit_code or len(texts) <= len(steps):
        print("  stderr:", turn.stderr[-700:], "\n  stdout:", turn.stdout[-700:])
    names = list(dict.fromkeys(links.values()))
    if texts:
        print("  already in request 0:", [n for n in names if token(n) in texts[0]])
    index = 0
    while index < len(steps):
        name, step = steps[index]
        start, index = index, index + len(step.get("reads", "1"))
        if start not in by_calls or index not in by_calls:
            print(f"  {name:11} NO NEXT REQUEST")
            continue
        before, after = by_calls[start], by_calls[index]
        new = [n for n in names if after.count(token(n)) > before.count(token(n))]
        body = {"again": "BODY-linked", "unlinked": "BODY-plain", "ok": "BODY-plain"}.get(
            name, f"BODY-{name}"
        )
        body = "BODY-long" if "long" in name else body
        read = after.count(body) > before.count(body)
        warned = after.count(RETRY) > before.count(RETRY)
        print(
            f"  {name:11} read_ok={read!s:5} new_reminder={new} {'RETRY WARNING ' * warned}"
            f":: {next(iter(step.values()))}"
        )
    if app in ("pi", "opencode"):
        print("  each reminder in the last request:", {n: texts[-1].count(token(n)) for n in names})
        payloads = [json.loads(json.loads(line)["in"] or "{}") for line in log.open()]
        asked = [p for p in payloads if p.get("tool_name") == "read" or "read" in p]
        print("  Python starts for reads:", len(asked), "of", len(payloads), "in all")
        print("  AGENTS.md text used as a query:", "NESTED-AGENTS" in str(payloads))
    if args.keep:
        shutil.rmtree(Path(args.keep) / root.name, ignore_errors=True)

        def skip(folder, names):  # neither can be copied
            return [n for n in names if (Path(folder) / n).is_socket() or n == "locked.txt"]

        shutil.copytree(root, Path(args.keep) / root.name, symlinks=True, ignore=skip)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--app", required=True, choices=["claude", "codex", "grok", "opencode", "pi"]
    )
    parser.add_argument("--binary", help="Run this file instead of the one on PATH (grok)")
    parser.add_argument("--route", choices=["grok", "claude", "cursor"], help="Hook file to use")
    parser.add_argument("--beside", choices=["claude", "cursor"], help="Connect this tool too")
    parser.add_argument("--model", help="Model name to send; the endpoint stays the fake one")
    parser.add_argument("--extra", nargs="*", default=[])
    parser.add_argument("--env", nargs="*", default=[], help="NAME=VALUE for the app")
    parser.add_argument("--format", help="Another --output-format, for an old Grok")
    parser.add_argument("--forms", action="store_true", help="Codex: try each shell form")
    parser.add_argument("--loop", action="store_true", help="Codex: fail the same way 3 times")
    parser.add_argument("--linked-first", action="store_true", help="No quiet reads before it")
    parser.add_argument("--off", action="store_true", help="Control: thoughts = false")
    parser.add_argument("--delay", type=float, default=0, help="Seconds before the first call")
    parser.add_argument("--timeout", type=float, default=40)
    parser.add_argument("--ref", default="HEAD")
    parser.add_argument("--builds", help="Reuse one build folder")
    parser.add_argument("--keep", help="Copy the session folder here for a look")
    args = parser.parse_args()
    keep = {"PATH", "HOME", "LANG", "TMPDIR", "UV_OFFLINE", "UV_CACHE_DIR"}
    env = {k: v for k, v in os.environ.items() if k in keep}
    env["GIT_ALLOW_PROTOCOL"] = "file"
    with patch.dict(os.environ, env, clear=True), tempfile.TemporaryDirectory() as temp:
        # One build per process: the trace file is shared by its sessions.
        builds = Path(args.builds or temp)
        build = make_build("dev", args.ref, Path(__file__).resolve().parents[2], builds)
        [site] = (build.root / "venv/lib").glob("python*/site-packages")
        log = Path(args.keep or temp) / "hook-stdin.jsonl"
        (site / "probe_stdin.py").write_text(STDIN_TRACE.replace("__PATH__", json.dumps(str(log))))
        (site / "probe_stdin.pth").write_text("import probe_stdin\n")
        print("commit", build.commit)
        root = Path(temp).resolve() / "s"
        run(build, args.app, root, log, thoughts=not args.off, forms=args.forms, args=args)


if __name__ == "__main__":
    main()
