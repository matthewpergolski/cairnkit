"""Extract a successful read and report only its exact checkout path."""

import contextlib
import json
import os
import re
import shlex
import sys
from collections.abc import Callable
from pathlib import Path
from urllib.parse import unquote
from uuid import UUID

from cairnkit import deadline, loopbreak, plainfile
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


# How Codex shortens a long output before the hook sees it.
CODEX_CUT = re.compile(
    r"Warning: truncated output \(original token count: \d+\)\n"
    r"Total output lines: (\d+)\n\n(.+?)…\d+ (?:chars|tokens) truncated…(.+)",
    re.DOTALL,
)
CODEX_READ_LIMIT = 2 * 1024 * 1024


# A file name, and how the lines of that file become the output.
Read = tuple[str, Callable[[list[str]], list[str]]]
# One word that means the same to every shell: no variable, no pattern, no escape.
PLAIN_WORD = r"""(?:[\w./:@%+=,-]+|'[^'\n]+'|"[^"$`\\!\n]+")"""
PLAIN_COMMAND = re.compile(rf"{PLAIN_WORD}(?:[ \t]+{PLAIN_WORD})+")


def _codex_file(command: str) -> Read | None:
    """The one file that a plain read command names, and how its lines become the output."""
    command = command.strip()
    if not PLAIN_COMMAND.fullmatch(command):
        return None
    *words, path = shlex.split(command)
    if path.startswith("-"):
        return None
    match words:
        case ["cat"] | ["cat", "--"]:
            return path, lambda lines: lines
        case ["cat", "-n"]:
            return path, lambda lines: [f"{n:6d}\t{line}" for n, line in enumerate(lines, 1)]
        case ["sed", "-n", span] if found := re.fullmatch(r"([1-9]\d*)(?:,(\d+|\$))?p", span):
            first = int(found[1])
            last = None if found[2] == "$" else int(found[2] or first)
            if last is None or last >= first:
                return path, lambda lines: lines[first - 1 : last]
        case ["head" | "tail" as tool, *rest] if found := re.fullmatch(
            r"|-(?:n ?)?([1-9]\d*)", " ".join(rest)
        ):
            count = int(found[1] or 10)
            return path, lambda lines: lines[:count] if tool == "head" else lines[-count:]
    return None


def _shows(output: str, expected: str) -> bool:
    """True when this output can only come from the read. Codex gives a hook no exit code."""
    output = output.removesuffix("\n")
    if not expected.strip():
        return False  # a silent failure looks the same
    if output == expected:
        return True
    cut = CODEX_CUT.fullmatch(output)
    return bool(
        cut
        and int(cut[1]) == expected.count("\n") + 1
        and len(cut[2]) + len(cut[3]) < len(expected)
        and expected.startswith(cut[2])
        and expected.endswith(cut[3])
    )


# A joined command, piece by piece. Anything else makes the whole command unclear.
SHELL_PIECE = re.compile(
    r"""(?P<join>&&|[;\n])|(?P<pipe>\|(?![|&]))|(?P<space>[ \t]+)
    |(?P<text>\d?>{1,2}(?:&\d)?|<(?![<(])|'[^']*'|"(?:[^"\\`$]|\\.|\$(?!\())*"|\\.
    |\$(?!\()|[^\s;&|<>()`$'"\\]+)""",
    re.DOTALL | re.VERBOSE,
)
# These words change the folder, stop the shell early, or run a part never or many times.
UNCLEAR_WORD = re.compile(
    r"cd|pushd|popd|exec|exit|return|source|\.|eval|builtin|alias|set|unset|setopt|shopt|trap"
    r"|function|[{}!]|\[\[|for|while|until|if|then|elif|else|fi|do|done|case|esac|select|repeat"
    r"|time|break|continue"
)
MAX_JOINED_READS = 16
MAX_JOINED_CHARS = 4 * 1024 * 1024  # all files of one command, on top of the limit per file
MIN_LINES, MIN_CHARS = 2, 40  # less text than this can appear in an output by chance


