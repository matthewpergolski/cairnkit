"""Install the bundled standup skill offline. A digest identifies unedited copies."""

import hashlib
import os
import tempfile
from pathlib import Path

from cairnkit import plainfile, skills
from cairnkit.paths import run_git
from cairnkit.selection import clean_path


def _stamp(body: bytes) -> bytes:
    digest = hashlib.sha256(body).hexdigest()
    return body + f"\n<!-- cairnkit scrum sha256={digest} -->\n".encode()


def _install(path: Path, content: bytes, yes: bool) -> str:
    if plainfile.through_link(path.parents[2], path):
        return "kept link"
    exists = path.exists()
    if exists:
        if not path.is_file():
            return "kept custom path"
        old = plainfile.read_bytes(path, follow=False)
        if old == content:
            return "current"
        body, _, _ = old.rpartition(b"\n<!-- cairnkit scrum sha256=")
        if _stamp(body) != old:
            return "kept custom skill"
    if path.parent.is_dir() and run_git(path.parent, "ls-files", "--", path.name):
        return "kept tracked file"
    if yes:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete_on_close=False) as tmp:
            tmp.write(content)
            tmp.close()
            if exists:
                os.replace(tmp.name, path)
            else:
                os.link(tmp.name, path)
    return "update" if exists else "install"


def _content() -> bytes:
    return _stamp(plainfile.read_bytes(Path(__file__).with_name("scrum.md")))


def needs_install(tool: str) -> bool:
    base = skills.skills_dir(tool)
    if not skills.user_install_path(base):
        return False
    try:
        result = _install(base / "scrum" / "SKILL.md", _content(), False)
    except OSError:
        return False
    return result in ("install", "update")


def run_scrum(tool: str | None, yes: bool, *, initializing: bool = False) -> int:
    """An explicit tool may be new. Otherwise install only in detected homes."""
    content = _content()
    if not yes and not initializing:
        print("Scrum plan only. Add --yes to install.")
    failed = False
    found = False
    for name, label in skills.TOOLS.items():
        if tool not in (None, "all", name):
            continue
        base = skills.skills_dir(name)
        present = skills.detected(name)
        if tool != name and not present:
            continue
        found = True
        path = base / "scrum" / "SKILL.md"
        try:
            if not skills.user_install_path(base):
                print(f"{label}: kept project path to avoid changing tracked files")
                continue
            result = _install(path, content, yes)
            if initializing and result == "current":
                continue
            print(f"{label}: {result} scrum at {clean_path(path)}")
        except OSError as exc:
            print(f"{label}: cannot install scrum: {exc}")
            failed = True
    if not found and not initializing:
        print("No agent tools found. Use --tool NAME to select one.")
    return int(failed)
