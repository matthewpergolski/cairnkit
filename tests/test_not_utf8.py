"""One letter in an old encoding, in a file of the person, stops no command and stays as it is."""

from __future__ import annotations

import pytest
from conftest import git

from cairnkit.cli import main
from cairnkit.instructions import END, START

ACCENT = b"caf\xe9"  # Latin-1, so it is not valid UTF-8


def own_hook(repo, name="pre-commit"):
    path = repo / ".git" / "hooks" / name
    path.parent.mkdir(exist_ok=True)
    text = b"#!/bin/sh\n# " + ACCENT + b"\r\nexit 0\n"
    path.write_bytes(text)
    path.chmod(0o755)
    return path, text


def test_an_own_git_hook_gets_the_memory_part_and_keeps_its_bytes(repo, mem):
    path, own = own_hook(repo)
    assert main(["hooks", "install", "--agent", "claude"]) == 0
    text = path.read_bytes()
    assert b"cairnkit hook pre-commit" in text
    assert own.split(b"\n", 1)[1] in text
    assert main(["hooks", "install", "--agent", "claude"]) == 0
    assert path.read_bytes() == text
    assert main(["hooks", "uninstall"]) == 0
    assert path.read_bytes() == own


def test_a_hook_folder_of_the_repo_with_an_old_letter_stops_no_uninstall(repo, mem):
    path, own = own_hook(repo)
    folder = repo / "team-hooks"
    path.parent.rename(folder)
    git(repo, "config", "core.hooksPath", str(folder))
    assert main(["hooks", "uninstall"]) == 0
    assert (folder / path.name).read_bytes() == own


def test_the_git_exclude_file_keeps_its_bytes(repo):
    path = repo / ".git" / "info" / "exclude"
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(ACCENT + b".txt\n")
    assert main(["init", "--no-default-rules"]) == 0
    assert main(["hooks", "install", "--agent", "claude"]) == 0
    lines = path.read_bytes().splitlines()
    assert lines[0] == ACCENT + b".txt"
    assert b"memory-bank" in lines
    assert main(["hooks", "uninstall"]) == 0
    assert path.read_bytes().splitlines()[0] == ACCENT + b".txt"


@pytest.mark.parametrize("name", ["CLAUDE.local.md", ".cursor/rules/cairnkit.mdc"])
def test_a_rules_file_gets_the_block_and_keeps_its_bytes(repo, mem, name):
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"My " + ACCENT + b" rule.\n")
    assert main(["instructions", "--write-instructions"]) == 0
    text = path.read_bytes()
    assert b"cairnkit:start" in text and text.startswith(b"My " + ACCENT + b" rule.\n")
    path.write_bytes(text.replace(b"memory load", b"an old command"))
    assert main(["init", "--refresh"]) == 0
    assert path.read_bytes() == text
    assert main(["hooks", "uninstall"]) == 0
    assert path.read_bytes().strip() == b"My " + ACCENT + b" rule."


def test_the_import_of_the_team_rules_goes_above_an_old_letter(repo, mem):
    (repo / "AGENTS.md").write_text("Team rules.\n")
    git(repo, "add", "AGENTS.md")
    git(repo, "commit", "-qm", "docs")
    path = repo / "CLAUDE.local.md"
    path.write_bytes(ACCENT + b"\n")
    assert main(["instructions", "--write-instructions"]) == 0
    assert path.read_bytes().startswith(b"@AGENTS.md\n\n" + ACCENT + b"\n")


@pytest.mark.parametrize("tracked", [True, False])
def test_a_shared_rules_file_with_an_old_letter_stops_no_refresh(repo, mem, tracked):
    path = repo / "AGENTS.md"
    path.write_bytes(b"# " + ACCENT + b"\n")
    if tracked:
        git(repo, "add", "AGENTS.md")
        git(repo, "commit", "-qm", "docs")
    assert main(["init", "--refresh"]) == 0
    assert path.read_bytes() == b"# " + ACCENT + b"\n"


def test_a_refresh_adds_the_block_to_own_local_rules_with_an_old_letter(repo, mem):
    (repo / "AGENTS.md").write_text(f"{START}\nold rules\n{END}\n")
    git(repo, "add", "AGENTS.md")
    git(repo, "commit", "-qm", "docs")
    path = repo / "CLAUDE.local.md"
    path.write_bytes(ACCENT + b"\n")
    assert main(["init", "--refresh"]) == 0
    assert path.read_bytes().startswith(ACCENT + b"\n")
    assert START.encode() in path.read_bytes()


@pytest.mark.parametrize(
    "agent, rel",
    [("pi", ".pi/extensions/cairnkit.ts"), ("opencode", ".opencode/plugins/cairnkit.js")],
)
def test_a_changed_plugin_file_stays_and_the_other_hooks_go(repo, mem, capsys, agent, rel):
    assert main(["hooks", "install", "--agent", agent]) == 0
    path = repo / rel
    path.write_bytes(path.read_bytes() + b"// " + ACCENT + b"\n")
    before = path.read_bytes()
    for command in (["hooks", "install", "--agent", agent], ["hooks", "uninstall"]):
        capsys.readouterr()
        assert main(command) == 0
        [line] = [x for x in capsys.readouterr().out.splitlines() if str(path) in x]
        assert line.startswith("skip") and "not UTF-8" in line and "still run" in line
        assert path.read_bytes() == before
    assert not (repo / ".git" / "hooks" / "pre-commit").exists()


def test_a_plugin_file_of_the_person_with_an_old_letter_stays(repo, mem, capsys):
    path = repo / ".opencode" / "plugins" / "cairnkit.js"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"// " + ACCENT + b"\n")
    assert main(["hooks", "install", "--agent", "opencode"]) == 0
    assert "the file is not ours" in capsys.readouterr().out
    assert main(["hooks", "uninstall"]) == 0
    assert path.read_bytes() == b"// " + ACCENT + b"\n"
