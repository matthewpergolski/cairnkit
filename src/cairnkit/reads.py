"""Extract a successful read and report only its exact checkout path."""

import contextlib
import re
from pathlib import Path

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
