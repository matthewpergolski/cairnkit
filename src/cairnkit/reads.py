"""Extract a successful read and report only its exact checkout path."""

import contextlib
import json
import os
import re
import sys
from pathlib import Path
from uuid import UUID

from cairnkit import deadline, plainfile
from cairnkit.memory import Memory
from cairnkit.paths import repo_path_problem


def validated_read(memory: Memory, path: str, cwd: str) -> str | None:
    """A normal file in this checkout, with no aliases or nested repositories."""
    if not memory.config.get("thoughts") or not deadline.has_time():
        return None
    root = memory.project.root
    with contextlib.suppress(OSError, RuntimeError, ValueError):
        directory = Path(cwd)
        if not directory.is_absolute() or not directory.samefile(Path.cwd()):
            return None
        file = directory / path
        rel = file.relative_to(root)
        if ".." in rel.parts or plainfile.through_link(root, file):
            return None
        if repo_path_problem(root, memory.dir, rel.as_posix()):
            return None
        if any((root / folder / ".git").exists() for folder in rel.parents if folder.parts):
            return None
        if file.is_file():
            return rel.as_posix()
    return None


def _codex_file(args: dict, result: object) -> str | None:
    match args:
        case {"command": str(command)} if not args.get("workdir"):
            read = re.fullmatch(r"cat[ \t]+(?:--[ \t]+)?([a-zA-Z0-9_./][a-zA-Z0-9_./-]*)", command)
        case _:
            return None
    if not read:
        return None
    if (
        isinstance(result, dict)
        and type(result.get("exit_code")) is int
        and result["exit_code"] == 0
    ):
        return read[1]
    if isinstance(result, str) and re.match(
        r"(?:Chunk ID: [\da-f]+\n)?(?:Wall time: [\d.]+ seconds\n)?"
        r"(?:Process exited with code 0|Exit code: 0)(?:\n|$)",
        result,
    ):
        return read[1]
    return None


def after_read(memory: Memory, agent: str, key: str, payload: dict) -> str | None:
    if not memory.config.get("thoughts") or not key.strip() or key == "default":
        return None
    event = payload.get("hook_event_name") or payload.get("hookEventName")
    name = payload.get("tool_name") or payload.get("toolName")
    args = payload.get("tool_input", payload.get("toolInput"))
    result = payload.get("tool_response", payload.get("toolResult"))
    cwd = payload.get("cwd")
    if payload.get("error") or payload.get("toolInputTruncated") or payload.get("is_error"):
        return None
    if isinstance(result, dict) and (
        result.get("error")
        or result.get("isError")
        or result.get("is_error")
        or result.get("success") is False
        or result.get("type") == "error"
    ):
        return None
    if agent == "cursor":
        match payload:
            case {
                "hook_event_name": "postToolUse",
                "tool_name": "Read",
                "workspace_roots": list(roots),
                "tool_input": {"path": str(path)},
                "tool_output": str(),
            } if str(memory.project.root) in roots:
                return validated_read(memory, path, str(memory.project.root))
        return None
    if not isinstance(cwd, str) or event not in ("PostToolUse", "post_tool_use"):
        return None
    match agent, name, args, result:
        case ("pi" | "opencode", "read", {"path": str(path)}, {"success": True}):
            return validated_read(memory, path, cwd)
        case (
            "claude",
            "Read",
            {"file_path": str(path)},
            {"type": "text", "file": {"filePath": str(actual), "content": str()}},
        ) if actual == path and Path(path).is_absolute():
            return validated_read(memory, path, cwd)
        case ("codex", "Bash", dict(), _):
            path = _codex_file(args, result)
            return validated_read(memory, path, cwd) if path else None
        case ("grok" | "claude", "Read", {"path": str(path)}, str() | dict()) | (
            "grok" | "claude",
            "read_file",
            {"target_file": str(path)},
            str() | dict(),
        ):
            if result:
                return validated_read(memory, path, cwd)
    return None


def _mac_tmp(path: Path) -> Path:
    if (
        sys.platform == "darwin"
        and path.is_relative_to("/tmp")
        and Path("/tmp").samefile("/private/tmp")
    ):
        return Path("/private/tmp") / path.relative_to("/tmp")
    return path


def antigravity_read(memory: Memory, session: str, payload: dict) -> str | None:
    """CLI 1.6.2 sends PreInvocation but can skip PostToolUse for read_file."""
    if not memory.config.get("thoughts") or str(UUID(session)) != session:
        return None
    cwd, name = payload.get("cwd"), payload.get("transcriptPath")
    if not isinstance(cwd, str) or not isinstance(name, str):
        return None
    root = memory.project.root
    if _mac_tmp(Path(cwd)) != root or Path.cwd() not in (root, root / ".agents"):
        return None
    home = _mac_tmp(Path.home())
    path = (
        home / ".gemini/antigravity-cli/brain" / session / ".system_generated/logs/transcript.jsonl"
    )
    if _mac_tmp(Path(name)) != path or plainfile.through_link(home, path):
        return None
    limit = 64 * 1024
    with os.fdopen(plainfile.open_fd(path, follow=False), "rb") as file:
        file.seek(max(0, os.fstat(file.fileno()).st_size - limit))
        tail = file.read(limit + 1)
    if len(tail) > limit:
        return None
    lines = tail.splitlines()
    if len(lines) < 2:
        return None
    match json.loads(lines[-2]), json.loads(lines[-1]):
        case (
            {
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "step_index": int(start),
                "tool_calls": [{"name": "read_file", "args": {"Path": str(encoded)}}],
            },
            {
                "source": "MODEL",
                "type": "GENERIC",
                "status": "DONE",
                "step_index": int(end),
                "content": str(result),
            },
        ) if end == start + 1 and re.match(
            r"Created At: [^\n]+\nCompleted At: [^\n]+\nShowing lines \d+-\d+ of \d+\n", result
        ):
            filename = json.loads(encoded)
            if isinstance(filename, str) and Path(filename).is_absolute():
                return validated_read(memory, str(_mac_tmp(Path(filename))), str(Path.cwd()))
    return None
