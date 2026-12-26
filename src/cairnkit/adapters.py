"""Hook adapters: write each agent tool's local hook config.

Formats follow each tool's public hook docs (checked 2026-10-22, loop
breaker events rechecked 2026-10-30):

- Claude Code: `.claude/settings.local.json`, events `SessionStart`, `Stop`, `PostToolUse`,
  `PostToolUseFailure`, `UserPromptSubmit` and `SubagentStart`. SessionStart stdout is added to
  the context. A Stop hook that prints `{"decision": "block", "reason": ...}` makes the agent
  continue. `PreToolUse` (matcher `Bash`) denies with `permissionDecisionReason`, which the model
  reads. Its `additionalContext` arrives with the tool result, after the command ran.
  `PreToolUse` on `Agent|Task` gets the helper's `description` and `prompt` before it starts, and
  `SubagentStop` its end (checked 2026-11-02, and in a real run of 2.1.316). Both print nothing.
- Codex: `.codex/hooks.json`, the same shape with no `PostToolUseFailure`. Stop must print JSON
  on exit 0. Project hooks run only in a trusted project, after review in `/hooks`. `PreToolUse`
  denies as in Claude Code, and its `additionalContext` adds context that the model reads and
  does not block the call (https://learn.chatgpt.com/docs/hooks, checked 2026-11-13).
- Antigravity CLI: `.agents/hooks.json`, a group with `SessionStart` and `PreInvocation` lists.
  It reads `injectSteps` before a model call (https://antigravity.google/docs/hooks/).
- Cursor: `.cursor/hooks.json` (`version: 1`), events `sessionStart` (JSON `additional_context`),
  `stop` (JSON `followup_message`, capped by `loop_limit`), `postToolUse` and `postToolUseFailure`
  (JSON `additional_context`), `beforeSubmitPrompt` (JSON `continue`, no text) and `preCompact`
  (no text). Checked 2026-11-01. `subagentStart` can only allow or deny, so a subagent gets no load.
- Grok Build: `.grok/hooks/*.json` (1.0.104). `SessionStart` has no matcher. A session starts
  with source `new` or `load`. SessionStart stdout is ignored except a top-level
  `systemMessage`, so the memory reaches the model at the first tool result, or at the first
  stop when no tool runs. `UserPromptSubmit` stdout is discarded. Compaction fires
  `PostCompact`, not `SessionStart`.
- Pi: `.pi/extensions/*.ts`. `before_agent_start` injects a message. A message queued at
  `agent_end` starts no turn, so stop waits until Pi is idle. Print mode has no later turn, so
  its stop arrives at the next `before_agent_start`. `tool_call` returns `{ block, reason }`, and
  the reason is the tool result.
- OpenCode: `.opencode/plugins/*.js`. `client.session.prompt` with `noReply` adds context. Its
  text parts carry `synthetic: true`, which 1.18.32 keeps in its database (measured with a fake
  model), so the transcript reader never reads that text as the owner's.
  An error thrown in `tool.execute.before` stops the call, and the model reads its message.
  `chat.message` gets the prompt (the plugin types of 1.18.32). A subagent runs in a session with a
  `parentID`, and `session.idle` fires for it too.

Before a shell command, only a deny reaches the model in time (checked 2026-11-02). The hook never
prints an allow, because an allow skips the person's own approval of the command. Cursor's
`beforeShellExecution` blocks the call on a reply that does not match its schema, and it gives no
neutral reply, so Cursor gets no such hook.

The core never depends on these tools. Only this module names them.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from cairnkit import plainfile
from cairnkit.ignore import exclude, is_tracked, remove_file
from cairnkit.paths import Project

MARK = "cairnkit hook"
# What a hook command held before the rename. Install replaces it; uninstall removes it.
MARKS = (MARK, "project_memory hook")
# A command that runs a memory hook, in each form since 0.3.0. "echo 'cairnkit hooks ran'" is none.
RUNS_OURS = re.compile(
    r"-m (?:cairnkit|project_memory) hook |(?:cairnkit|project_memory) hook \S+ --agent "
)
ANTIGRAVITY_TRUST = (
    "Antigravity CLI: review SessionStart and PreInvocation in /hooks. "
    "Only enable hooks in workspaces you trust."
)
EXPERIMENTAL = {"antigravity", "codex", "cursor", "grok", "pi", "opencode"}
CODEX_TRUST = "Codex: approve the hooks once with /hooks, because Codex asks for trust itself."


def hook_command(event: str, agent: str) -> str:
    """The command a hook runs. It uses this Python, so PATH does not matter.

    `-P` keeps the session folder off the import path, so a file there cannot stand in for the tool.
    """
    return f"{shlex.quote(sys.executable)} -P -m cairnkit hook {event} --agent {agent}"


def our_text(path: Path, text: str) -> str:
    """The part of an agent file that is ours: our hook commands, or the whole generated file.

    A permission or a note in the same file can name a hook, and it connects nothing.
    """
    if not any(mark in text for mark in MARKS):
        return ""  # most files end here, so the JSON is not read
    if path.suffix != ".json":
        return text if _generated(text) else ""
    try:
        data = json.loads(text)
        found = [data.get("hooks"), data.get("cairnkit")] if isinstance(data, dict) else []
        return "\n".join(command for command in _commands(found) if RUNS_OURS.search(command))
    except (ValueError, RecursionError):  # broken: a command in it still says that it was ours
        return text if RUNS_OURS.search(text) else ""


def _generated(text: str) -> bool:
    """True for a file that the tool wrote: its first line says so."""
    return any(mark in text.partition("\n")[0] for mark in MARKS)


def holds_ours(path: Path) -> bool:
    """True when the agent file at path holds a memory hook."""
    try:
        return bool(our_text(path, plainfile.read_text(path, encoding="utf-8")))
    except (OSError, UnicodeDecodeError):
        return False


def _ours(handler: dict) -> bool:
    return bool(RUNS_OURS.search(str(handler.get("command", ""))))


@dataclass
class Adapter:
    name: str
    rel: str  # config file, relative to the checkout
    shared: tuple[str, ...] = ()  # other files where the tool reads hooks (often tracked)

    def add(self, data: dict) -> dict:
        raise NotImplementedError

    def remove(self, data: dict) -> dict:
        raise NotImplementedError


class NestedAdapter(Adapter):
    """Claude Code, Codex and Grok: hooks -> Event -> [ {hooks: [handler]} ]."""

    def __init__(
        self,
        name: str,
        rel: str,
        start_matcher: str | None,
        shared: tuple[str, ...] = (),
        failure_events: tuple[str, ...] = (),
        before_shell: bool = False,
        helper_calls: bool = False,
        shell_lines: bool = False,
        compact_event: str | None = None,
    ):
        super().__init__(name, rel, shared)
        self.start_matcher = start_matcher
        self.failure_events = failure_events
        self.before_shell = before_shell
        self.helper_calls = helper_calls
        self.shell_lines = shell_lines
        self.compact_event = compact_event

    def _groups(self) -> dict[str, dict]:
        start = {"type": "command", "command": hook_command("session-start", self.name)}
        stop = {"type": "command", "command": hook_command("stop", self.name), "timeout": 30}
        after = {
            "type": "command",
            "command": hook_command("after-shell", self.name),
            "timeout": 5,
        }
        session: dict = {"hooks": [{**start, "timeout": 10}]}
        if self.start_matcher is not None:
            session = {"matcher": self.start_matcher, **session}
        groups = {
            "SessionStart": session,
            "Stop": {"hooks": [stop]},
            # Loop breaker: shell/tool failures. Matcher left open so Bash and
            # similar tools are included; the hook ignores non-command payloads.
            "PostToolUse": {"hooks": [after]},
            "UserPromptSubmit": {
                "hooks": [
                    {
                        "type": "command",
                        "command": hook_command("prompt", self.name),
                        "timeout": 5,
                    }
                ]
            },
            "SubagentStart": {
                "hooks": [
                    {
                        "type": "command",
                        "command": hook_command("subagent-start", self.name),
                        "timeout": 10,
                    }
                ]
            },
            **{event: {"hooks": [after]} for event in self.failure_events},
        }
        if self.compact_event is not None:
            groups[self.compact_event] = {
                "hooks": [
                    {
                        "type": "command",
                        "command": hook_command("pre-compact", self.name),
                        "timeout": 5,
                    }
                ]
            }
        return groups

    def _tool_groups(self) -> dict[str, list[dict]]:
        """The `PreToolUse` groups, and the end of a helper. Only `before-shell` can deny."""
        found: dict[str, list[dict]] = {}

        def handler(event: str) -> dict:
            command = hook_command(event, self.name)
            # An older build does not know these events and exits 2, which blocks the tool call.
            # Claude Code runs the line in a shell. The Codex docs do not say that, so not Codex.
            if self.shell_lines:
                command += " || true"
            return {"type": "command", "command": command, "timeout": 5}

        if self.before_shell:  # a stored fact with a longer form of a command stops that call once
            found["PreToolUse"] = [{"matcher": "Bash", "hooks": [handler("before-shell")]}]
        if self.helper_calls:  # why a helper starts, while no stop can run yet
            found.setdefault("PreToolUse", []).append(
                {"matcher": "Agent|Task", "hooks": [handler("helper-call")]}
            )
            found["SubagentStop"] = [{"hooks": [handler("subagent-stop")]}]
        return found

    def remove(self, data: dict) -> dict:
        hooks = data.get("hooks")
        if not isinstance(hooks, dict):
            return data
        for event in list(hooks):
            groups = []
            for group in hooks[event] if isinstance(hooks[event], list) else []:
                kept = [h for h in group.get("hooks", []) if not _ours(h)]
                if kept:
                    groups.append({**group, "hooks": kept})
            if groups:
                hooks[event] = groups
            else:
                del hooks[event]
        if not hooks:
            del data["hooks"]
        return data

    def add(self, data: dict) -> dict:
        data = self.remove(data)
        hooks = data.setdefault("hooks", {})
        for event, group in self._groups().items():
            hooks.setdefault(event, []).append(group)
        for event, groups in self._tool_groups().items():
            hooks.setdefault(event, []).extend(groups)
        return data


# A read and an Antigravity model call are frequent, so this starts no Python when Thoughts is off.
# `sh -c UNLESS_OFF sh OFF_OUTPUT COMMAND...` runs the command, or prints OFF_OUTPUT. It says off
# only when it knows the memory of `paths.resolve_memory_dir`: MEMORY_DIR, or else the path file or
# the link of the main checkout, when this user owns it and git tracks neither. In each other case
# Python decides. So Python also starts in a plain folder, a submodule, and a worktree of a bare
# repo. A wrong "on" costs one start. A wrong "off" loses each reminder. A git hook sets
# GIT_INDEX_FILE, and Python does not use it for this, so the check does not either.
UNLESS_OFF = """\
out=$1; shift; p=$MEMORY_DIR; m=; \
if [ -z "$p" ]; then \
[ -z "$GIT_DIR$GIT_WORK_TREE$GIT_COMMON_DIR" ] || exec "$@"; \
m=$(pwd -P); while [ "$m" ] && [ ! -e "$m/.git" ]; do m=${m%/*}; done; \
[ "$m" ] || exec "$@"; \
if [ -f "$m/.git" ]; then read -r _ m <"$m/.git"; \
case $m in /*/.git/worktrees/*) m=${m%/.git/worktrees/*};; *) exec "$@";; esac; fi; \
if [ -f "$m/.memory-path" ]; then l=$m/.memory-path; read -r p <"$l"; \
case $p in ""|"~"*|/*) ;; *) p=$m/$p;; esac; fi; \
fi; \
case $p in "~/"*) p=$HOME/${p#??};; "~"*|*[[:cntrl:]]*) exec "$@";; esac; \
if [ -z "$p" ]; then l=$m/memory-bank; p=$l; [ -L "$l" ] || exec "$@"; fi; \
[ -d "$p/facts" ] && [ -O "$p" ] || exec "$@"; \
[ -f "$p/config.toml" ] && \
grep -Eq "^[[:space:]]*.?thoughts.?[[:space:]]*=[[:space:]]*true" -- "$p/config.toml" && \
exec "$@"; \
if [ "$m" ]; then \
[ ! -L "$m/.git" ] && [ "$(git -C "$m" rev-parse --show-toplevel 2>/dev/null)" = "$m" ] || \
exec "$@"; \
[ "$(find "$l" -prune -user "$(id -u)" 2>/dev/null)" ] || exec "$@"; \
t=$(unset GIT_INDEX_FILE; git -C "$m" ls-files -- .memory-path memory-bank 2>/dev/null) && \
[ -z "$t" ] || exec "$@"; \
fi; \
cat >/dev/null; echo "$out"\
"""


class AntigravityAdapter(Adapter):
    """Native .agents/hooks.json maps names to events with direct command handlers."""

    events = (("SessionStart", "session-start"), ("PreInvocation", "pre-invocation"))

    def remove(self, data: dict) -> dict:
        group = data.get("cairnkit", {})
        for name, event in self.events:
            handlers = group.get(name, [])
            if not isinstance(handlers, list):
                raise TypeError
            kept = [
                h
                for h in handlers
                if not str(h.get("command", "")).endswith(
                    f" -m cairnkit hook {event} --agent antigravity"
                )
            ]
            if len(kept) != len(handlers):
                if kept:
                    group[name] = kept
                else:
                    del group[name]
        if not group:
            data.pop("cairnkit", None)
        return data

    def add(self, data: dict) -> dict:
        group = self.remove(data).setdefault("cairnkit", {})
        for name, event in self.events:
            command = hook_command(event, self.name)
            if event == "pre-invocation":
                command = f"sh -c {shlex.quote(UNLESS_OFF)} sh '{{}}' {command}"
            group.setdefault(name, []).append(
                {"type": "command", "command": command, "timeout": 10}
            )
        return data


class CursorAdapter(Adapter):
    """Cursor: {version: 1, hooks: {event: [ {command, ...} ]}}."""

    def remove(self, data: dict) -> dict:
        hooks = data.get("hooks")
        if not isinstance(hooks, dict):
            return data
        for event in list(hooks):
            kept = [h for h in hooks[event] if not _ours(h)]
            if kept:
                hooks[event] = kept
            else:
                del hooks[event]
        return data

    def add(self, data: dict) -> dict:
        data = self.remove(data)
        data.setdefault("version", 1)
        hooks = data.setdefault("hooks", {})
        hooks.setdefault("sessionStart", []).append(
            {"command": hook_command("session-start", "cursor"), "timeout": 10}
        )
        hooks.setdefault("stop", []).append(
            {"command": hook_command("stop", "cursor"), "timeout": 30, "loop_limit": 1}
        )
        hooks.setdefault("postToolUse", []).append(
            {
                "command": hook_command("after-shell", "cursor"),
                "timeout": 5,
                "matcher": "Shell|Write|Delete|Read",
            }
        )
        hooks.setdefault("beforeSubmitPrompt", []).append(
            {"command": hook_command("prompt", "cursor"), "timeout": 5}
        )
        hooks.setdefault("postToolUseFailure", []).append(
            {"command": hook_command("after-shell", "cursor"), "timeout": 5}
        )
        hooks.setdefault("preCompact", []).append(
            {"command": hook_command("pre-compact", "cursor"), "timeout": 5}
        )
        return data


@dataclass
class FileAdapter(Adapter):
    """A tool that loads code, not settings: the tool owns one generated file."""

    template: str = ""

    def render(self) -> str:
        return (
            self.template.replace("__PYTHON__", json.dumps(sys.executable))
            .replace("__MARK__", MARK)
            .replace("__UNLESS_OFF__", json.dumps(UNLESS_OFF))
            .lstrip()
        )


PI_EXTENSION = """
// __MARK__ adapter. Generated by `memory hooks install`. Not shared.
import { execFile, execFileSync } from "node:child_process";
import { homedir } from "node:os";

const PYTHON = __PYTHON__;
// Runs the command after it, but not when Thoughts is off.
const UNLESS_OFF = ["-c", __UNLESS_OFF__, "sh", ""];

function hook(event: string, payload: object): string {
  try {
    const args = ["-P", "-m", "cairnkit", "hook", event, "--agent", "pi"];
    return execFileSync(PYTHON, args, {
      input: JSON.stringify(payload),
      encoding: "utf8",
      timeout: 30000,
      stdio: ["pipe", "pipe", "ignore"],
    }).trim();
  } catch {
    return "";
  }
}

// The same call for a read, while Pi goes on with its other work.
function hookBeside(event: string, payload: object): Promise<string> {
  return new Promise((done) => {
    const args = ["-P", "-m", "cairnkit", "hook", event, "--agent", "pi"];
    const options = { encoding: "utf8", timeout: 5000 };
    const [file, words] = process.platform === "win32"
      ? [PYTHON, args]
      : ["sh", [...UNLESS_OFF, PYTHON, ...args]];
    const child = execFile(file, words, options, (error, out) => done(error ? "" : out.trim()));
    child.stdin?.on("error", () => {});
    child.stdin?.end(JSON.stringify(payload));
  });
}

// The path as Pi's own read tool takes it (0.74.2, path-utils.js).
function readPath(path: string): string {
  return path.replace(/^@/, "")
    .replace(/[\\u00A0\\u2000-\\u200A\\u202F\\u205F\\u3000]/g, " ")
    .replace(/^~(?=\\/|$)/, () => homedir());
}

export default function (pi: any) {
  // Reads made side by side ask one after the other, so no two of them get the same note.
  let reading: Promise<unknown> = Promise.resolve();
  let pending = "";
  let typed = "";
  let continued = false;
  let waiting: any;
  const key = (ctx: any) =>
    String(ctx.sessionManager.getSessionFile() ?? ctx.sessionManager.getSessionId?.() ?? "pi");
  const say = (content: string, options: object) =>
    pi.sendMessage({ customType: "cairnkit", content, display: false }, options);

  pi.on("session_start", async (event: any, ctx: any) => {
    // `pi -c` says "startup" for a session that already holds messages.
    const held = ctx.sessionManager.getEntries().some((entry: any) => entry.type === "message");
    const source = event.reason === "startup" && held ? "resume" : event.reason;
    pending = hook("session-start", { session_id: key(ctx), source });
  });
  pi.on("session_compact", async (_event: any, ctx: any) => {
    pending = hook("session-start", { session_id: key(ctx), source: "compact" });
  });
  // Pi gives the input as the owner typed it, before a `/template` or `/skill:` expands it. An
  // extension's sendUserMessage() comes here too, with source "extension": no owner typed it.
  pi.on("input", async (event: any) => {
    typed = event.source === "extension" ? "" : String(event.text ?? "");
    return { action: "continue" };
  });
  pi.on("before_agent_start", async (_event: any, ctx: any) => {
    continued = false;
    clearTimeout(waiting);
    const prompt = typed;
    typed = "";
    // Print mode cannot start a turn after a run, so the stop of the last run arrives here.
    const late = ctx.hasUI ? "" : hook("stop", { session_id: key(ctx) });
    const news = hook("prompt", { session_id: key(ctx), prompt });
    const text = [pending, late, news].filter(Boolean).join("\\n\\n");
    pending = "";
    if (!text) return undefined;
    return { message: { customType: "cairnkit", content: text, display: false } };
  });
  pi.on("tool_call", async (event: any, ctx: any) => {
    if (event.toolName !== "bash") return undefined;
    const text = hook("before-shell", {
      session_id: key(ctx),
      tool_name: "bash",
      tool_input: { command: event.input?.command },
    });
    return text ? { block: true, reason: text } : undefined;
  });
  pi.on("tool_result", async (event: any, ctx: any) => {
    if (event.toolName === "read") {
      const path = event.input?.path;
      if (event.isError !== false || typeof path !== "string" ||
          !Array.isArray(event.content) ||
          !event.content.some((part: any) => part?.type === "text")) return;
      const asked = reading.then(() => hookBeside("after-shell", {
        session_id: key(ctx),
        cwd: ctx.cwd,
        hook_event_name: "PostToolUse",
        tool_name: "read",
        tool_input: { path: readPath(path) },
        tool_response: { success: true },
      })).catch(() => "");
      reading = asked;
      const text = await asked;
      if (text) return { content: [...event.content, { type: "text", text }] };
      return;
    }
    if (event.toolName !== "bash") return;
    await reading;
    const text = hook("after-shell", {
      session_id: key(ctx),
      hook_event_name: event.isError ? "PostToolUseFailure" : "PostToolUse",
      tool_name: "bash",
      tool_input: { command: event.input?.command },
      tool_response: {},
    });
    if (text) say(text, { deliverAs: "steer" });
  });
  pi.on("agent_end", async (event: any, ctx: any) => {
    clearTimeout(waiting);
    const reason = event.messages?.at(-1)?.stopReason;
    if (continued || !ctx.hasUI || reason === "error" || reason === "aborted") return;
    // A message queued at agent_end starts no turn. The hook marks an event as told, so it runs
    // only when Pi is idle and the message can start one.
    const session = key(ctx);
    const deliver = () => {
      try {
        if (!ctx.isIdle() || ctx.hasPendingMessages()) {
          waiting = setTimeout(deliver, 50);
          return;
        }
        const text = hook("stop", { session_id: session });
        if (text) {
          continued = true;
          say(text, { triggerTurn: true });
        }
      } catch {
        // The session was replaced, so nothing was told.
      }
    };
    waiting = setTimeout(deliver, 0);
  });
}
"""

OPENCODE_PLUGIN = """
// __MARK__ adapter. Generated by `memory hooks install`. Not shared.
import { execFile, spawnSync } from "node:child_process";
import { isAbsolute } from "node:path";

const PYTHON = __PYTHON__;
// Runs the command after it, but not when Thoughts is off.
const UNLESS_OFF = ["-c", __UNLESS_OFF__, "sh", ""];

function hook(event, payload, cwd) {
  const args = ["-P", "-m", "cairnkit", "hook", event, "--agent", "opencode"];
  const result = spawnSync(PYTHON, args, {
    input: JSON.stringify(payload),
    encoding: "utf8",
    timeout: 30000,
    cwd,
  });
  return result.status === 0 ? (result.stdout || "").trim() : "";
}

// The same call for a read, while OpenCode goes on with its other work.
function hookBeside(event, payload, cwd) {
  return new Promise((done) => {
    const args = ["-P", "-m", "cairnkit", "hook", event, "--agent", "opencode"];
    const options = { encoding: "utf8", timeout: 5000, cwd };
    const [file, words] = process.platform === "win32"
      ? [PYTHON, args]
      : ["sh", [...UNLESS_OFF, PYTHON, ...args]];
    const child = execFile(file, words, options, (error, out) => done(error ? "" : out.trim()));
    child.stdin?.on("error", () => {});
    child.stdin?.end(JSON.stringify(payload));
  });
}

// Reads made side by side ask one after the other, so no two of them get the same note.
let reading = Promise.resolve();
function inTurn(ask) {
  const asked = reading.then(ask).catch(() => "");
  reading = asked;
  return asked;
}

export const CairnkitMemory = async ({ client, directory }) => {
  const continued = new Set();
  const commands = new Set();
  // `opencode run` puts each of its words that has a space in double quotes, with a backslash
  // before each double quote in it, and sends that as the prompt (1.18.32). The plugin runs in
  // that process, with those words in process.argv; the TUI runs it in a worker with none.
  const runWords = process.argv[2] === "run" ? process.argv.slice(3) : [];
  const runWord = (text) =>
    runWords.find((word) => word.includes(" ") && `"${word.replace(/"/g, '\\\\"')}"` === text);
  // A subagent runs in a child session, and session.idle fires for that session too.
  const isChild = async (id) => {
    try {
      return Boolean((await client.session.get({ path: { id } })).data?.parentID);
    } catch {
      return false;
    }
  };
  const say = (id, text, noReply) =>
    client.session.prompt({
      path: { id },
      body: { noReply, parts: [{ type: "text", text, synthetic: true }] },
    });
  const load = async (id, source) => {
    const text = hook("session-start", { session_id: id, source }, directory);
    if (text) await say(id, text, true);
  };
  return {
    event: async ({ event }) => {
      const id = event.properties?.sessionID ?? event.properties?.info?.id;
      if (!id) return;
      if (event.type === "session.created") await load(id, "startup");
      if (event.type === "session.compacted") await load(id, "compact");
      if (event.type === "session.idle") {
        if (continued.delete(id)) return;
        const payload = (await isChild(id)) ? { session_id: id, agent_id: id } : { session_id: id };
        const text = hook("stop", payload, directory);
        if (text) {
          continued.add(id);
          await say(id, text, false);
        }
      }
    },
    // A /command sends its template, expanded, as a plain prompt, and OpenCode runs this hook
    // just before chat.message for it (measured in 1.18.32).
    "command.execute.before": async (input) => {
      commands.add(input.sessionID);
    },
    "chat.message": async (input, output) => {
      const command = commands.delete(input.sessionID);
      if (await isChild(input.sessionID)) return;
      // The TUI and `opencode run` name the model. A plugin's client.session.prompt() can omit
      // it, and then no owner typed the text (measured in 1.18.32).
      const owner = !command && input.model;
      const parts = owner
        ? output.parts.filter((part) => part.type === "text" && !part.synthetic)
        : [];
      // Give back the word that the owner typed. OpenCode stores the part after this hook, so
      // the transcript and the hook get the same text, and a quoted TUI prompt stays quoted.
      for (const part of parts) part.text = runWord(part.text) ?? part.text;
      const prompt = parts.map((part) => part.text).join("\\n");
      hook("prompt", { session_id: input.sessionID, prompt }, directory);
    },
    "tool.execute.before": async (input, output) => {
      if (input.tool !== "bash") return;
      const text = hook(
        "before-shell",
        {
          session_id: input.sessionID,
          tool_name: "bash",
          tool_input: { command: output?.args?.command },
        },
        directory,
      );
      // OpenCode gives the message of a thrown error to the model, and the call does not run.
      if (text) throw new Error(text);
    },
    "tool.execute.after": async (input, output) => {
      if (input.tool === "read") {
        const path = input.args?.filePath;
        if (!directory || !input.sessionID || typeof path !== "string" ||
            typeof output?.output !== "string" || output.metadata?.error || output.error) return;
        const text = await inTurn(() => hookBeside("after-shell", {
          session_id: input.sessionID,
          cwd: directory,
          hook_event_name: "PostToolUse",
          tool_name: "read",
          tool_input: { path },
          tool_response: { success: true },
        }, directory));
        if (text) output.output += "\\n\\n" + text;
        return;
      }
      if (input.tool !== "bash") return;
      const exit = output?.metadata?.exit;
      if (typeof exit !== "number") return;
      await reading;
      const text = hook(
        "after-shell",
        {
          session_id: input.sessionID,
          hook_event_name: exit === 0 ? "PostToolUse" : "PostToolUseFailure",
          tool_name: "bash",
          tool_input: { command: input.args?.command },
          tool_response: {},
        },
        directory,
      );
      if (text) await say(input.sessionID, text, true);
    },
  };
};

export default {
  id: "cairnkit",
  server: CairnkitMemory,
  async setup(ctx) {
    const directory = ctx.location.directory;
    const seen = new Map();
    const inProject = async (sessionID) => {
      const session = await ctx.session.get({ sessionID }).catch(() => null);
      return Boolean(directory) && session?.location?.directory === directory;
    };
    // OpenCode has the tool `cd` only with its "machines" setting (2.6.7). After a `cd`, a
    // relative path starts in a folder that no plugin can see.
    const canMove = async () => {
      const tools = await ctx.tool.list();
      return tools.some((tool) => tool.id === "cd" || tool.name === "cd");
    };
    // OpenCode keeps a changed result, so the note stays beside the text that it is about. An
    // error here would fail the read, so none gets out.
    await ctx.tool?.hook?.("execute.after", async (event) => {
      try {
        const path = event.input?.path;
        const content = event.result?.content;
        if (event.tool !== "read" || event.status !== "completed" || event.codemode ||
            event.result?.output?.type !== "text" || typeof path !== "string" ||
            !(typeof content === "string" || Array.isArray(content)) ||
            !event.sessionID) return;
        if (!(await inProject(event.sessionID)) || (!isAbsolute(path) && (await canMove()))) return;
        const text = await inTurn(async () => {
          const shown = seen.get(event.sessionID) ?? [];
          const payload = { source: "opencode-read", read: path, shown };
          const reply = JSON.parse((await hookBeside("prompt", payload, directory)) || "{}");
          if (typeof reply.text !== "string" || typeof reply.id !== "string") return "";
          seen.delete(event.sessionID);
          if (seen.size >= 128) seen.delete(seen.keys().next().value);
          seen.set(event.sessionID, [...shown, reply.id]);
          return reply.text;
        });
        if (!text) return;
        const changed = typeof content === "string"
          ? `${content}\\n\\n${text}`
          : [...content, { type: "text", text }];
        event.result = { ...event.result, content: changed };
      } catch {
        // The read keeps its own result.
      }
    });
    await ctx.session.hook("context", async (event) => {
      if (!(await inProject(event.sessionID))) return;
      const last = event.messages.at(-1);
      // OpenCode adds the AGENTS.md of a folder as a user message. No person asked that.
      const query = last?.role === "user" && !last.metadata?.instruction &&
        Array.isArray(last.content)
        ? last.content.filter((part) => part.type === "text").map((part) => part.text).join("\\n")
        : "";
      const text = hook("prompt", { source: "opencode-context", query }, directory);
      if (text) event.system.push({ type: "text", text });
    });
  },
};
"""


ADAPTERS: dict[str, Adapter] = {
    "claude": NestedAdapter(
        "claude",
        ".claude/settings.local.json",
        "startup|resume|clear|compact|new|load",
        shared=(".claude/settings.json",),
        failure_events=("PostToolUseFailure",),
        before_shell=True,
        helper_calls=True,
        shell_lines=True,
    ),
    "codex": NestedAdapter(
        "codex", ".codex/hooks.json", "startup|resume|clear|compact", before_shell=True
    ),
    "antigravity": AntigravityAdapter("antigravity", ".agents/hooks.json"),
    "cursor": CursorAdapter("cursor", ".cursor/hooks.json"),
    # Grok Build also runs a project's Claude Code hooks. See hooks_cmd.to_connect(). It runs
    # Cursor hooks only when its own setting asks for them. See hookrun.grok_runs_twice().
    "grok": NestedAdapter(
        "grok",
        ".grok/hooks/cairnkit.json",
        None,
        failure_events=("PostToolUseFailure",),
        compact_event="PostCompact",
    ),
    "pi": FileAdapter("pi", ".pi/extensions/cairnkit.ts", template=PI_EXTENSION),
    "opencode": FileAdapter("opencode", ".opencode/plugins/cairnkit.js", template=OPENCODE_PLUGIN),
}
BINARIES = {
    "claude": "claude",
    "codex": "codex",
    "antigravity": "agy",
    "cursor": "cursor-agent",
    "grok": "grok",
    "pi": "pi",
    "opencode": "opencode",
}


def detect(project: Project) -> list[str]:
    found = []
    for name in ADAPTERS:
        if name == "antigravity":
            rel = ADAPTERS[name].rel
            if shutil.which(BINARIES[name]) or any(
                not behind_link(root, rel) and holds_ours(root / rel)
                for root in {project.main_root, project.root}
            ):
                found.append(name)
            continue
        folder = "." + name
        if (
            (project.main_root / folder).is_dir()
            or (project.root / folder).is_dir()
            or shutil.which(BINARIES[name])
        ):
            found.append(name)
    return found or ["generic"]


def codex_in_use() -> bool:
    """True when Codex ever wrote a session. A program on PATH or a home folder is not use.

    Codex keeps each session as `sessions/YYYY/MM/DD/rollout-*.jsonl` under `CODEX_HOME`.
    Other files there, such as its logs, change while nobody runs a session.
    """
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    try:
        return any(any(day.iterdir()) for day in (home / "sessions").glob("[0-9]*/[0-9]*/[0-9]*"))
    except OSError:
        return False


def _empty(data: dict) -> bool:
    return not data or data == {"version": 1} or data == {"version": 1, "hooks": {}}


class BadConfig(Exception):
    pass


FIX_IT = "The tool left it as it is. Fix it, then run `memory hooks install`."
LINK_SKIP = (
    "skip {path}: it is a link, or a folder above it is. The tool writes no file through a "
    "link, because it can lead to a tracked file or out of the checkout. To connect this agent, "
    "put a real folder and file in place of the link, then run `memory hooks install`."
)


def behind_link(checkout: Path, rel: str) -> bool:
    """True when the hook file at rel, or a folder above it in the checkout, is a link.

    The tool writes no such file, so no check may ask for a write there either.
    """
    return plainfile.through_link(checkout, checkout / rel)


def _read(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        data = json.loads(plainfile.read_text(path, encoding="utf-8") or "{}")
    except plainfile.NotPlain as exc:
        raise BadConfig(f"{path} is not a plain file, such as a pipe. {FIX_IT}") from exc
    except (ValueError, RecursionError) as exc:  # deep nesting runs the parser out of stack
        raise BadConfig(f"{path} is not valid JSON ({exc}). {FIX_IT}") from exc
    if not isinstance(data, dict):
        raise BadConfig(f"{path} does not hold a JSON object. {FIX_IT}")
    return data


def _apply_file(
    project: Project, adapter: FileAdapter, install: bool, dry_run: bool, checkouts
) -> list[str]:
    steps: list[str] = []
    text = adapter.render()
    untracked = False
    for checkout in project.checkouts if checkouts is None else checkouts:
        path = checkout / adapter.rel
        if is_tracked(project, adapter.rel, checkout):  # each checkout has its own index
            steps.append(f"skip {path}: it is tracked by git. The tool writes no tracked file.")
            continue
        untracked = True
        if behind_link(checkout, adapter.rel):
            steps.append(LINK_SKIP.format(path=path))
            continue
        if install:
            if path.exists() and not _generated(plainfile.read_text(path, encoding="utf-8")):
                steps.append(f"skip {path}: the file is not ours")
                continue
            if path.exists() and plainfile.read_text(path, encoding="utf-8") == text:
                continue
            steps.append(f"write {path}")
            if not dry_run:
                path.parent.mkdir(parents=True, exist_ok=True)
                plainfile.write_text(path, text, encoding="utf-8")
        elif path.exists() and _generated(plainfile.read_text(path, encoding="utf-8")):
            steps.append(f"remove {path}")
            if not dry_run:
                remove_file(path, checkout)
    if install and untracked:
        steps += exclude(project, [adapter.rel], dry_run)
    return steps


def apply(
    project: Project, name: str, install: bool, dry_run: bool, checkouts: list[Path] | None = None
) -> list[str]:
    """Install or remove one adapter in every checkout, or in `checkouts`. Return the steps."""
    adapter = ADAPTERS[name]
    if isinstance(adapter, FileAdapter):
        return _apply_file(project, adapter, install, dry_run, checkouts)
    steps: list[str] = []
    untracked = False
    for checkout in project.checkouts if checkouts is None else checkouts:
        path = checkout / adapter.rel
        if is_tracked(project, adapter.rel, checkout):  # each checkout has its own index
            if install:
                commands = " ; ".join(dict.fromkeys(_commands(adapter.add({}))))
                steps.append(
                    f"skip {path}: it is tracked by git. The tool writes no tracked file. "
                    f"Add the hooks by hand in a file that git ignores. Commands: {commands}"
                )
            continue
        untracked = True
        if behind_link(checkout, adapter.rel):
            steps.append(LINK_SKIP.format(path=path))
            continue
        if not install and not path.exists():
            continue
        data = _read(path)
        before = json.dumps(data, sort_keys=True)
        try:
            data = adapter.add(data) if install else adapter.remove(data)
        except (AttributeError, TypeError) as exc:
            raise BadConfig(f"{path} does not have the shape of a hooks file. {FIX_IT}") from exc
        if json.dumps(data, sort_keys=True) == before and path.exists():
            continue
        verb = "write" if install else "update"
        if not install and _empty(data):
            verb = "remove"
        steps.append(f"{verb} {path}")
        if dry_run:
            continue
        if verb == "remove":
            remove_file(path, checkout)
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        plainfile.write_text(path, json.dumps(data, indent=2) + "\n")
    if install and untracked:
        steps += exclude(project, [adapter.rel], dry_run)
    return steps


@dataclass
class StaleHook:
    agent: str  # the adapter name
    rel: str  # the settings file, relative to the checkout
    event: str
    command: str
    tracked: bool


def _commands(node) -> list[str]:
    if isinstance(node, dict):
        found = [node["command"]] if isinstance(node.get("command"), str) else []
        return found + [c for v in node.values() for c in _commands(v)]
    if isinstance(node, list):
        return [c for v in node for c in _commands(v)]
    return []


def stale_hooks(project: Project, matches: Callable[[str], object]) -> list[StaleHook]:
    """Hook commands in this checkout's settings files that `matches` accepts.

    Files that are not valid JSON are skipped: `memory hooks install` reports them.
    """
    found: list[StaleHook] = []
    for adapter in ADAPTERS.values():
        if isinstance(adapter, FileAdapter):
            continue
        for rel in (adapter.rel, *adapter.shared):
            try:
                data = _read(project.root / rel)
            except BadConfig:
                continue
            hooks = data.get("cairnkit" if adapter.name == "antigravity" else "hooks")
            for event, groups in hooks.items() if isinstance(hooks, dict) else []:
                for command in _commands(groups):
                    if matches(command):
                        found.append(
                            StaleHook(adapter.name, rel, event, command, is_tracked(project, rel))
                        )
    return found


def generic_help() -> str:
    return (
        "Generic agent setup. Connect these commands in your agent tool:\n"
        f"  session start: {hook_command('session-start', 'generic')}\n"
        "      prints the memory and the rules; add the output to the agent's context.\n"
        f"  session stop:  {hook_command('stop', 'generic')}\n"
        "      exits 1 with a message on stderr when the agent must fix or record\n"
        "      something before it finishes; give that message back to the agent.\n"
        "Or add to the agent's instructions: run `memory load` at session start,\n"
        "and `memory check --strict` before you finish.\n"
        "This adapter cannot see a failed command. If a failure was recorded, stop still says "
        "to stop retrying, find the cause, search the memory (`memory search WORDS`), or ask."
    )
