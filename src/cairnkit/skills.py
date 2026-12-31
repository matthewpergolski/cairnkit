"""pstack skills: `memory skills status|install`, and the line in `memory status`.

Everything is at user level. Nothing is written into a repo. The check never
fails and never blocks: offline or on any error, it says nothing. pstack is optional
and not about memory, so nothing here prints into an agent's session start.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import itertools
import json
import os
import re
import shutil
import subprocess
import tempfile
import urllib.request
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

from cairnkit import plainfile, pstack_bundle
from cairnkit.clock import now, parse_time, stamp
from cairnkit.config import load_config
from cairnkit.selection import clean_path

REPO = "cursor/plugins"
REPO_URL = "https://github.com/cursor/plugins"
PLUGIN_URL = "https://raw.githubusercontent.com/cursor/plugins/main/pstack/plugin.json"
MARKETPLACE = "cursor-plugins"
PLUGIN = f"pstack@{MARKETPLACE}"
COMMAND = "memory skills install pstack --yes"
ADD_COMMAND = "memory skills install pstack --tool NAME --yes"
TOOLS = {
    "claude": "Claude Code",
    "codex": "Codex",
    "cursor": "Cursor",
    "opencode": "OpenCode",
    "pi": "Pi",
    "grok": "Grok Build",
    "antigravity": "Antigravity CLI",
}
FRESH = timedelta(days=1)
FRESH_AFTER_FAILURE = timedelta(hours=1)
MARKER_DIR = ".pstack"
KEPT = "pstack-kept"  # beside the skills folder: what an update did not know
MARKER = "install.json"
# A tool makes these again, so they are nobody's own text.
MADE = frozenset({"node_modules", "__pycache__", ".cache", ".pytest_cache", ".DS_Store"})
CATALOG = "pstack-catalog.json"


# --- the machine: all stubbed in tests ------------------------------------------------


def fetch_text(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "cairnkit"})
    with urllib.request.urlopen(request, timeout=3) as reply:
        return reply.read().decode("utf-8")


def _which(name: str) -> str | None:
    return shutil.which(name)


def _run(argv: list[str], timeout: int = 120) -> tuple[int, str]:
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, str(exc)
    return done.returncode, (done.stdout + done.stderr).strip()


def cache_dir() -> Path:
    base = os.environ.get("XDG_CACHE_HOME")
    return (Path(base) if base else Path.home() / ".cache") / "cairnkit"


def checkout() -> tuple[Path, str]:
    """A checkout of cursor/plugins main in the user cache. Return (folder, commit)."""
    folder = cache_dir() / "cursor-plugins"
    if (folder / ".git").is_dir():
        steps = [
            ["git", "-C", str(folder), "fetch", "--depth", "1", "origin", "main"],
            ["git", "-C", str(folder), "reset", "--hard", "FETCH_HEAD"],
        ]
    else:
        folder.parent.mkdir(parents=True, exist_ok=True)
        steps = [["git", "clone", "--depth", "1", REPO_URL, str(folder)]]
    for argv in steps:
        code, out = _run(argv, 300)
        if code:
            raise OSError(out or f"{' '.join(argv)} failed")
    code, out = _run(["git", "-C", str(folder), "rev-parse", "HEAD"])
    if code:
        raise OSError(out)
    return folder, out.strip()


# --- versions -------------------------------------------------------------------------


def _key(version: object) -> tuple[int, ...] | None:
    if isinstance(version, str) and re.fullmatch(r"\d+(\.\d+)*", version):
        return tuple(int(part) for part in version.split("."))
    return None


def is_behind(installed: str | None, latest: str | None) -> bool:
    a, b = _key(installed), _key(latest)
    return a is not None and b is not None and a < b


def _read_json(path: Path) -> dict | None:
    try:
        data = json.loads(plainfile.read_text(path, encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def latest_version(force: bool = False) -> str | None:
    """The version in pstack/plugin.json on cursor/plugins main. Cached for a day. Never raises."""
    path = cache_dir() / "pstack-latest.json"
    cached = _read_json(path) or {}
    old = cached.get("version") if _key(cached.get("version")) else None
    moment = now()
    with contextlib.suppress(Exception):
        age = moment - parse_time(str(cached["checked"]))
        limit = FRESH_AFTER_FAILURE if cached.get("failed") else FRESH
        if not force and timedelta(0) <= age < limit:
            return old
    version = None
    with contextlib.suppress(Exception):
        found = json.loads(fetch_text(PLUGIN_URL)).get("version")
        version = found if _key(found) else None
    record = {"checked": stamp(moment), "version": version or old}
    if not version:
        record["failed"] = True
    with contextlib.suppress(OSError):
        path.parent.mkdir(parents=True, exist_ok=True)
        plainfile.write_text(path, json.dumps(record) + "\n", encoding="utf-8")
    return version or old


# --- what is installed ----------------------------------------------------------------


def _expand_env_path(name: str) -> Path | None:
    """Absolute path from an env override, or None when unset/blank."""
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return None
    return Path(os.path.expanduser(str(raw).strip()))


def _config_home() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME")
    return Path(base) if base else Path.home() / ".config"


def _opencode_home() -> Path:
    """OpenCode global config dir: ``OPENCODE_CONFIG_DIR`` or XDG ``…/opencode``."""
    return _expand_env_path("OPENCODE_CONFIG_DIR") or (_config_home() / "opencode")


def _pi_agent_dir() -> Path:
    """Pi agent config dir: ``PI_CODING_AGENT_DIR`` or ``~/.pi/agent``."""
    return _expand_env_path("PI_CODING_AGENT_DIR") or (Path.home() / ".pi" / "agent")


def _grok_home() -> Path:
    """Grok Build home: ``GROK_HOME`` or ``~/.grok``."""
    return _expand_env_path("GROK_HOME") or (Path.home() / ".grok")


def tool_home(tool: str) -> Path:
    """User-level folder that means this agent tool is present on the machine.

    OpenCode uses XDG config (``~/.config/opencode``) or ``OPENCODE_CONFIG_DIR``.
    Pi uses ``~/.pi`` (or the ``PI_CODING_AGENT_DIR`` agent folder when set).
    Grok Build uses ``~/.grok`` or ``GROK_HOME``. The others use ``~/.{name}``.
    """
    if tool == "claude":
        return _expand_env_path("CLAUDE_CONFIG_DIR") or Path.home() / ".claude"
    if tool == "codex":
        return _expand_env_path("CODEX_HOME") or Path.home() / ".codex"
    if tool == "opencode":
        return _opencode_home()
    if tool == "pi":
        if os.environ.get("PI_CODING_AGENT_DIR"):
            return _pi_agent_dir()
        return Path.home() / ".pi"
    if tool == "antigravity":
        return Path.home() / ".gemini" / "config"
    if tool == "grok":
        return _grok_home()
    return Path.home() / f".{tool}"


def skills_dir(tool: str) -> Path:
    """Where a copy install places pstack skills for this tool (native path only).

    OpenCode also discovers ``~/.claude/skills`` and ``~/.agents/skills``; Pi also
    discovers ``~/.agents/skills``; Grok Build also discovers ``~/.agents/skills``
    and Claude-compatible skills. Cairnkit does not write those shared folders,
    so one install does not land in two places for the same tool.
    """
    if tool == "pi":
        return _pi_agent_dir() / "skills"
    return tool_home(tool) / "skills"


def user_install_path(path: Path) -> bool:
    """Never install into a project through a home override or a symlink."""
    if not path.is_absolute():
        return False
    for target in (path, path.resolve()):
        for folder in (target, *target.parents):
            if (folder / ".git").exists() or (folder / "memory-bank").is_symlink():
                return False
    return True


def detected(tool: str) -> bool:
    if tool == "antigravity":
        return _which("agy") is not None or (Path.home() / ".gemini" / "antigravity-cli").is_dir()
    return tool_home(tool).is_dir()


def looked_for() -> str:
    """Short list of home folders status/install search for."""
    return ", ".join(
        "agy or ~/.gemini/antigravity-cli"
        if t == "antigravity"
        else str(tool_home(t)).replace(str(Path.home()), "~")
        for t in TOOLS
    )


def _marker(tool: str) -> dict:
    return _read_json(skills_dir(tool) / MARKER_DIR / MARKER) or {}


def record_catalog(count: int, names: list[str] | None = None) -> None:
    """Remember how many pstack skills the source has (for status counts). Never raises."""
    if count < 0:
        return
    record: dict = {"count": count, "checked": stamp(now())}
    if names is not None:
        record["skills"] = list(names)
    with contextlib.suppress(OSError):
        path = cache_dir() / CATALOG
        path.parent.mkdir(parents=True, exist_ok=True)
        plainfile.write_text(path, json.dumps(record) + "\n", encoding="utf-8")


def catalog_count() -> int | None:
    """How many skills the last-seen pstack source had, or None."""
    data = _read_json(cache_dir() / CATALOG) or {}
    count = data.get("count")
    return count if isinstance(count, int) and count >= 0 else None


def catalog_names() -> list[str] | None:
    """The skills that the last-seen pstack source had, or None."""
    names = (_read_json(cache_dir() / CATALOG) or {}).get("skills")
    return [str(name) for name in names] if isinstance(names, list) else None


def source_skill_names(source: Path) -> list[str]:
    """Skill folder names under pstack/skills that have a SKILL.md."""
    folder = source / "pstack" / "skills"
    if not folder.is_dir():
        return []
    return sorted(p.name for p in folder.iterdir() if (p / "SKILL.md").is_file())


def _claude_install_path() -> Path | None:
    data = _read_json(tool_home("claude") / "plugins" / "installed_plugins.json") or {}
    entries = (data.get("plugins") or {}).get(PLUGIN) or []
    entries = sorted(
        (e for e in entries if isinstance(e, dict)), key=lambda e: e.get("scope") != "user"
    )
    for entry in entries:
        where = Path(str(entry.get("installPath", "")))
        if where.is_dir():
            return where
    return None


def installed_skill_count(tool: str) -> int | None:
    """How many pstack skills this tool currently has, or None when unknown."""
    if tool == "claude":
        where = _claude_install_path()
        if where is None:
            return None
        folder = where / "skills"
        # Claude loads the plugin as a unit; no skills/ means we cannot count yet.
        if not folder.is_dir():
            return None
        return sum(1 for p in folder.iterdir() if (p / "SKILL.md").is_file())
    owned = _marker(tool).get("skills")
    if not isinstance(owned, list):
        return None
    base = skills_dir(tool)
    return sum(1 for n in owned if isinstance(n, str) and (base / n / "SKILL.md").is_file())


def installed_version(tool: str) -> str | None:
    """The installed pstack version for a tool, or None."""
    if tool != "claude":
        version = _marker(tool).get("version")
        return version if isinstance(version, str) else None
    where = _claude_install_path()
    if where is not None:
        for name in (where / "plugin.json", where / ".claude-plugin" / "plugin.json"):
            version = (_read_json(name) or {}).get("version")
            if isinstance(version, str):
                return version
    data = _read_json(tool_home("claude") / "plugins" / "installed_plugins.json") or {}
    entries = (data.get("plugins") or {}).get(PLUGIN) or []
    entries = sorted(
        (e for e in entries if isinstance(e, dict)), key=lambda e: e.get("scope") != "user"
    )
    for entry in entries:
        if isinstance(entry.get("version"), str):
            return entry["version"]
    return None


def _marketplace_known() -> bool:
    data = _read_json(tool_home("claude") / "plugins" / "known_marketplaces.json") or {}
    return MARKETPLACE in data


@dataclass
class Row:
    tool: str
    found: bool
    installed: str | None
    skills: int | None = None

    @property
    def label(self) -> str:
        return TOOLS[self.tool]

    def state(self, latest: str | None, available: int | None = None) -> str:
        """not found, missing, behind, partial or current."""
        if not self.found:
            return "not found"
        if self.installed is None:
            return "missing"
        if is_behind(self.installed, latest):
            return "behind"
        if (
            available is not None
            and self.skills is not None
            and self.tool != "claude"
            and self.skills < available
        ):
            return "partial"
        if self.tool in pstack_bundle.BUNDLE_TOOLS and not pstack_bundle.bundle_ready(
            self.tool, tool_home(self.tool), skills_dir(self.tool), _marker(self.tool)
        ):
            return "partial"
        return "current"


def rows() -> list[Row]:
    return [Row(t, detected(t), installed_version(t), installed_skill_count(t)) for t in TOOLS]


MARKERS = {
    "claude": ("CLAUDECODE",),
    "codex": ("CODEX_CI", "CODEX_SANDBOX", "CODEX_THREAD_ID"),
    "cursor": ("CURSOR_AGENT", "CURSOR_TRACE_ID"),
    "opencode": ("OPENCODE", "OPENCODE_SESSION_ID"),
    "pi": ("PI_CODING_AGENT",),
    "grok": ("GROK_SESSION_ID", "GROK_HOOK_EVENT", "GROK_WORKSPACE_ROOT"),
}
# What each tool sets for its shell tool. CURSOR_TRACE_ID and the hook-time Grok names stay out,
# because a person's terminal can hold them or a shell tool does not get them. Each name was seen in
# a real shell tool, except CURSOR_AGENT, which was read in Cursor's shipped code.
AGENT_SHELL_MARKERS = (
    "CLAUDECODE",
    "CODEX_THREAD_ID",
    "CURSOR_AGENT",
    "OPENCODE",
    "PI_CODING_AGENT",
    "GROK_SESSION_ID",
)
STATE_NAME = ".skills-advisory.json"


def in_agent_shell() -> bool:
    return any(os.environ.get(name) for name in AGENT_SHELL_MARKERS)


def running_tool() -> str | None:
    """The agent tool that runs this session, or None when it is not known.

    Any marker means an agent, so the markers of two tools name both.
    """
    found = [t for t, names in MARKERS.items() if any(os.environ.get(n) for n in names)]
    return "+".join(found) or None


def _behind_sentence(found: list[Row]) -> str | None:
    """Name each installed tool that the update command would change. No tool, no network."""
    installed = [r for r in found if r.installed is not None]
    if not installed:
        return None
    latest = latest_version()
    available = catalog_count()
    names = []
    for row in installed:
        state = row.state(latest, available)
        if state == "behind":
            names.append(f"{row.label} {row.installed} (latest {latest})")
        elif state == "partial" and _has_gaps(row.tool, catalog_names()):
            names.append(f"{row.label} {row.installed} (partial)")
    if not names:
        return None
    return f"behind for {', '.join(names)}. To update only these: {COMMAND}"


def behind_line() -> str | None:
    """One line when a tool that has pstack is behind. Never raises."""
    try:
        sentence = _behind_sentence([r for r in rows() if r.found])
        return f"pstack skills: {sentence}" if sentence else None
    except Exception:
        return None


def advisory() -> str | None:
    """The behind line, and the found tools with no pstack. Never raises."""
    try:
        found = [r for r in rows() if r.found]
        missing = [r.label for r in found if r.installed is None]
        parts = [_behind_sentence(found)]
        if missing:
            parts.append(f"Not installed for {', '.join(missing)}. To add one: {ADD_COMMAND}")
        text = " ".join(part for part in parts if part)
        return f"pstack skills (optional): {text}" if text else None
    except Exception:
        return None


def status_line(memdir: Path) -> str | None:
    """For `memory status`: the behind line, unless `skills_check = false`. Never raises."""
    try:
        return behind_line() if load_config(memdir)["skills_check"] else None
    except Exception:
        return None


def _state(memdir: Path) -> dict:
    return _read_json(memdir / STATE_NAME) or {}


def _save(memdir: Path, state: dict) -> None:
    with contextlib.suppress(OSError):
        if memdir.is_dir():
            path = plainfile.inside(memdir, memdir / STATE_NAME)
            plainfile.write_text(path, json.dumps(state) + "\n", encoding="utf-8")


def once_line(memdir: Path, record: bool = True) -> str | None:
    """For `migrate`: the advisory for every tool found, once per memory folder."""
    try:
        if not load_config(memdir)["skills_check"]:
            return None
        state = _state(memdir)
        line = None if state.get("mentioned") else advisory()
        if line and record:
            _save(memdir, {**state, "mentioned": True})
        return line
    except Exception:
        return None


# --- status ---------------------------------------------------------------------------


def _skills_phrase(row: Row, available: int | None) -> str:
    """`2/3 skills` when both sides are known, else a short owned count, else empty."""
    if row.skills is None:
        return ""
    if available is not None:
        return f"{row.skills}/{available} skills"
    return f"{row.skills} skill(s)"


def run_status() -> int:
    latest = latest_version()
    available = catalog_count()
    print(f"pstack skills (latest: {latest or 'unknown'})")
    for row in rows():
        state = row.state(latest, available)
        counts = _skills_phrase(row, available)
        extra = f" — {counts}" if counts else ""
        if state == "not found":
            text = "not found"
        elif state == "missing":
            text = "not installed"
        elif state == "behind":
            text = f"installed {row.installed}{extra} (behind: latest is {latest})"
        elif state == "partial":
            text = f"installed {row.installed}{extra} (partial)"
        elif latest is None:
            text = f"installed {row.installed}{extra} (latest unknown)"
        else:
            text = f"installed {row.installed}{extra} (up to date)"
        print(f"  {row.label}: {text}")
    return 0


# --- install --------------------------------------------------------------------------


def _hash(texts: dict[str, bytes]) -> str:
    parts = (b"%d:%s%d:%s" % (len(n), n.encode(), len(t), t) for n, t in sorted(texts.items()))
    return hashlib.sha256(b"".join(parts)).hexdigest()


def _digest(path: Path) -> str | None:
    """A hash of the names and the text in a folder, or of one file. None when nobody can tell."""
    if path.is_symlink():
        return None
    files = [path] if path.is_file() else [p for p in path.rglob("*") if not p.is_dir()]
    try:
        return _hash(
            {
                file.relative_to(path).as_posix(): os.readlink(file).encode()
                if file.is_symlink()
                else plainfile.read_bytes(file)
                for file in files
                if MADE.isdisjoint(file.relative_to(path).parts)
            }
        )
    except OSError:
        return None


def _keep(path: Path, tool: str, known: set[str | None]) -> None:
    """Before an update replaces path, copy text that no install wrote.

    The copy is beside the skills folder and not in it, so no app loads it as a skill.
    That can be another disk, so this copies and never moves."""
    if not os.path.lexists(path):
        return
    digest = _digest(path)
    if digest is not None and digest in known:
        return
    folder = skills_dir(tool).parent / KEPT
    folder.mkdir(parents=True, exist_ok=True)
    free = (folder / f"{n}-{path.name}" for n in itertools.count(1))
    copy = next(place for place in free if not os.path.lexists(place))
    try:
        if path.is_dir() and not path.is_symlink():
            shutil.copytree(path, copy, symlinks=True, ignore=shutil.ignore_patterns(*MADE))
        else:
            shutil.copy2(path, copy, follow_symlinks=False)
    except BaseException:
        _remove(copy)
        raise
    print(f"  kept {clean_path(path)}, because its text can be yours: {clean_path(copy)}")


def _swap(new: Path, dest: Path, old: Path) -> None:
    """Put new in the place of dest, which goes to old. On an error dest comes back."""
    exists = os.path.lexists(dest)
    if exists:
        os.rename(dest, old)
    try:
        os.rename(new, dest)
    except BaseException:
        if exists:
            os.rename(old, dest)
        raise


def _remove(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)


def copy_skills(
    tool: str, source: Path, version: str, commit: str, adopt: bool = False, *, repair: bool = False
) -> tuple[list[str], list[str], list[str], list[str]]:
    """Copy the pstack skills into the user skills folder.

    Return (installed, adopted, skipped, agents skipped).
    With `adopt`, same-named folders that
    cairnkit does not own are replaced and listed in `adopted`. Without it they
    are left alone and listed in `skipped`. The marker records every skill we
    own after the copy (catalog minus skipped), not only the ones written this
    run.
    """
    base = skills_dir(tool)
    if not user_install_path(base):
        raise OSError("a user skill folder must be outside the project")
    meta = plainfile.inside(base, base / MARKER_DIR)
    marker = _marker(tool)
    top = source / "pstack"
    names = source_skill_names(source)
    if not names:
        raise OSError(f"no skills found in {top / 'skills'}")
    if tool in pstack_bundle.BUNDLE_TOOLS:
        pstack_bundle.prepare_agents(tool, source)
        agents = pstack_bundle.agents_dir(tool, tool_home(tool))
        if not user_install_path(agents) or agents.is_symlink():
            raise OSError("agents must use a user folder outside the project")
        agents.mkdir(parents=True, exist_ok=True)
        guide = plainfile.inside(meta, meta / pstack_bundle.HARNESS[tool])
        if guide.exists() and not guide.is_file():
            raise OSError(f"{guide} is not a file")
    meta.mkdir(parents=True, exist_ok=True)
    plainfile.inside(meta, meta / MARKER)
    record_catalog(len(names), names)
    owned = {str(n) for n in _marker(tool).get("skills", []) if isinstance(n, str)}
    if any(Path(n).name != n or n in {"", "..", MARKER_DIR} for n in owned):
        raise OSError("invalid skill names in the pstack marker")
    texts = marker.get("texts")
    texts = dict(texts) if isinstance(texts, dict) else {}  # what the last install wrote
    installed, adopted, skipped = [], [], []
    for name in names:
        dest = base / name
        exists = os.path.lexists(dest)
        if exists and name not in owned and not adopt:
            skipped.append(name)
            continue
        if exists and name not in owned and adopt:
            adopted.append(name)
        if exists and repair:
            skill = plainfile.inside(base, dest / "SKILL.md")
            original = top / "skills" / name / "SKILL.md"
            if not skill.exists():
                shutil.copyfile(original, skill)
            elif plainfile.read_bytes(skill, follow=False) != plainfile.read_bytes(original):
                continue
            installed.append(name)
            continue
        with tempfile.TemporaryDirectory(prefix="new-", dir=meta) as staging:
            new = Path(staging) / name
            shutil.copytree(top / "skills" / name, new, symlinks=True)
            if tool in pstack_bundle.BUNDLE_TOOLS:
                pstack_bundle.wrap_file(new / "SKILL.md", tool)
            digest = _digest(new)
            _keep(dest, tool, {digest, texts.get(name)})
            _swap(new, dest, Path(staging) / f"{name}.old")
        texts[name] = digest
        installed.append(name)
    if not repair:
        for gone in sorted(owned - set(names)):
            _keep(base / gone, tool, {texts.pop(gone, None)})
            _remove(base / gone)
    for name in ("LICENSE", "LICENSE.md", "LICENSE.txt"):
        license_file = plainfile.inside(meta, meta / "LICENSE")
        if repair and license_file.exists():
            break
        if (top / name).is_file() or (source / name).is_file():
            shutil.copyfile(
                top / name if (top / name).is_file() else source / name, meta / "LICENSE"
            )
            break
    owned_now = [n for n in names if n not in skipped]
    if repair and marker.get("version"):
        version = marker["version"]
        commit = marker.get("commit", "")
        owned_now.extend(sorted(owned - set(names)))
    record = {
        "name": "pstack",
        "version": version,
        "commit": commit,
        "source": REPO_URL,
        "skills": owned_now,
        "catalog": len(names),
        "installed_at": stamp(now()),
        "texts": texts,
    }

    def keep_agent(path: Path, new: str) -> None:
        digest = _hash({".": new.encode()})
        _keep(path, tool, {digest, texts.get(path.name)})
        texts[path.name] = digest

    agents_skipped: list[str] = []
    if tool in pstack_bundle.BUNDLE_TOOLS:
        owned_agents = {str(n) for n in _marker(tool).get("agents", []) if isinstance(n, str)}
        agents_skipped = pstack_bundle.write_bundle(
            tool,
            source,
            tool_home(tool),
            base,
            installed,
            owned_agents,
            repair=repair,
            keep=keep_agent,
        )
        record["agents"] = [
            name for name in pstack_bundle.AGENT_NAMES if name not in agents_skipped
        ]
        record["harness"] = pstack_bundle.HARNESS[tool]
    plainfile.write_text(meta / MARKER, json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return installed, adopted, skipped, agents_skipped


def _claude_steps(row: Row) -> list[list[str]]:
    if row.installed is None:
        steps = [] if _marketplace_known() else [["claude", "plugin", "marketplace", "add", REPO]]
        return [*steps, ["claude", "plugin", "install", PLUGIN, "--scope", "user"]]
    return [
        ["claude", "plugin", "marketplace", "update", MARKETPLACE],
        ["claude", "plugin", "update", PLUGIN, "--scope", "user"],
    ]


def _install_claude(row: Row, yes: bool) -> bool:
    if not user_install_path(tool_home("claude") / "plugins"):
        print("error: use a Claude Code home outside the project")
        return False
    steps = _claude_steps(row)
    verb, done = ("install", "installed") if row.installed is None else ("update", "updated")
    print(f"{row.label}: {verb} pstack (user scope)")
    for argv in steps:
        print(f"  {' '.join(argv)}")
    if not yes:
        return True
    if _which("claude") is None:
        print(
            f"error: {row.label}: the `claude` command is not on PATH, so pstack cannot be "
            f"{done}. Put `claude` on PATH, then run: {COMMAND} --tool claude"
        )
        return False
    for argv in steps:
        code, out = _run(argv)
        if code:
            print(f"error: {row.label}: `{' '.join(argv)}` failed: {out[-400:] or code}")
            return False
    print(f"{row.label}: pstack {done}. Restart Claude Code to load it.")
    return True


def _copy_needed(tool: str, source: Path, commit: str, adopt: bool) -> bool:
    """True when a copy install still has work: version drift, gaps, or adopt collisions."""
    marker = _marker(tool)
    version = (_read_json(source / "pstack" / "plugin.json") or {}).get("version")
    names = source_skill_names(source)
    if marker.get("version") != version or marker.get("commit") != commit:
        return True
    if _has_gaps(tool, names) or (adopt and _unowned_names(tool, names)):
        return True
    owned_agents = {str(n) for n in marker.get("agents", []) if isinstance(n, str)}
    return any(
        name not in owned_agents or path.is_symlink() for name, path in _agent_files(tool).items()
    )


def _agent_files(tool: str) -> dict[str, Path]:
    if tool not in pstack_bundle.BUNDLE_TOOLS:
        return {}
    folder = pstack_bundle.agents_dir(tool, tool_home(tool))
    return {
        name: folder / pstack_bundle.agent_filename(tool, name)
        for name in pstack_bundle.AGENT_NAMES
    }


def _has_gaps(tool: str, names: list[str] | None) -> bool:
    """True when an update can add a skill or an agent. One of the person with the same name
    stays, so it is no gap. With no list of names, nobody can tell, so the update has to look."""
    if names is None:
        return True
    marker, base = _marker(tool), skills_dir(tool)
    owned = {str(n) for n in marker.get("skills", []) if isinstance(n, str)}
    for name in names:
        if not os.path.lexists(base / name):
            return True
        if name in owned and not (base / name / "SKILL.md").is_file():
            return True
    if tool in pstack_bundle.BUNDLE_TOOLS:
        doc = pstack_bundle.HARNESS[tool]
        if marker.get("harness") != doc or not (base / MARKER_DIR / doc).is_file():
            return True
    return not all(path.is_file() for path in _agent_files(tool).values())


def _unowned_names(tool: str, names: list[str]) -> list[str]:
    owned = {str(n) for n in _marker(tool).get("skills", []) if isinstance(n, str)}
    base = skills_dir(tool)
    return [n for n in names if os.path.lexists(base / n) and n not in owned]


def _install_copy(
    row: Row, latest: str | None, yes: bool, cloned: list, adopt: bool, *, repair: bool = False
) -> bool:
    verb = "install" if row.installed is None else "update"
    if adopt and row.installed is not None:
        verb = "adopt"
    target = skills_dir(row.tool)
    if not user_install_path(target):
        print(f"error: use a {row.label} home outside the project")
        return False
    shown = f" {latest}" if latest else ""
    note = " (replace same-named folders)" if adopt else ""
    extra = ""
    if row.tool in pstack_bundle.BUNDLE_TOOLS:
        extra = (
            ", the two agents to "
            f"{clean_path(pstack_bundle.agents_dir(row.tool, tool_home(row.tool)))}"
            f", and {pstack_bundle.HARNESS[row.tool]}"
        )
    print(
        f"{row.label}: {verb} pstack{shown}: copy the skills to {clean_path(target)}{extra}{note}"
    )
    if not yes:
        return True
    try:
        if not cloned:
            cloned.append(checkout())
        source, commit = cloned[0]
        version = (_read_json(source / "pstack" / "plugin.json") or {}).get("version")
        if not _key(version):
            raise OSError("pstack/plugin.json has no version")
        names = source_skill_names(source)
        if not _copy_needed(row.tool, source, commit, adopt):
            record_catalog(len(names), names)
            owned = installed_skill_count(row.tool) or 0
            skipped = _unowned_names(row.tool, names)
            print(
                f"{row.label}: pstack {version} is already there "
                f"({owned} skill(s) installed, {len(skipped)} skipped)."
            )
            if skipped:
                print(
                    f"  skipped {len(skipped)}: kept your own skill(s) with the same name: "
                    f"{', '.join(skipped)}"
                )
                print(f"  to replace them: {COMMAND} --tool {row.tool} --adopt --yes")
            return True
        installed, adopted, skipped, agents_skipped = copy_skills(
            row.tool, source, version, commit, adopt=adopt, repair=repair
        )
    except Exception as exc:
        print(f"error: {row.label}: cannot fetch the pstack skills: {exc}")
        return False
    print(
        f"{row.label}: pstack {version} ({len(installed)} skill(s) installed, "
        f"{len(skipped)} skipped) copied to {clean_path(target)}"
    )
    if adopted:
        print(f"  adopted (replaced) {len(adopted)} same-named folder(s): {', '.join(adopted)}")
    if skipped:
        print(
            f"  skipped {len(skipped)}: kept your own skill(s) with the same name: "
            f"{', '.join(skipped)}"
        )
        print(f"  to replace them: {COMMAND} --tool {row.tool} --adopt --yes")
    if agents_skipped:
        print(
            f"  skipped {len(agents_skipped)}: kept your own agent(s) with the same name: "
            f"{', '.join(agents_skipped)}"
        )
        print(f"  move the conflicting agents aside, then run: {COMMAND} --tool {row.tool} --yes")
    return True


def _row_needs_install(row: Row, latest: str | None, available: int | None, adopt: bool) -> bool:
    if not row.found:
        return False
    state = row.state(latest, available)
    if state in ("missing", "behind", "partial"):
        return True
    return bool(
        adopt
        and row.tool != "claude"
        and row.installed is not None
        and (available is None or row.skills is None or row.skills < available)
    )


def run_install(tool: str | None, yes: bool, adopt: bool = False) -> int:
    """Plan (default) or do (--yes) the install or update.

    With no `tool`, only the found tools that already have pstack are updated. A new
    tool takes `--tool NAME`, or `--tool all` for each tool that is found. With `adopt`
    (also `--all`), same-named skill folders are replaced so every pstack skill is
    installed. Without it, a skill of yours with the same name is kept and counted as
    skipped.
    """
    if tool is None:
        found = [t for t in TOOLS if detected(t)]
        wanted = [t for t in found if installed_version(t) is not None]
    elif tool == "all":
        found = wanted = [t for t in TOOLS if detected(t)]
    elif detected(tool):
        found = wanted = [tool]
    else:
        place = "`agy`" if tool == "antigravity" else clean_path(tool_home(tool))
        print(
            f"error: {TOOLS[tool]} is not on this machine ({place} was not found), so nothing was "
            f"installed. Install {TOOLS[tool]} and start it once. Then run: "
            f"{COMMAND} --tool {tool}"
        )
        return 1
    if not found:
        print(f"No agent tool found (looked for {looked_for()}).")
        print("Nothing was installed. Install one of these tools and start it once.")
        return 0
    if not wanted:
        names = ", ".join(TOOLS[t] for t in found)
        print(f"pstack is on no tool yet, so there is nothing to update. Found: {names}.")
        print(f"To add it to one tool: {ADD_COMMAND}")
        return 0
    latest = latest_version(force=yes)
    available = catalog_count()
    todo = [
        row
        for row in rows()
        if row.tool in wanted and _row_needs_install(row, latest, available, adopt)
    ]
    if not todo:
        if latest is None:
            print("error: latest pstack version unknown. Retry when online.")
            return 1
        names = ", ".join(TOOLS[t] for t in wanted)
        print(f"Nothing to do. pstack is up to date for: {names}.")
        return 0
    cloned: list = []
    ok = True
    for row in todo:
        done = (
            _install_claude(row, yes)
            if row.tool == "claude"
            else _install_copy(row, latest, yes, cloned, adopt)
        )
        ok = ok and done
    if not yes:
        flag = f" --tool {tool}" if tool not in (None, "all") else ""
        adopt_flag = " --adopt" if adopt else ""
        print(f"This is the plan. Nothing changed. To do it: {COMMAND}{flag}{adopt_flag}")
    return 0 if ok else 1


def _what_is_there(tool: str) -> tuple:
    return installed_version(tool), installed_skill_count(tool), _marker(tool)


def update_note() -> str:
    """For `skills_auto_update = true`: update what is behind. It adds no new tool. Never raises.

    Return one line for the session, or an empty string when there was nothing to do.
    """
    try:
        latest = latest_version()
        available = catalog_count()
        names = catalog_names()
        stale = [
            r
            for r in rows()
            if (state := r.state(latest, available)) == "behind"
            or (state == "partial" and _has_gaps(r.tool, names))
        ]
        if not stale:
            return ""
        before = {r.tool: _what_is_there(r.tool) for r in stale}
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = run_install(None, True)
        done = [r for r in stale if before[r.tool] != _what_is_there(r.tool)]
        kept = [x for x in out.getvalue().splitlines() if x.startswith("  kept ")]
        places = sorted({x.rsplit(": ", 1)[1].rpartition("/")[0] for x in kept})
        copies = f" Text that can be yours is kept in {', '.join(places)}." if kept else ""
        if code == 0:
            if not done:
                return ""
            labels = ", ".join(r.label for r in done)
            line = f"pstack updated for {labels} (user level). Restart the agent to load it."
            return f"{line}{copies}\n\n"
        error = next((x for x in out.getvalue().splitlines() if x.startswith("error:")), "")
        why = error.removeprefix("error: ")[:200] or "see `memory skills status`"
        return f"pstack auto-update failed ({why}).{copies}\n\n"
    except Exception:
        return ""


def setup_on_init(memdir: Path, dry_run: bool) -> None:
    """Provision missing skills only on explicit init. Memory remains usable offline."""
    from cairnkit.adapters import BINARIES
    from cairnkit.scrum import needs_install, run_scrum

    failed = False
    try:
        pstack = load_config(memdir)["skills_check"]
        cloned: list = []
        for row in rows():
            if not row.found and not _which(BINARIES[row.tool]):
                continue
            state = row.state(None, catalog_count()) if pstack else "current"
            need_pstack = state != "current" and (
                state != "partial" or _has_gaps(row.tool, catalog_names())
            )
            target = skills_dir(row.tool)
            planned = {target: ["Scrum"]} if needs_install(row.tool) else {}
            folder = tool_home(row.tool) / "plugins" if row.tool == "claude" else target
            if need_pstack and user_install_path(folder):
                planned.setdefault(folder, []).append("pstack")
            if planned:
                plan = " and ".join(
                    f"{' and '.join(names)} in {clean_path(path)}"
                    for path, names in planned.items()
                )
                print(
                    f"{row.label}: set up {plan} for all projects. Use --no-skills to skip this.",
                    flush=True,
                )
            if run_scrum(row.tool, not dry_run, initializing=True):
                failed = True
            if not need_pstack:
                continue
            if row.tool == "claude":
                ok = _install_claude(row, not dry_run)
            else:
                ok = _install_copy(row, None, not dry_run, cloned, False, repair=True)
            if not ok:
                failed = True
    except (OSError, ValueError) as exc:
        print(f"Skill setup failed: {exc}")
        failed = True
    if failed:
        print("Memory is ready. Run `memory init` again to retry skill setup.")
