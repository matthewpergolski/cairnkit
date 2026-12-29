"""A file of the person is never left empty, and two programs do not lose each other's change."""

from __future__ import annotations

import contextlib
import json
import os
import resource
import signal
import subprocess
import sys

import pytest

from cairnkit import adapters, githook, ignore, instructions, plainfile, rules_target, store
from cairnkit.cli import main
from cairnkit.paths import find_project


def leftovers(folder):
    return [p for p in folder.rglob("*") if p.name.startswith(".cairnkit-")]


@contextlib.contextmanager
def limited():
    """A write past 2000 bytes fails, as it does on a full disk."""
    old = resource.getrlimit(resource.RLIMIT_FSIZE)
    handler = signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    resource.setrlimit(resource.RLIMIT_FSIZE, (2000, old[1]))
    try:
        yield
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, old)
        signal.signal(signal.SIGXFSZ, handler)


@pytest.fixture
def small_disk():
    with limited():
        yield


# --- a failed write ------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["plain", "link", "hard link"])
def test_a_failed_write_keeps_the_old_text(tmp_path, small_disk, kind):
    path = tmp_path / "f.json"
    path.write_text("old text")
    asked = path
    if kind == "link":
        asked = tmp_path / "link"
        asked.symlink_to(path)
    if kind == "hard link":
        os.link(path, tmp_path / "other")
    for write in (
        lambda: plainfile.write_text(asked, "n" * 5000),
        lambda: plainfile.write_bytes(asked, b"n" * 5000),
    ):
        with pytest.raises(OSError) as failed:
            write()
        assert str(asked) in str(failed.value)
        assert path.read_text() == "old text"
        assert not leftovers(tmp_path)


def test_a_text_that_the_encoding_cannot_hold_keeps_the_old_text(tmp_path):
    path = tmp_path / "f"
    path.write_text("old text")
    with pytest.raises(UnicodeEncodeError):
        plainfile.write_text(path, "ü", encoding="ascii")
    assert path.read_text() == "old text" and not leftovers(tmp_path)


def test_a_failed_install_keeps_the_settings_and_names_the_file(repo, mem, capsys, small_disk):
    path = repo / ".claude" / "settings.local.json"
    path.parent.mkdir()
    path.write_text(json.dumps({"permissions": {"allow": ["Bash(make *)"]}}))
    before = path.read_bytes()
    assert main(["hooks", "install", "--agent", "claude", "--no-git-hook"]) == 1
    assert "settings.local.json" in capsys.readouterr().err
    assert path.read_bytes() == before


def test_the_block_in_a_local_rules_file_is_utf8_in_each_locale(tmp_path, monkeypatch):
    path = tmp_path / "CLAUDE.local.md"
    path.write_text("Grüße 保密\n", encoding="utf-8")
    real = plainfile.write_text

    def ascii_locale(target, data, encoding=None, errors=None, **more):
        return real(target, data, encoding or "ascii", errors, **more)

    monkeypatch.setattr(plainfile, "write_text", ascii_locale)
    assert instructions.write_block(path) == "appended"
    assert path.read_text(encoding="utf-8").startswith("Grüße 保密\n")


def test_a_failed_export_keeps_the_file_that_it_would_replace(repo, mem, tmp_path, capsys):
    for word in ["one", "two", "three", "four", "five", "six", "seven", "eight"]:
        assert main(["add", f"Trap: {word} " + f"{word} " * 90, "--kind", "trap"]) == 0
    target = tmp_path / "out.md"
    target.write_text("an earlier export")
    with limited():
        assert main(["export", "--output", str(target), "--force"]) == 1
    assert str(target) in capsys.readouterr().err
    assert target.read_text() == "an earlier export" and not leftovers(tmp_path)
    target.chmod(0o644)
    assert main(["export", "--output", str(target), "--force"]) == 0
    assert "seven" in target.read_text() and target.stat().st_mode & 0o777 == 0o600


# --- what a good write keeps -----------------------------------------------------------


def test_rights_links_and_hard_links_stay(tmp_path):
    path = tmp_path / "hook"
    path.write_text("old and longer than the new text")
    path.chmod(0o750)
    link = tmp_path / "link"
    link.symlink_to("hook")
    plainfile.write_text(link, "new")
    assert link.is_symlink() and path.read_text() == "new"
    assert path.stat().st_mode & 0o777 == 0o750
    os.link(path, tmp_path / "second")
    plainfile.write_text(path, "n2")
    assert (tmp_path / "second").read_text() == "n2"
    assert path.stat().st_ino == (tmp_path / "second").stat().st_ino
    assert not leftovers(tmp_path)


