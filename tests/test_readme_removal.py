"""The README removal steps, taken from the README, delete no notes of another project."""

from __future__ import annotations

import re
import subprocess
import uuid
from pathlib import Path

import pytest
from conftest import git

from cairnkit.cli import main

README = Path(__file__).resolve().parents[1] / "README.md"
SECTION = README.read_text(encoding="utf-8").split("\n## Uninstall\n")[1].split("\n## ")[0]
BLOCKS = re.findall(r"```sh\n(.*?)```", SECTION, re.S)


def project(folder, monkeypatch, *args):
    folder.mkdir(parents=True)
    git(folder, "init", "-q", "-b", "main")
    git(folder, "config", "user.name", "Test")
    git(folder, "config", "user.email", "test@example.invalid")
    (folder / "a").write_text(uuid.uuid4().hex)  # its own first commit
    git(folder, "add", "a")
    git(folder, "commit", "-q", "-m", f"first of {folder}")
    monkeypatch.chdir(folder)
    assert main(["init", "--no-default-rules", *args]) == 0
    return folder


def follow(root, code, capsys, monkeypatch):
    """Do the steps word for word. Return the folder and the files of others that name it."""
    monkeypatch.chdir(root)
    capsys.readouterr()
    main(["status"])
    line = next(x for x in capsys.readouterr().out.splitlines() if x.startswith("memory check:"))
    folder = Path(re.search(r" in (/[^ )]+)", line)[1])
    assert [command.split("#")[0].strip() for command in BLOCKS[0].splitlines()] == [
        "memory status"
    ]
    for command in BLOCKS[1].splitlines():
        words = command.split("#")[0].split()
        if words[0] == "memory":
            assert main(words[1:]) == 0
        else:
            subprocess.run(words, cwd=root, check=True)
    [search] = [line for block in BLOCKS for line in block.splitlines() if line.startswith("find")]
    text = fill(search, folder).replace("~/code", str(code))
    out = subprocess.run(["sh", "-c", text], capture_output=True, text=True, check=True).stdout
    return folder, [line for line in out.splitlines() if f"/{root.name}/" not in line]


def fill(text, folder):
    return text.replace("FOLDER", str(folder)).replace("NAME", folder.name)


def has_notes(root, capsys, monkeypatch):
    monkeypatch.chdir(root)
    capsys.readouterr()
    main(["status"])
    return "\nmemory check: " in capsys.readouterr().out


def test_the_steps_find_the_folder_of_this_project_only(tmp_path, monkeypatch, capsys):
    code = tmp_path / "code"
    first = project(code / "app", monkeypatch)
    first.rename(code / "shop")
    project(code / "app", monkeypatch)
    folder, used = follow(code / "app", code, capsys, monkeypatch)
    assert folder.name == "app-own.memory" and used == []
    folder, _ = follow(code / "shop", code, capsys, monkeypatch)
    assert folder.name == "app.memory"


@pytest.mark.parametrize("kind", ["normal", "path", "no link"])
def test_the_steps_for_each_setup(tmp_path, monkeypatch, capsys, kind):
    code = tmp_path / "code"
    place = tmp_path / "notes" if kind == "path" else code / "one.memory"
    root = project(code / "one", monkeypatch, *(["--path", str(place)] if kind == "path" else []))
    if kind == "no link":
        (root / "memory-bank").unlink()
    assert follow(root, code, capsys, monkeypatch) == (place, [])


@pytest.mark.parametrize("shown_by", ["memory-bank", ".memory-path", "cairnkit-memory"])
@pytest.mark.parametrize("linked", [False, True])
def test_a_shared_folder_is_shown_as_used(tmp_path, monkeypatch, capsys, shown_by, linked):
    code = tmp_path / "code"
    root = project(code / "one", monkeypatch)
    two = project(code / "two", monkeypatch, "--path", str(code / "one.memory"))
    marks = [two / "memory-bank", two / ".memory-path", two / ".git" / "cairnkit-memory"]
    for mark in marks:
        if mark.name != shown_by:
            mark.unlink()
    if linked:  # the folder with the projects can itself be a link
        (tmp_path / "link").symlink_to(code)
    folder, used = follow(root, tmp_path / "link" if linked else code, capsys, monkeypatch)
    assert folder == code / "one.memory"
    assert [line.rsplit("/", 1)[1] for line in used] == [shown_by]


def test_the_last_step_can_be_undone(tmp_path, monkeypatch, capsys):
    assert "rm -r" not in SECTION
    code = tmp_path / "code"
    root = project(code / "one", monkeypatch)
    two = project(code / "two", monkeypatch, "--path", str(code / "one.memory"))
    folder, _ = follow(root, code, capsys, monkeypatch)
    [away] = [line for block in BLOCKS for line in block.splitlines() if line.startswith("mv")]
    [back] = re.findall(r"`(mv FOLDER\.old FOLDER)`", SECTION)
    before = sorted(p.relative_to(folder) for p in folder.rglob("*"))
    assert has_notes(two, capsys, monkeypatch)
    subprocess.run(fill(away, folder).split(), check=True)
    assert not has_notes(two, capsys, monkeypatch)
    subprocess.run(fill(back, folder).split(), check=True)
    assert has_notes(two, capsys, monkeypatch)
    assert set(before) <= {p.relative_to(folder) for p in folder.rglob("*")}
