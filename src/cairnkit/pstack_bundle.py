"""Turn pstack agent files into Codex or OpenCode agents, and the translation docs.

Skills still come from the official cursor/plugins checkout. The two agents
and the translation doc are generated here at install time, because that
checkout ships a Claude Code tree only.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path

from cairnkit import plainfile

BUNDLE_TOOLS = ("codex", "opencode")
AGENT_NAMES = ("comment-sicko", "poteto-agent")
HARNESS = {"codex": "codex.md", "opencode": "opencode.md"}
_FRONT = re.compile(r"^---\n(.*?)\n---\n?(.*)$", re.S)
_H1 = re.compile(r"^(# .*)\n+", re.M)


def agents_dir(tool: str, home: Path) -> Path:
    return home / "agents"


def agent_filename(tool: str, name: str) -> str:
    return f"{name}.toml" if tool == "codex" else f"{name}.md"


def parse_agent(text: str) -> tuple[str, str, str]:
    """Return (name, description, body) from a pstack agent markdown file."""
    match = _FRONT.match(text)
    if not match:
        raise OSError("pstack agent file has no frontmatter")
    fields: dict[str, str] = {}
    for line in match.group(1).splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        fields[key.strip()] = value.strip().strip("\"'")
    name = fields.get("name")
    description = fields.get("description")
    if not name or not description:
        raise OSError("pstack agent file needs name and description")
    return name, description, match.group(2).lstrip("\n")


def _toml_string(value: str) -> str:
    """A TOML basic string. json.dumps escapes quotes and control characters."""
    return json.dumps(value, ensure_ascii=False)


def _tool_body(tool: str, body: str) -> str:
    """Name the local skill path when the official agent text points at Cursor."""
    if "~/.cursor/plugins/" not in body:
        return body
    where = (
        "$CODEX_HOME/skills (default ~/.codex/skills)"
        if tool == "codex"
        else "the OpenCode skills folder"
    )
    note = (
        f"On this tool, pstack skills are installed in {where}. "
        "Read the skill file there. Do not search `~/.cursor/plugins/`."
    )
    return note + "\n\n" + body


def render_codex_agent(name: str, description: str, body: str) -> str:
    """Codex custom agent: name, description, developer_instructions. No Cursor model slug."""
    return (
        f"name = {_toml_string(name)}\n"
        f"description = {_toml_string(description)}\n"
        f"developer_instructions = {_toml_string(body.rstrip() + chr(10))}\n"
    )


def render_opencode_agent(name: str, description: str, body: str) -> str:
    """OpenCode subagent markdown. Model is omitted so the session model is used."""
    quoted = json.dumps(description, ensure_ascii=False)
    return f"---\nname: {name}\ndescription: {quoted}\nmode: subagent\n---\n\n{body.rstrip()}\n"


def render_agent(tool: str, text: str) -> tuple[str, str]:
    name, description, body = parse_agent(text)
    body = _tool_body(tool, body)
    if tool == "codex":
        return name, render_codex_agent(name, description, body)
    return name, render_opencode_agent(name, description, body)


def source_agents(source: Path) -> list[Path]:
    folder = source / "pstack" / "agents"
    found = [folder / f"{name}.md" for name in AGENT_NAMES]
    missing = [path.name for path in found if not path.is_file()]
    if missing:
        raise OSError(f"pstack/agents is missing {', '.join(missing)}")
    return found


def prepare_agents(tool: str, source: Path) -> list[tuple[str, str]]:
    """Render both agents before any install write. The file stem must match the name."""
    prepared = []
    for path in source_agents(source):
        name, rendered = render_agent(tool, plainfile.read_text(path, encoding="utf-8"))
        if name != path.stem:
            raise OSError(f"{path.name} names {name}, not {path.stem}")
        prepared.append((name, rendered))
    return prepared


def wrap_skill(text: str, tool: str) -> str:
    """Point a skill at the local translation doc once per session."""
    doc = HARNESS[tool]
    label = "Codex" if tool == "codex" else "OpenCode"
    line = (
        f"In {label}, read [the {label} adapter](../.pstack/{doc}) once per session "
        f"before you follow this skill. It maps the Cursor names in pstack skills to {label}."
    )
    if f"../.pstack/{doc}" in text:
        return text
    body = text
    prefix = ""
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            cut = end + len("\n---")
            prefix, body = text[:cut], text[cut:]
    heading = _H1.search(body)
    if heading and "```" not in body[: heading.start()]:
        body = _H1.sub(rf"\1\n\n{line}\n\n", body, count=1)
        return prefix + body
    if prefix:
        return prefix + f"\n\n{line}\n" + body
    return f"{line}\n\n{text}"


def wrap_file(path: Path, tool: str) -> None:
    if path.is_file():
        old = plainfile.read_text(path, encoding="utf-8")
        plainfile.write_text(path, wrap_skill(old, tool), encoding="utf-8")


def harness_doc(tool: str) -> str:
    name = "pstack_codex.md" if tool == "codex" else "pstack_opencode.md"
    return plainfile.read_text(Path(__file__).with_name(name), encoding="utf-8")


def bundle_ready(tool: str, home: Path, skills: Path, marker: dict) -> bool:
    if tool not in BUNDLE_TOOLS:
        return True
    names = marker.get("agents")
    if not isinstance(names, list) or sorted(str(n) for n in names) != sorted(AGENT_NAMES):
        return False
    if marker.get("harness") != HARNESS[tool]:
        return False
    if not (skills / ".pstack" / HARNESS[tool]).is_file():
        return False
    folder = agents_dir(tool, home)
    return all((folder / agent_filename(tool, name)).is_file() for name in AGENT_NAMES)


def write_bundle(
    tool: str,
    source: Path,
    home: Path,
    skills: Path,
    owned_skills: list[str],
    owned_agents: set[str],
    *,
    repair: bool,
    keep: Callable[[Path, str], None],
) -> list[str]:
    """Write agents and the translation doc. Return names of skipped agents."""
    folder = agents_dir(tool, home)
    folder.mkdir(parents=True, exist_ok=True)
    skipped = []
    for name, rendered in prepare_agents(tool, source):
        dest = folder / agent_filename(tool, name)
        if dest.is_symlink() or (dest.exists() and name not in owned_agents):
            skipped.append(name)
            continue
        if not repair or not dest.exists():
            keep(dest, rendered)
            plainfile.write_text(dest, rendered, encoding="utf-8")
    for skill in owned_skills:
        wrap_file(skills / skill / "SKILL.md", tool)
    meta = skills / ".pstack"
    meta.mkdir(parents=True, exist_ok=True)
    guide = meta / HARNESS[tool]
    if not guide.exists():
        plainfile.write_text(guide, harness_doc(tool), encoding="utf-8")
    return skipped