def _joined_reads(command: str, succeeded: bool) -> list[Read]:
    """Each plain read in a joined command that must have run. Empty when one part is unclear."""
    parts, text, piped, position = [], "", False, 0
    command = command.strip()
    while position < len(command):
        piece = SHELL_PIECE.match(command, position)
        comment = piece and piece[0].startswith("#") and text[-1:] in ("", " ", "\t")
        if not piece or comment:  # a quote in a comment would hide the lines after it
            return []
        position = piece.end()
        if not piece["join"]:
            piped = piped or bool(piece["pipe"])
            text += " " if piece["pipe"] else piece[0]
            continue
        parts.append((text.strip(), piped, piece[0]))
        text, piped = "", False
    parts.append((text.strip(), piped, ""))
    found, after_and = [], False
    last_chain = max((n for n, part in enumerate(parts[:-1], 1) if part[2] != "&&"), default=0)
    for number, (part, in_pipe, join) in enumerate(parts):
        words = part.split()
        if words and UNCLEAR_WORD.fullmatch(words[0]):
            return []
        # After `&&` a part can be skipped, unless the last chain ended with success.
        ran = not after_and or (succeeded and number >= last_chain)
        if ran and not in_pipe:
            read = _codex_file(part)
            if read:
                found.append(read)
            elif PLAIN_COMMAND.fullmatch(part):
                names = shlex.split(part)
                if names[0] == "cat" and not any(name.startswith("-") for name in names):
                    found += [(name, lambda lines: lines) for name in names[1:]]
        after_and = join == "&&" or (after_and and not part)
    return found if len(found) <= MAX_JOINED_READS else []


def _spans(output: str, text: str) -> list[tuple[int, int]]:
    """Where the text stands in the output as whole lines."""
    spans, start = [], output.find(text)
    while start >= 0:
        end = start + len(text)
        whole = (not start or output[start - 1] == "\n") and output[end : end + 1] in ("", "\n")
        if whole:
            spans.append((start, end))
        start = output.find(text, end if whole else start + 1)
    return spans


def _failed(output: str, path: str) -> bool:
    """True when a read tool reports an error about this path."""
    return any(
        path in line for line in re.findall(r"^(?:cat|sed|head|tail): .*$", output, re.MULTILINE)
    )


def _joined_paths(memory: Memory, reads: list[Read], output: str, cwd: str) -> list[str]:
    """The files whose expected text is in the output, with no other read that explains it."""
    seen, total = [], 0
    for path, cut in reads:
        rel = validated_read(memory, path, cwd)
        lines = _lines(memory, rel) if rel else None
        total += sum(map(len, lines)) + len(lines) if lines else 0
        if total > MAX_JOINED_CHARS:
            return []
        text = "\n".join(cut(lines)) if lines else ""
        if len(text) > len(output):  # it cannot be in the output, so do not hold it
            text = ""
        seen.append((path, rel, text, _spans(output, text) if text.strip() else []))
    proven = []
    for path, rel, text, spans in seen:
        filled = [line for line in text.split("\n") if line.strip()]
        if not rel or len(filled) < MIN_LINES or len(text.strip()) < MIN_CHARS:
            continue
        around = [span for _, _, other, held in seen if len(other) > len(text) for span in held]
        free = [s for s in spans if not any(a <= s[0] and s[1] <= b for a, b in around)]
        same = sum(other == text for _, _, other, _ in seen)
        if len(free) >= same and not _failed(output, path) and rel not in proven:
            proven.append(rel)
    return proven


def _lines(memory: Memory, rel: str) -> list[str] | None:
    try:
        data = plainfile.read_bytes(memory.project.root / rel, CODEX_READ_LIMIT, follow=False)
    except OSError:
        return None
    return data.decode("utf-8", "replace").removesuffix("\n").split("\n")


def _codex_reads(memory: Memory, key: str, payload: dict) -> list[str]:
    if not memory.config.get("thoughts") or not key.strip() or key == "default":
        return []
    match payload:
        case {
            "hook_event_name": "PostToolUse",
            "tool_name": "Bash",
            "tool_input": {"command": str(command)},
            "tool_response": str(output),
            "cwd": str(cwd),
        }:
            pass
        case _:
            return []
    run = loopbreak.codex_run(payload)
    # The hook and the log both name the folder of the command. Stay quiet if they do not agree.
    ran_in = unquote(str(run.get("cwd", "")).removeprefix("file://"))
    if run and ran_in != cwd:
        return []
    read = _codex_file(command)
    if read:
        rel = validated_read(memory, read[0], cwd)
        lines = _lines(memory, rel) if rel else None
        return [rel] if rel and lines and _shows(output, "\n".join(read[1](lines))) else []
    if not run or len(output) > CODEX_READ_LIMIT:
        return []
    return _joined_paths(memory, _joined_reads(command, run.get("exit_code") == 0), output, cwd)


