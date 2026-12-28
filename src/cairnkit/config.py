"""Read config.toml from the memory folder."""

from __future__ import annotations

import difflib
import re
import tomllib
from pathlib import Path

from cairnkit import plainfile
from cairnkit.githook import DEFAULT_GUARD_PATTERNS, DEFAULT_IDENTITY_PATTERNS
from cairnkit.secretscan import KnownValues, mask, real_secrets

AUTO_TIDY_MODES = ("auto", "report", "on", "off")
DOCS_STORIES_MODES = ("auto", "board", "off")
# A value that cannot be read gives this mode: it spends no tokens and still tells the owner.
DOCS_STORIES_FALLBACK = "board"
BOOLEAN_KEYS = ("skills_check", "skills_auto_update", "proactive_recall", "thoughts")
DEFAULTS = {
    "areas": {},
    "auto_tidy": "auto",
    "docs_stories": "auto",
    "skills_check": True,
    "skills_auto_update": False,
    "proactive_recall": False,
    "thoughts": False,
    "guard_patterns": DEFAULT_GUARD_PATTERNS,
    "guard_identity_patterns": DEFAULT_IDENTITY_PATTERNS,
}
KNOWN_KEYS = {
    "auto_tidy",
    "docs_stories",
    *BOOLEAN_KEYS,
    "areas",
    "commit_msg_guard",
}
OLD_KEYS = {"short_term_days", "rules_file"}  # an older file may hold them; nothing reads them
OFF_NOTE = "auto-tidy is off until this is fixed"
BOARD_NOTE = f"stories use {DOCS_STORIES_FALLBACK!r} until this is fixed"
_KEY_LINE = re.compile(r"\s*\[?\s*([\w-]+)")
_OPENS = re.compile(r"""=.*(?:[\[{]|\"{3}|'{3})""")  # a value that can go on in the next line


def _defaults() -> dict:
    return {
        key: (value.copy() if isinstance(value, dict | list) else value)
        for key, value in DEFAULTS.items()
    }


def _read(path: Path) -> tuple[dict, list[str], list[str], bool]:
    """Return (settings, errors, warnings, whether auto-tidy must stay off)."""
    if not path.exists():
        return _defaults(), [], [], False
    try:
        data = tomllib.loads(plainfile.read_text(path, encoding="utf-8"))
    except (OSError, ValueError) as exc:
        config = {**_defaults(), "docs_stories": DOCS_STORIES_FALLBACK}
        return config, [f"cannot read it ({exc}); {OFF_NOTE}; {BOARD_NOTE}"], [], True
    return _read_data(data)


def _read_data(data: dict) -> tuple[dict, list[str], list[str], bool]:
    config = _defaults()
    errors: list[str] = []
    warnings: list[str] = []
    off = False
    mode = data.get("auto_tidy")
    if isinstance(mode, bool):
        config["auto_tidy"] = "on" if mode else "off"
    elif _mode_ok(mode):
        config["auto_tidy"] = mode
    elif "auto_tidy" in data:
        errors.append(
            f"auto_tidy = {mode!r} is not one of {', '.join(AUTO_TIDY_MODES)}; {OFF_NOTE}"
        )
        off = True
    stories = data.get("docs_stories")
    if _stories_ok(stories):
        config["docs_stories"] = stories
    elif "docs_stories" in data:
        modes = ", ".join(DOCS_STORIES_MODES)
        errors.append(f"docs_stories = {stories!r} is not one of {modes}; {BOARD_NOTE}")
        config["docs_stories"] = DOCS_STORIES_FALLBACK
    for key in BOOLEAN_KEYS:
        if isinstance(data.get(key), bool):
            config[key] = data[key]
        elif key in data:
            errors.append(f"{key} = {data[key]!r} must be true or false")
    guard = data.get("commit_msg_guard")
    for key, name in (
        ("patterns", "guard_patterns"),
        ("identity_patterns", "guard_identity_patterns"),
    ):
        if isinstance(guard, dict) and isinstance(guard.get(key), list):
            patterns = [str(p) for p in guard[key] if str(p).strip()]
            if patterns:
                config[name] = patterns
    if "commit_msg_guard" in data and not isinstance(guard, dict):
        errors.append("commit_msg_guard must be a table")
    elif isinstance(guard, dict):
        for key in ("patterns", "identity_patterns"):
            if key in guard and not isinstance(guard[key], list):
                errors.append(f"commit_msg_guard.{key} must be a list")
    if isinstance(data.get("areas"), dict):
        config["areas"] = {str(k): str(v) for k, v in data["areas"].items()}
    elif "areas" in data:
        errors.append("areas must be a table")
    for key in sorted(set(data) - KNOWN_KEYS - OLD_KEYS):
        if "auto_tidy" not in data and difflib.get_close_matches(key, ["auto_tidy"], cutoff=0.7):
            errors.append(f"{key} is not a setting; did you mean auto_tidy? {OFF_NOTE}")
            off = True
        elif "docs_stories" not in data and _near_stories(key):
            config["docs_stories"] = _stories_fallback(data[key])
            errors.append(
                f"{key} is not a setting; did you mean docs_stories? stories use "
                f"{config['docs_stories']!r} until this is fixed"
            )
        else:
            warnings.append(f"{key} is not a setting")
    return config, errors, warnings, off


