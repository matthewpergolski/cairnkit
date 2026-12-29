"""A git hook that leads out of the git folder, or that the person switched off, stays so.
So does one in a language that is not sh."""

from __future__ import annotations

import os
import subprocess

import pytest
from conftest import git

from cairnkit import githook
from cairnkit.cli import main
from cairnkit.paths import find_project

OWN = "#!/bin/sh\necho own\n"


@pytest.fixture
def linked(repo, mem):
    """A tracked script that the pre-commit hook links to."""
    script = repo / "tools" / "pre-commit"
    script.parent.mkdir()
    script.write_text(OWN)
    script.chmod(0o755)
    git(repo, "add", "tools")
    git(repo, "commit", "-q", "-m", "a script")
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.unlink(missing_ok=True)
    hook.symlink_to("../../tools/pre-commit")
    return script


def out(capsys, *args):
    capsys.readouterr()
    assert main(list(args)) == 0
    return capsys.readouterr().out


def test_setup_leaves_the_file_behind_a_link_alone_and_says_so(repo, linked, capsys):
    for args in (["init"], ["hooks", "install"], ["init", "--refresh"]):
        said = out(capsys, *args)
        assert linked.read_text() == OWN
    said = out(capsys, "hooks", "install")
    [line] = [x for x in said.splitlines() if x.startswith("skip pre-commit")]
    assert str(linked) in line and "does not run" in line
    assert git(repo, "status", "--porcelain", "tools").strip() == ""
    assert (repo / ".git/hooks/post-merge").is_file()
    state = githook.hook_state(find_project())
    assert "pre-commit" in state.line and "memory hooks install" not in state.line


@pytest.mark.parametrize("args", [["hooks", "uninstall"], ["init", "--refresh"]])
def test_an_older_block_behind_the_link_goes_and_the_file_is_named(repo, linked, capsys, args):
    linked.write_text("#!/bin/sh\n" + githook._block("true\n") + "echo own\n")
    said = out(capsys, *args)
    assert linked.read_text() == OWN and linked.stat().st_mode & 0o777 == 0o755
    assert any(x.startswith("update") and str(linked) in x for x in said.splitlines())
    assert (repo / ".git/hooks/pre-commit").is_symlink()


def test_a_file_that_held_only_our_block_loses_it_too(repo, linked, capsys):
    linked.write_text("#!/bin/sh\n" + githook._block("true\n"))
    out(capsys, "hooks", "uninstall")
    assert not githook.holds_block(linked.read_text())


def test_a_link_inside_the_git_folder_still_gets_the_hook(repo, mem, capsys):
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.unlink(missing_ok=True)
    real = repo / ".git" / "own-pre-commit"
    real.write_text(OWN)
    real.chmod(0o755)
    hook.symlink_to("../own-pre-commit")
    out(capsys, "hooks", "install")
    assert githook.holds_block(real.read_text()) and hook.is_symlink()


@pytest.mark.parametrize("before", [OWN, "#!/bin/sh\n" + githook._block("true\n") + "echo own\n"])
def test_a_hook_that_is_switched_off_stays_off(repo, mem, capsys, before):
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.unlink(missing_ok=True)
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(before)
    hook.chmod(0o644)
    said = out(capsys, "hooks", "install")
    assert not os.access(hook, os.X_OK)
    [line] = [x for x in said.splitlines() if x.startswith("note") and str(hook) in x]
    assert "off" in line and "chmod +x" in line
    assert "pre-commit" in githook.hook_state(find_project()).line
    out(capsys, "init", "--refresh")
    assert not os.access(hook, os.X_OK)
    subprocess.run(["chmod", "+x", str(hook)], check=True)
    assert githook.is_running(find_project(), "pre-commit")
    hook.chmod(0o644)
    out(capsys, "hooks", "uninstall")
    assert hook.read_text() == OWN and not os.access(hook, os.X_OK)


def test_a_new_hook_runs(repo, mem, capsys):
    out(capsys, "hooks", "install")
    assert os.access(repo / ".git/hooks/pre-commit", os.X_OK)


def own_hook(repo, text, name="pre-commit"):
    hook = repo / ".git" / "hooks" / name
    hook.parent.mkdir(exist_ok=True)
    hook.unlink(missing_ok=True)
    hook.write_text(text)
    hook.chmod(0o755)
    return hook