def after_read(memory: Memory, agent: str, key: str, payload: dict) -> list[str]:
    """The checkout files that this tool call read, for certain."""
    if agent == "codex":
        return _codex_reads(memory, key, payload)
    path = _one_read(memory, agent, key, payload)
    return [path] if path else []


def _one_read(memory: Memory, agent: str, key: str, payload: dict) -> str | None:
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
                "tool_input": {"file_path": str(path)} | {"path": str(path)},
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
        # Grok also calls this event after a failed read. Only a real read has FileContent.
        case ("grok" | "claude", "Read", {"path": str(path)}, {"FileContent": dict()}) | (
            "grok" | "claude",
            "read_file",
            {"target_file": str(path)},
            {"FileContent": dict()},
        ):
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


# How much of the end of the log one step can fill, results included.
ANTIGRAVITY_STEP_LIMIT = 2 * 1024 * 1024
ANTIGRAVITY_SHOWN = re.compile(
    r"Created At: [^\n]+\nCompleted At: [^\n]+\nShowing lines \d+-\d+ of \d+\n"
)


def _antigravity_step(lines: list[bytes]) -> tuple[list[dict], list[dict]]:
    """The tool calls of the last step in the log, and one result for each. Empty when the end of
    the log is not one finished step."""
    results: list[dict] = []
    for line in reversed(lines):
        match json.loads(line):
            case {"source": "MODEL", "type": "GENERIC", "step_index": int()} as row:
                results.insert(0, row)
            case {
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "step_index": int(start),
                "tool_calls": [_, *_] as calls,
            }:
                steps = [row["step_index"] for row in results]
                if steps == list(range(start + 1, start + 1 + len(calls))):
                    return calls, results
                break
            case _:
                break
    return [], []


def antigravity_reads(memory: Memory, session: str, payload: dict) -> list[str]:
    """The checkout files that the last step read. CLI 1.6.2 sends PreInvocation but can skip
    PostToolUse for read_file."""
    if not memory.config.get("thoughts") or str(UUID(session)) != session:
        return []
    cwd, name = payload.get("cwd"), payload.get("transcriptPath")
    if not isinstance(cwd, str) or not isinstance(name, str):
        return []
    root = memory.project.root
    if _mac_tmp(Path(cwd)) != root or Path.cwd() not in (root, root / ".agents"):
        return []
    home = _mac_tmp(Path.home())
    path = (
        home / ".gemini/antigravity-cli/brain" / session / ".system_generated/logs/transcript.jsonl"
    )
    if _mac_tmp(Path(name)) != path or plainfile.through_link(home, path):
        return []
    with os.fdopen(plainfile.open_fd(path, follow=False), "rb") as file:
        file.seek(max(0, os.fstat(file.fileno()).st_size - ANTIGRAVITY_STEP_LIMIT))
        tail = file.read(ANTIGRAVITY_STEP_LIMIT + 1)
    if len(tail) > ANTIGRAVITY_STEP_LIMIT:
        return []
    calls, results = _antigravity_step(tail.splitlines())
    shown = [
        row.get("status") == "DONE" and bool(ANTIGRAVITY_SHOWN.match(str(row.get("content"))))
        for row in results
    ]
    # A result does not name its file or its tool. So the step is clear only when each read, and
    # no other call, has the result of a good read in its own place.
    if shown != [call.get("name") == "read_file" for call in calls]:
        return []
    found = []
    for call in calls:
        match call.get("name") == "read_file" and call.get("args"):
            case {"Path": str(encoded)}:
                filename = json.loads(encoded)
                if isinstance(filename, str) and Path(filename).is_absolute():
                    target = str(_mac_tmp(Path(filename)))
                    found.append(validated_read(memory, target, str(Path.cwd())))
    return [rel for rel in dict.fromkeys(found) if rel]