def _mode_ok(mode: object) -> bool:
    return isinstance(mode, bool) or (isinstance(mode, str) and mode in AUTO_TIDY_MODES)


def _stories_ok(mode: object) -> bool:
    return isinstance(mode, str) and mode in DOCS_STORIES_MODES


def _near_stories(key: str) -> bool:
    return bool(difflib.get_close_matches(key.lower(), ["docs_stories"], cutoff=0.7))


def _stories_fallback(value: object) -> str:
    """The mode for a value under a key that is not quite docs_stories: "off" stays off, and any
    other value gives the fallback, which spends no tokens."""
    return "off" if value == "off" else DOCS_STORIES_FALLBACK


def _stories_line(line: str) -> str | None:
    """The docs_stories line that a repair writes for a dropped line, or None for another key."""
    found = _KEY_LINE.match(line)
    if not found or not _near_stories(found.group(1)):
        return None
    try:
        value = tomllib.loads(line).get(found.group(1))
    except ValueError:
        value = None
    return f'docs_stories = "{_stories_fallback(value)}"'


def load_config(memdir: Path) -> dict:
    """Return settings. A bad file or a bad value gives the defaults, and no unattended retire."""
    config, _, _, off = _read(memdir / "config.toml")
    if off:
        config["auto_tidy"] = "off"
    return config


def config_problems(memdir: Path) -> tuple[list[str], list[str]]:
    """Return (errors, warnings) about config.toml, for `memory check`."""
    _, errors, warnings, _ = _read(memdir / "config.toml")
    return [f"config.toml: {e}" for e in errors], [f"config.toml: {w}" for w in warnings]


def _parses(text: str) -> bool:
    try:
        tomllib.loads(text)
    except ValueError:
        return False
    return True


def _settings(text: str) -> list[str]:
    """The lines of a TOML text, where a value over several lines is one item."""
    lines, items = text.splitlines(), []
    while lines:
        size = 1
        if _OPENS.search(lines[0]) and not _parses(lines[0]):
            ends = range(2, len(lines) + 1)
            size = next((n for n in ends if _parses("\n".join(lines[:n]))), 1)
        items.append("\n".join(lines[:size]))
        del lines[:size]
    return items


def _good_settings(items: list[str], known: KnownValues | None) -> tuple[list[str], list[str]]:
    """Return (kept, dropped). An item stays when the file with it has no problem."""
    kept: list[str] = []
    dropped: list[str] = []
    table_dropped = False
    for item in items:
        header = item.lstrip().startswith("[")
        table_dropped = table_dropped and not header
        note = not item.strip() or item.lstrip().startswith("#")
        text = "\n".join([*kept, item])
        if (
            (note or not table_dropped)
            and not any(real_secrets(line, known) for line in item.splitlines())
            and _parses(text)
            and not any(_read_data(tomllib.loads(text))[1:3])
        ):
            kept.append(item)
        else:
            dropped.append(item)
            # The keys of a dropped table must not land in the table above it.
            table_dropped = table_dropped or (header and _parses(item))
    return kept, dropped