def test_a_new_file_gets_the_usual_rights_also_through_a_dangling_link(tmp_path):
    (tmp_path / "want").write_text("")
    (tmp_path / "link").symlink_to("made")
    plainfile.write_text(tmp_path / "link", "x")
    assert (tmp_path / "link").is_symlink() and (tmp_path / "made").read_text() == "x"
    assert (tmp_path / "made").stat().st_mode == (tmp_path / "want").stat().st_mode


def test_a_read_only_file_is_still_refused(tmp_path):
    path = tmp_path / "f"
    path.write_text("old")
    path.chmod(0o444)
    with pytest.raises(PermissionError):
        plainfile.write_text(path, "new")
    assert path.read_text() == "old"


def test_a_file_in_a_folder_that_takes_no_new_file_is_written(tmp_path):
    folder = tmp_path / "d"
    folder.mkdir()
    (folder / "f").write_text("old text")
    folder.chmod(0o555)
    try:
        plainfile.write_text(folder / "f", "new")
        assert (folder / "f").read_text() == "new"
    finally:
        folder.chmod(0o755)


def test_a_reader_never_sees_half_a_file(tmp_path, monkeypatch):
    path = tmp_path / "f"
    path.write_text("old")
    seen = []
    real = os.replace
    monkeypatch.setattr(os, "replace", lambda a, b: (seen.append(path.read_text()), real(a, b))[1])
    plainfile.write_text(path, "new")
    assert seen == ["old"] and path.read_text() == "new"


# --- an empty settings file ---------------------------------------------------------------


@pytest.mark.parametrize("name", ["claude", "codex", "cursor", "antigravity"])
@pytest.mark.parametrize("text", ["", " \n"])
def test_an_empty_settings_file_is_not_taken_for_a_new_one(repo, mem, capsys, name, text):
    path = repo / adapters.ADAPTERS[name].rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    capsys.readouterr()
    assert main(["hooks", "install", "--agent", name, "--no-git-hook"]) == 1
    out = capsys.readouterr().out
    assert str(path) in out and "is empty" in out
    assert path.read_text() == text
    path.unlink()
    assert main(["hooks", "install", "--agent", name, "--no-git-hook"]) == 0
    assert adapters.holds_ours(path)


# --- two programs at once --------------------------------------------------------------------

WORKER = """
import sys, time
from pathlib import Path
from cairnkit import store, plainfile
path, name = Path(sys.argv[1]), sys.argv[2]
for n in range(40):
    with store.changing(path):
        old = plainfile.read_text(path)
        time.sleep(0.001)
        plainfile.write_text(path, old + f"{name}{n}\\n")
"""


@pytest.mark.alone
def test_two_programs_lose_no_change(tmp_path):
    path = tmp_path / "f"
    path.write_text("")
    runs = [subprocess.Popen([sys.executable, "-c", WORKER, str(path), n]) for n in "ab"]
    assert [run.wait(timeout=60) for run in runs] == [0, 0]
    assert sorted(path.read_text().split()) == sorted(f"{a}{n}" for a in "ab" for n in range(40))
    assert [p.name for p in tmp_path.iterdir()] == ["f"]


CHANGES = {
    "settings": lambda p: adapters.apply(find_project(), "claude", True, False),
    "codex": lambda p: adapters.apply(find_project(), "codex", True, False),
    "plugin": lambda p: adapters.apply(find_project(), "pi", True, False),
    "exclude": lambda p: ignore.exclude(find_project(), ["one", "two"]),
    "drop": lambda p: ignore.drop_lines(find_project(), ["own"]),
    "git hook": lambda p: githook.write_block(p, "true\n", False),
    "rules": instructions.write_block,
    "import": rules_target.add_import,
}
FILES = {
    "settings": (".claude/settings.local.json", '{"a": 1}'),
    "codex": (".codex/hooks.json", "{}"),
    "plugin": (".pi/extensions/cairnkit.ts", adapters.HEADERS[0] + "\n"),
    "exclude": (".git/info/exclude", "own\n"),
    "drop": (".git/info/exclude", f"{ignore.HEADER}\nown\n"),
    "git hook": (".git/hooks/pre-commit", "#!/bin/sh\necho own\n"),
    "rules": ("CLAUDE.local.md", "own\n"),
    "import": ("CLAUDE.local.md", "own\n"),
}


