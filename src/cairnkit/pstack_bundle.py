"""Turn pstack agent files into Codex or OpenCode agents, and the translation docs.

Skills still come from the official cursor/plugins checkout. The two agents
and the translation doc are generated here at install time, because that
checkout ships a Claude Code tree only.
"""

from __future__ import annotations

import re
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
    escaped = value.replace("\\", "\\\\").replace('"""', '\\"""')
    return f'"""{escaped}"""'


def render_codex_agent(name: str, description: str, body: str) -> str:
    """Codex custom agent: name, description, developer_instructions. No Cursor model slug."""
    return (
        f'name = "{name}"\n'
        f"description = {_toml_string(description)}\n"
        f"developer_instructions = {_toml_string(body.rstrip() + chr(10))}\n"
    )


def render_opencode_agent(name: str, description: str, body: str) -> str:
    """OpenCode subagent markdown. Model is omitted so the session model is used."""
    return (
        f"---\nname: {name}\ndescription: {description}\nmode: subagent\n---\n\n{body.rstrip()}\n"
    )


def render_agent(tool: str, text: str) -> tuple[str, str]:
    name, description, body = parse_agent(text)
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
    if _H1.search(text):
        return _H1.sub(rf"\1\n\n{line}\n\n", text, count=1)
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            cut = end + len("\n---")
            return text[:cut] + f"\n\n{line}\n" + text[cut:]
    return f"{line}\n\n{text}"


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
    adopt: bool,
) -> tuple[list[str], list[str], list[str]]:
    """Write agents and the translation doc. Return (installed, adopted, skipped) agent names."""
    folder = agents_dir(tool, home)
    folder.mkdir(parents=True, exist_ok=True)
    installed, adopted, skipped = [], [], []
    for path in source_agents(source):
        name, rendered = render_agent(tool, plainfile.read_text(path, encoding="utf-8"))
        dest = folder / agent_filename(tool, name)
        exists = dest.exists()
        if exists and name not in owned_agents and not adopt:
            skipped.append(name)
            continue
        if exists and name not in owned_agents and adopt:
            adopted.append(name)
        plainfile.write_text(dest, rendered, encoding="utf-8")
        installed.append(name)
    for skill in owned_skills:
        skill_file = skills / skill / "SKILL.md"
        if skill_file.is_file():
            plainfile.write_text(
                skill_file,
                wrap_skill(plainfile.read_text(skill_file, encoding="utf-8"), tool),
                encoding="utf-8",
            )
    meta = skills / ".pstack"
    meta.mkdir(parents=True, exist_ok=True)
    plainfile.write_text(meta / HARNESS[tool], harness_doc(tool), encoding="utf-8")
    return installed, adopted, skipped
