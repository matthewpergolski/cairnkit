"""Thoughts is off without a start of Python only when the memory that Python uses says so."""

import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import git
from test_plugin_thoughts import PI, V1, V2

from cairnkit.cli import main
from cairnkit.memory import Memory
from cairnkit.paths import find_project

APPS = {
    "pi": (PI, ".pi/extensions"),
    "opencode1": (V1, ".opencode/plugins"),
    "opencode2": (V2, ".opencode/plugins"),
    "antigravity": ("", ""),
}


@pytest.fixture(params=APPS)
def asks(request, repo, mem, monkeypatch):
    """Connect the app. A call tells whether one read starts Python, and what Python would say."""
    app = request.param
    driver, folder = APPS[app]
    node = shutil.which("node")
    if driver and not node:
        pytest.skip("node needed to run the installed plugins")
    log, python = repo.parent / "starts", repo.parent / "counting-python"
    python.write_text(f'#!/bin/sh\necho "$5" >> {shlex.quote(str(log))}\n')
    python.chmod(0o755)
    with monkeypatch.context() as patched:
        patched.setattr(sys, "executable", str(python))
        assert main(["hooks", "install", "--agent", app.rstrip("12")]) == 0
    if driver:
        script = repo / folder / "driver.mjs"
        script.write_text(driver + 'await read("README.md", false);\n')
        command = [node, *["--experimental-strip-types"] * (app == "pi"), str(script)]
    else:
        hooks = json.loads((repo / ".agents/hooks.json").read_text())["cairnkit"]
        command = shlex.split(hooks["PreInvocation"][0]["command"])

    def ask(cwd=repo):
        monkeypatch.chdir(cwd)
        truth = Memory.open(find_project(), None).config["thoughts"]
        log.write_text("")
        done = subprocess.run(command, cwd=cwd, input="{}", text=True, capture_output=True)
        if "bad option" in done.stderr:
            pytest.skip("node cannot load TypeScript")
        assert done.returncode == 0, done.stderr
        started = [event for event in log.read_text().split() if event != "session-start"]
        return truth, bool(started)

    ask.app = app
    return ask


def setting(memory: Path, on: bool) -> Path:
    (memory / "config.toml").write_text(f"thoughts = {str(on).lower()}\n")
    return memory


def another(mem: Path, place: Path, on: bool) -> Path:
    shutil.copytree(mem, place)
    return setting(place, on)


def point(link: Path, memory: Path) -> None:
    link.unlink(missing_ok=True)
    link.symlink_to(memory, target_is_directory=True)


ON, OFF = (True, True), (False, False)  # what Python would say, and whether Python starts


def test_a_home_path_in_the_variable(repo, mem, asks, monkeypatch):
    setting(mem, False)
    memory = another(mem, Path.home() / "m", True)
    monkeypatch.setenv("MEMORY_DIR", "~/m")
    assert asks() == ON
    setting(memory, False)
    assert asks() == OFF


def test_a_worktree_with_a_link_to_an_older_memory(repo, mem, asks):
    tree = repo.parent / "tree"
    git(repo, "worktree", "add", "-q", str(tree))
    point(tree / "memory-bank", setting(mem, False))
    memory = another(mem, repo.parent / "new.memory", True)
    (repo / ".memory-path").write_text("../new.memory\n")
    assert asks(tree) == ON
    setting(memory, False)
    assert asks(tree) == OFF


@pytest.mark.parametrize("kind", ["tracked link", "real folder"])
def test_a_memory_bank_that_python_does_not_use(repo, mem, asks, kind):
    setting(mem, True)
    bank = repo / "memory-bank"
    if kind == "tracked link":
        point(bank, another(mem, repo.parent / "old.memory", False))
        git(repo, "add", "-f", "memory-bank")
    else:
        bank.unlink()
        another(mem, bank, False)
    assert asks() == ON


def test_a_tracked_path_file(repo, mem, asks):
    setting(mem, True)
    another(mem, repo.parent / "old.memory", False)
    (repo / ".memory-path").write_text("../old.memory\n")
    git(repo, "add", "-f", ".memory-path")
    assert asks() == ON


def test_a_memory_of_the_folder_above(repo, mem, asks):
    setting(mem, True)
    (repo / "memory-bank").unlink()
    point(repo.parent / "memory-bank", another(mem, repo.parent / "old.memory", False))
    assert asks() == ON


def test_a_path_file_with_windows_line_ends(repo, mem, asks):
    setting(mem, False)
    another(mem, repo.parent / "new.memory", True)
    (repo / ".memory-path").write_bytes(b"../new.memory\r\n")
    assert asks() == ON


@pytest.mark.parametrize("place", ["checkout", "subfolder", "worktree", "path file", "variable"])
def test_off_needs_no_python(repo, mem, asks, monkeypatch, place):
    folder = repo
    if place == "subfolder":  # Antigravity runs its hooks here
        folder = repo / ".agents"
        folder.mkdir(exist_ok=True)
    if place == "worktree":
        folder = repo.parent / "a tree"
        git(repo, "worktree", "add", "-q", "-b", "tree", str(folder))
    if place == "path file":
        memory = another(mem, repo.parent / "new memory", False)
        (repo / ".memory-path").write_text(f"{os.path.relpath(memory, repo)}\n")
    if place == "variable":
        monkeypatch.setenv("MEMORY_DIR", str(mem))
    setting(mem, place == "path file")  # there the link names another memory, which is on
    assert asks(folder) == OFF
    setting(mem if place != "path file" else memory, True)
    assert asks(folder) == ON