def _might_be_auto_tidy(line: str) -> bool:
    found = _KEY_LINE.match(line)
    key = found.group(1).lower() if found else ""
    return "auto" in line.lower() or bool(difflib.get_close_matches(key, ["auto_tidy"], cutoff=0.7))


def _bad_copies(memdir: Path) -> list[Path]:
    return sorted(memdir.glob("config.toml.bad*"))


def _next_bad_copy(memdir: Path) -> Path:
    path, number = memdir / "config.toml.bad", 2
    while path.exists():
        path, number = memdir / f"config.toml.bad.{number}", number + 1
    return path


def secrets_in_config(memdir: Path, known: KnownValues | None) -> list[str]:
    """One error for each line that holds a value. No line goes to the output."""
    problems = []
    for path in (memdir / "config.toml", *_bad_copies(memdir)):
        try:
            lines = plainfile.read_text(path, encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for number, line in enumerate(lines, start=1):
            found = real_secrets(line, known)
            if found:
                problems.append(
                    f"{path.name}:{number}: holds a value that looks secret ({', '.join(found)})"
                )
    return problems


def _mask_bad_copies(memdir: Path, known: KnownValues | None) -> list[str]:
    done = []
    for path in _bad_copies(memdir):
        text = plainfile.read_text(path, encoding="utf-8", errors="replace")
        if any(real_secrets(line, known) for line in text.splitlines()):
            lines = text.splitlines(keepends=True)
            plainfile.write_text(
                plainfile.inside(memdir, path),
                "".join(mask(line, known) for line in lines),
                encoding="utf-8",
            )
            done.append(f"{path.name}: masked the values that look secret.")
    return done


def repair_config(memdir: Path, known: KnownValues | None = None) -> list[str]:
    """Drop what is bad in config.toml, keep a copy, and return what it did.

    It keeps each setting that has no problem. When a dropped line could be the auto_tidy setting,
    the file says `off`, so that a repair never turns unattended retires back on. A dropped
    docs_stories line becomes `board`, so that a repair never starts asks that spend tokens. No
    value that looks secret stays in the file or in the copy.
    """
    path = memdir / "config.toml"
    done = _mask_bad_copies(memdir, known)
    errors, warnings = config_problems(memdir)
    raw = plainfile.read_bytes(path) if path.exists() else b""
    text = raw.decode("utf-8", errors="ignore")
    if not errors and not warnings and not any(real_secrets(x, known) for x in text.splitlines()):
        return done
    copy = _next_bad_copy(memdir)
    has_secret = any(real_secrets(line, known) for line in text.splitlines())
    plainfile.write_bytes(
        plainfile.inside(memdir, copy), mask(text, known).encode() if has_secret else raw
    )
    kept, dropped = _good_settings(_settings(text), known)
    data = tomllib.loads("\n".join(kept))
    if any(_might_be_auto_tidy(line) for line in dropped) and not _mode_ok(data.get("auto_tidy")):
        kept.insert(0, 'auto_tidy = "off"')
    stories = [found for line in dropped if (found := _stories_line(line))]
    if stories and not _stories_ok(data.get("docs_stories")):
        kept.insert(0, stories[-1])
    plainfile.write_text(plainfile.inside(memdir, path), "\n".join(kept) + "\n", encoding="utf-8")
    # A key can hold the value too, so each name passes the mask.
    keys = [mask(m.group(1), known) for x in dropped if (m := _KEY_LINE.match(x))]
    shown = ", ".join(keys) or "bad bytes"
    return [*done, f"config.toml: dropped {shown}. The old file is {copy.name}."]
