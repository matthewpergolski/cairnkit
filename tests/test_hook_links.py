"""A git hook that leads out of the git folder, or that the person switched off, stays so."""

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
