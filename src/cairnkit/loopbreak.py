"""Break a repeated failing shell/tool loop after three identical failures.

State lives in `<memory>/.loop-breaker.json`: last command + fail streak.
A success or a different command resets the streak. On the third identical
failure the hook returns a short nudge: stop, check memory, or ask.

Each agent reports a failure in its own way (checked against its public docs):

- Claude Code: `PostToolUse` fires only on success. `PostToolUseFailure` fires on a failure.
- Grok Build: tool events use `hookEventName`, `toolName` and `toolInput`.
- Cursor: `postToolUse` fires on a success. `postToolUseFailure` fires on a failure.
- Codex: `PostToolUse` fires for each result and holds only the output. The exit code is in the
  session log that the payload names, which Codex 0.180.0 writes before it runs the hook.
- Pi and OpenCode: the generated adapter names the event from the exit status, with an empty
  response.
- Gap: a generic agent, or any agent with no hook adapter, cannot report a command. Stop still
  shows a recorded streak.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
from pathlib import Path

from cairnkit import plainfile
from cairnkit.envsecrets import EnvValues
from cairnkit.memory import Memory
from cairnkit.secretscan import find_secrets
from cairnkit.store import locked

STATE_NAME = ".loop-breaker.json"
LOCK_NAME = ".loop-breaker.lock"
THRESHOLD = 3
NUDGE = (
    "The same command failed 3 times in a row. Stop retrying it. "
    "Find the cause, search the memory for it (`memory search WORDS`), or ask the person."
)


def _path(memory: Memory) -> Path:
    return memory.dir / STATE_NAME


def _load(memory: Memory) -> dict:
    try:
        data = json.loads(plainfile.read_text(_path(memory), encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(memory: Memory, data: dict) -> None:
    path = plainfile.inside(memory.dir, _path(memory))
    plainfile.write_text(path, json.dumps(data, sort_keys=True), encoding="utf-8")


def normalize_command(command: str) -> str:
    return " ".join(str(command or "").split())


def without_secret(command: str, known: EnvValues | None = None) -> str:
    """The command, or a stand-in that is the same for the same command, so a streak still counts.

    The stand-in matters because this text is written to disk and repeated to the agent.
    """
    if not find_secrets(command, known):
        return command
    digest = hashlib.sha256(command.encode()).hexdigest()[:12]
    return f"(a command that looks like it holds a secret, {digest})"


def current_command(memory: Memory) -> str:
    return str(_load(memory).get("command") or "")


def observe(memory: Memory, command: str, *, ok: bool) -> str | None:
    """Record one command outcome. Return the nudge text on the third fail, else None."""
    cmd = without_secret(normalize_command(command), memory.env)
    if not cmd:
        return None
    with locked(memory.dir / LOCK_NAME, root=memory.dir):
        data = _load(memory)
        if ok or data.get("command") != cmd:
            data = {"command": cmd, "streak": 0 if ok else 1}
            _save(memory, data)
            return None
        streak = int(data.get("streak", 0)) + 1
        data = {"command": cmd, "streak": streak}
        _save(memory, data)
        if streak >= THRESHOLD:
            return NUDGE
        return None


CODEX_LOG_TAIL = 2 * 1024 * 1024  # one record holds the whole output of its command


def codex_run(payload: dict) -> dict:
    """What Codex wrote in its session log about this command, or an empty dict."""
    path, call = payload.get("transcript_path"), payload.get("tool_use_id")
    if not isinstance(path, str) or not isinstance(call, str) or not call:
        return {}
    try:
        with os.fdopen(plainfile.open_fd(path), "rb") as file:
            file.seek(max(0, os.fstat(file.fileno()).st_size - CODEX_LOG_TAIL))
            lines = file.read(CODEX_LOG_TAIL).splitlines()
    except OSError:
        return {}
    for line in reversed(lines):
        if b'"CommandExecution"' not in line or call.encode() not in line:
            continue
        with contextlib.suppress(ValueError):  # the tail can start inside a line
            match json.loads(line):
                case {
                    "type": "event_msg",
                    "payload": {
                        "type": "item_completed",
                        "item": {"type": "CommandExecution", "id": str(ran)} as run,
                    },
                } if ran == call:
                    return run
    return {}


EXIT_TEXT = re.compile(r"(?i)exit(?:ed)?(?: with)?(?: code)?[: ]+(-?\d+)")


def shell_command(payload: dict) -> str:
    """The shell command in a hook payload, or an empty string for any other tool."""
    tool_input = payload.get("tool_input") or payload.get("toolInput")
    return normalize_command(
        payload.get("command")
        or payload.get("cmd")
        or (tool_input.get("command") if isinstance(tool_input, dict) else None)
        or (payload.get("input") or {}).get("command")
        or ""
    )


def command_from_payload(payload: dict, agent: str = "") -> tuple[str, bool] | None:
    """Extract (command, ok) from a hook payload. Return None when the outcome is not known."""
    if not isinstance(payload, dict):
        return None
    shell = shell_command(payload)
    if agent == "codex":
        # The output can quote any exit code, and it is empty after some failures.
        code = codex_run(payload).get("exit_code") if shell else None
        return (shell, code == 0) if isinstance(code, int) else None
    command = shell or normalize_command(payload.get("tool_name") or payload.get("toolName") or "")
    if not command:
        return None
    event = str(payload.get("hook_event_name") or payload.get("hookEventName") or "")
    if event in ("PostToolUseFailure", "postToolUseFailure", "post_tool_use_failure"):
        return (
            None if payload.get("is_interrupt") or payload.get("isInterrupt") else (command, False)
        )
    if "exit_code" in payload:
        return command, int(payload.get("exit_code") or 0) == 0
    status = str(payload.get("status") or payload.get("tool_response_status") or "").lower()
    if status in ("error", "failed", "failure"):
        return command, False
    if status in ("success", "ok", "completed"):
        return command, True
    result = payload.get("tool_response") or payload.get("result") or ""
    if isinstance(result, dict) and "exit_code" in result:
        return command, int(result.get("exit_code") or 0) == 0
    if isinstance(result, dict) and result.get("error"):
        return command, False
    if payload.get("error"):
        return command, False
    if isinstance(result, str):
        found = EXIT_TEXT.search(result[:400])
        if found:
            return command, int(found.group(1)) == 0
    # A success from another tool must not reset the streak of the failing command.
    # Pi and OpenCode send an empty response, because their event name holds the outcome.
    if (
        event in ("PostToolUse", "postToolUse", "post_tool_use")
        and shell
        and (isinstance(result, dict) or not result)
    ):
        return command, True
    return None