@pytest.mark.parametrize("name", CHANGES)
def test_the_lock_covers_the_read_and_the_write(repo, monkeypatch, name):
    path = repo / FILES[name][0]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(FILES[name][1])
    seen = []

    def watched(real, word):
        def call(target, *args, **more):
            if os.path.realpath(target) == os.path.realpath(path):
                seen.append((word, os.path.realpath(path.parent) in map(str, store._held)))
            return real(target, *args, **more)

        return call

    for word in ("read", "write"):
        for kind in ("text", "bytes"):  # a Git hook keeps its bytes
            real = getattr(plainfile, f"{word}_{kind}")
            monkeypatch.setattr(plainfile, f"{word}_{kind}", watched(real, word))
    CHANGES[name](path)
    last = max(i for i, (word, _) in enumerate(seen) if word == "write")
    assert seen[last][1] and ("read", True) in seen[:last], seen


@pytest.mark.alone
def test_a_lock_that_stays_taken_changes_nothing_and_names_the_file(repo, monkeypatch, capsys):
    path = repo / ".claude" / "settings.local.json"
    path.parent.mkdir()
    path.write_text('{"a": 1}')
    monkeypatch.setattr(store, "LOCK_WAIT", 0.1)
    code = (
        "import fcntl, os, sys; f = os.open(sys.argv[1], 0); fcntl.flock(f, 2); "
        "print(1, flush=True); sys.stdin.read()"
    )
    holder = subprocess.Popen(
        [sys.executable, "-c", code, str(path.parent)], stdin=-1, stdout=-1, text=True
    )
    try:
        holder.stdout.readline()
        with pytest.raises(OSError, match=r"settings\.local\.json"):
            adapters.apply(find_project(), "claude", True, False)
        assert path.read_text() == '{"a": 1}'
    finally:
        holder.communicate()
    assert adapters.apply(find_project(), "claude", True, False)


# --- rights while writing, and a link to itself --------------------------------------------


@pytest.mark.parametrize("mode", [0o600, 0o640, 0o755])
@pytest.mark.parametrize("perms", [None, 0o600])
def test_the_temporary_file_never_has_wider_rights(tmp_path, monkeypatch, mode, perms):
    path = tmp_path / "f"
    path.write_text("old")
    path.chmod(mode)
    allowed = mode if perms is None else perms
    seen = []

    def look(name):
        real = getattr(os, name)

        def call(*args, **more):
            done = real(*args, **more)
            seen.extend(p.stat().st_mode & 0o777 for p in leftovers(tmp_path))
            return done

        monkeypatch.setattr(os, name, call)

    for name in ("open", "fsync", "chmod"):
        look(name)
    plainfile.write_text(path, "new", perms=perms)
    assert seen and all(found & ~allowed == 0 for found in seen), [oct(x) for x in seen]
    assert path.stat().st_mode & 0o777 == allowed


@pytest.mark.parametrize("name", ["CLAUDE.local.md", "CLAUDE.md", "AGENTS.md"])
@pytest.mark.parametrize("args", [["init", "--refresh"], ["hooks", "uninstall"]])
def test_a_link_to_itself_gives_a_message(repo, mem, capsys, monkeypatch, name, args):
    from pathlib import Path

    resolve = Path.resolve

    def as_in_python_3_12(self, strict=False):
        if rules_target.is_loop(self):
            raise RuntimeError(f"Symlink loop from {str(self)!r}")
        return resolve(self, strict)

    monkeypatch.setattr(Path, "resolve", as_in_python_3_12)
    (repo / "memory-bank").unlink()
    (repo / "memory-bank").symlink_to("memory-bank")
    assert main(["init"]) == 0  # it puts the right link in its place
    assert (repo / "memory-bank").resolve() == mem.resolve()
    (repo / name).symlink_to(name)
    capsys.readouterr()
    assert main(args) == 0
    out = capsys.readouterr().out
    assert str(repo / name) in out and "leads to itself" in out
    assert (repo / name).is_symlink()