@pytest.mark.parametrize("line", ["#!/usr/bin/env fish", "#!/bin/tcsh", "#!/usr/bin/python3"])
@pytest.mark.parametrize("older", ["", githook._block("if true; then :; fi\n")])
def test_a_hook_in_another_language_gets_no_sh_code(repo, mem, capsys, line, older):
    """An older version put its block in a fish or csh hook, and the hook then failed."""
    hook = own_hook(repo, f"{line}\n{older}echo own\n")
    said = out(capsys, "hooks", "install")
    assert hook.read_text() == f"{line}\necho own\n"
    [note] = [x for x in said.splitlines() if x.startswith("note") and str(hook) in x]
    assert "not an sh script" in note and "pre-commit.own" in note
    assert "not an sh script" in githook.hook_state(find_project()).line
    out(capsys, "init", "--refresh")
    out(capsys, "hooks", "uninstall")
    assert hook.read_text() == f"{line}\necho own\n"


def test_the_printed_steps_run_both_hooks(repo, mem, capsys):
    hook = own_hook(repo, "#!/usr/bin/env python3\nopen('own-ran', 'w').close()\n")
    said = out(capsys, "hooks", "install")
    last = said.partition("last line of the new pre-commit: ")[2].splitlines()[0].rstrip(".")
    hook.rename(hook.with_name("pre-commit.own"))
    for _ in range(2):
        out(capsys, "hooks", "install")
        if last not in hook.read_text():
            hook.write_text(hook.read_text() + last + "\n")
    assert hook.read_text().count(last) == 1 and githook.is_running(find_project(), "pre-commit")
    git(repo, "commit", "-q", "--allow-empty", "-m", "both")
    assert (repo / "own-ran").exists()


@pytest.mark.parametrize(
    "line", ["#!/bin/bash -e", "#!/bin/sh -eu", "#!/usr/bin/env -S bash -eu", "#!/bin/sh -"]
)
def test_a_shell_hook_with_options_gets_the_part_and_keeps_them(repo, mem, capsys, line):
    text = f"{line}\n: > own-started\nfalse\n: > own-went-on\n"
    hook = own_hook(repo, text, "post-merge")
    for _ in range(2):
        out(capsys, "hooks", "install")
        assert hook.read_text().count(githook.START) == 1
        assert githook.is_running(find_project(), "post-merge")
    subprocess.run([hook, "0"], cwd=repo, check=False)
    assert (repo / "own-started").exists()
    assert (repo / "own-went-on").exists() == ("e" not in line.rpartition("-")[2])
    out(capsys, "hooks", "uninstall")
    assert hook.read_text() == text


def test_a_command_that_fails_in_our_part_does_not_end_a_hook_with_options(repo, mem):
    hook = own_hook(repo, "#!/bin/bash -eu\n: > own-ran\n")
    githook.write_block(hook, 'false\ncairnkit_x="$cairnkit_unset"\n', False)
    assert subprocess.run([hook], cwd=repo, check=False).returncode == 0
    assert (repo / "own-ran").exists()


def test_a_block_that_the_person_put_in_a_hook_with_no_first_line_is_refreshed(repo, mem, capsys):
    hook = own_hook(repo, "echo own\n" + githook._block("true\n") + "echo more\n")
    for _ in range(2):
        out(capsys, "hooks", "install")
        text = hook.read_text()
        assert text.startswith(f"echo own\n{githook.START}\n") and text.endswith("echo more\n")
        assert text.count(githook.START) == 1 and "hook pre-commit" in text
    hook.write_text("echo own\n")
    said = out(capsys, "hooks", "install")
    assert hook.read_text() == "echo own\n" and "has no `#!` line" in said


@pytest.mark.parametrize("gone", [[], ["post-merge"]], ids=["all others run", "one is missing"])
def test_a_hook_that_the_person_set_so_is_no_job_of_the_check(repo, linked, capsys, gone):
    out(capsys, "hooks", "install")
    for name in gone:
        (repo / ".git" / "hooks" / name).unlink()
    said = out(capsys, "check")
    assert gone or any("note: " in x and str(linked) in x for x in said.splitlines())
    to_do = [x for x in said.splitlines() if "are missing" in x]
    assert len(to_do) == len(gone) and all("pre-commit" not in x for x in to_do)
