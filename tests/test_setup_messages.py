"""What setup says about each app is true: connected, or not connected, why, and what to do."""

from __future__ import annotations

import json
import subprocess
import sys

import pytest
from conftest import add_worktree, git

from cairnkit import adapters, hooks_cmd
from cairnkit.cli import main

APPS = [name for name in adapters.ADAPTERS]
JSON_APPS = [name for name in APPS if adapters.ADAPTERS[name].rel.endswith(".json")]
CODE_APPS = [name for name in APPS if name not in JSON_APPS]


@pytest.fixture
def found(repo, monkeypatch):
    """The apps on the machine. A test sets the list."""
    names = ["claude", "codex"]
    monkeypatch.setattr(hooks_cmd, "INSTALL_ON_INIT", True)
    monkeypatch.setattr(adapters, "detect", lambda project: list(names))
    return names


def track(repo, name, text=None):
    path = repo / adapters.ADAPTERS[name].rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text or ("{}\n" if path.suffix == ".json" else "// mine\n"))
    git(repo, "add", "-f", str(path))
    return path


def init(capsys, *args):
    capsys.readouterr()
    assert main(["init", "--no-skills", *args]) == 0
    return capsys.readouterr().out


def line(out, start):
    return next((row for row in out.splitlines() if row.startswith(start)), "")


@pytest.mark.parametrize("name", APPS)
@pytest.mark.parametrize("args", [(), ("--verbose",)], ids=["short", "verbose"])
def test_an_app_whose_file_git_tracks_is_not_called_connected(found, repo, capsys, name, args):
    other = "codex" if name != "codex" else "pi"
    found[:] = [name, other]
    path = track(repo, name)
    before = path.read_text()
    out = init(capsys, *args)
    connected = line(out, "Agents: " if args else "Agents connected: ")
    assert other in connected and name not in connected
    assert name in line(out, "Not connected: ")
    [why] = [row for row in out.splitlines() if row.startswith(f"skip {path}")]
    assert "tracked by git" in why
    assert ("by hand" if path_is_json(name) else "`memory hooks install`") in why
    assert path.read_text() == before
    assert " /hooks" not in out  # the step that approves hooks needs hooks in place


@pytest.mark.parametrize("name", JSON_APPS)
def test_the_steps_by_hand_connect_the_app_and_git_replaces_no_file(found, repo, capsys, name):
    """`git rm --cached` is no such step: the file is then ignored, so a switch to a branch that
    still holds it replaces it with no question."""
    found[:] = [name]
    path = track(repo, name)
    git(repo, "commit", "-qm", "share it")
    git(repo, "checkout", "-q", "-b", "other")
    path.write_text('{"theirs": 1}\n')
    git(repo, "commit", "-qam", "change it")
    git(repo, "checkout", "-q", "-")
    why = line(init(capsys), f"skip {path}")
    assert "git rm" not in why and "uncommitted" in why
    path.write_text(why[why.index("{") :])
    assert name in line(init(capsys), "Agents connected: ")
    edited = path.read_text()
    switch = subprocess.run(["git", "checkout", "-q", "other"], cwd=repo, capture_output=True)
    assert switch.returncode != 0 and path.read_text() == edited


@pytest.mark.parametrize("name", CODE_APPS)
def test_the_named_steps_connect_the_app(found, repo, capsys, name):
    found[:] = [name]
    path = track(repo, name, adapters.ADAPTERS[name].render() + "// old\n")
    git(repo, "commit", "-qm", "share it")
    why = line(init(capsys), f"skip {path}")
    assert why.index("Keep a copy") < why.index("git rm --cached")
    assert "replaces or deletes" in why
    git(repo, "rm", "-q", "--cached", str(path))
    assert main(["hooks", "install"]) == 0
    assert adapters.holds_ours(path)
    assert name in line(capsys.readouterr().out, "Agents: ")


def of_teammate(monkeypatch, name):
    adapter = adapters.ADAPTERS[name]
    with monkeypatch.context() as theirs:
        theirs.setattr(sys, "executable", "/home/other/python")
        return json.dumps(adapter.add({})) if path_is_json(name) else adapter.render()


def path_is_json(name):
    return adapters.ADAPTERS[name].rel.endswith(".json")


def test_nothing_connected_does_not_say_that_no_tool_is_here(found, repo, capsys):
    found[:] = ["cursor"]
    track(repo, "cursor")
    out = init(capsys)
    assert "Not connected: cursor" in out
    assert "Agents connected" not in out and "No agent tool found" not in out


def test_a_tracked_file_that_already_runs_our_hooks_is_connected(found, repo, capsys):
    found[:] = ["cursor"]
    ours = json.dumps(adapters.ADAPTERS["cursor"].add({}))
    track(repo, "cursor", ours)
    out = init(capsys)
    assert "Agents connected: cursor." in out and "Not connected" not in out


@pytest.mark.parametrize("name", ["pi", "opencode"])
def test_a_file_of_the_owner_is_no_connection_and_the_way_out_is_named(found, repo, capsys, name):
    found[:] = [name]
    path = repo / adapters.ADAPTERS[name].rel
    path.parent.mkdir(parents=True)
    path.write_text("// mine\n")
    out = init(capsys)
    assert f"Not connected: {name}" in out
    why = line(out, f"skip {path}")
    assert "not ours" in why and "memory hooks install" in why


@pytest.mark.parametrize("name", APPS)
def test_the_hooks_of_a_teammate_in_a_tracked_file_are_no_connection(
    found, repo, capsys, monkeypatch, name
):
    """Their file names their Python, which is not on this machine."""
    found[:] = [name]
    path = track(repo, name, of_teammate(monkeypatch, name))
    out = init(capsys)
    assert f"Not connected: {name}" in out
    why = line(out, f"skip {path}")
    assert "another setup" in why
    if path_is_json(name):
        assert "in place of the memory hooks in it" in why


def test_a_broken_file_is_named_as_not_connected(found, repo, capsys):
    path = repo / ".cursor/hooks.json"
    path.parent.mkdir()
    path.write_text("{")
    found[:] = ["cursor", "codex"]
    out = init(capsys)
    assert "Agents connected: codex." in out and "Not connected: cursor" in out


def test_an_app_connected_in_one_checkout_only_says_so(found, repo, capsys):
    found[:] = ["cursor"]
    sibling = add_worktree(repo, "b")
    track(sibling, "cursor")
    out = init(capsys)
    assert "cursor (in 1 of 2 checkouts)" in line(out, "Agents connected: ")


def test_grok_gets_its_own_file_when_claudes_was_skipped(found, repo, capsys):
    found[:] = ["claude", "grok"]
    track(repo, "claude")
    out = init(capsys)
    assert "Not connected: claude." in out and "Agents connected: grok." in out
    assert adapters.holds_ours(repo / adapters.ADAPTERS["grok"].rel)


@pytest.mark.parametrize("tracked", [True, False], ids=["teammate", "older version"])
def test_grok_gets_its_own_file_beside_a_claude_file_of_another_setup(
    found, repo, capsys, monkeypatch, tracked
):
    """That file may not run here, so Grok's own holds each hook until Claude's is put right."""
    found[:] = ["claude", "grok"]
    init(capsys, "--no-hooks")
    path = track(repo, "claude", of_teammate(monkeypatch, "claude"))
    if not tracked:
        git(repo, "rm", "-q", "--cached", str(path))
    before = path.read_text()
    grok = repo / adapters.ADAPTERS["grok"].rel
    for args in (("--dry-run",), ()):
        assert main(["hooks", "install", "--agent", "grok", *args]) == 0
        out = capsys.readouterr().out
        assert line(out, "Agents: ") == "Agents: grok" and "Not connected" not in out
        assert grok.exists() == (not args)
    assert "session-start" in grok.read_text() and path.read_text() == before
    out = init(capsys)
    if tracked:
        assert "Not connected: claude." in out and "Agents connected: grok." in out
        assert "session-start" in grok.read_text()
    else:
        assert "Agents connected: claude, grok." in out and "Not connected" not in out
        assert "session-start" not in grok.read_text() and "pre-compact" in grok.read_text()


def test_a_dry_run_names_what_a_real_run_connects(found, repo, capsys):
    found[:] = ["cursor", "codex"]
    init(capsys, "--no-hooks")
    track(repo, "cursor")
    capsys.readouterr()
    assert main(["hooks", "install", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert line(out, "Agents: ") == "Agents: codex"
    assert "Not connected: cursor" in out


def test_an_uninstall_names_our_hooks_in_a_tracked_file(found, repo, capsys):
    found[:] = ["cursor"]
    path = track(repo, "cursor", json.dumps(adapters.ADAPTERS["cursor"].add({})))
    init(capsys)
    assert main(["hooks", "uninstall"]) == 0
    out = capsys.readouterr().out
    assert f"skip {path}" in out and "may still run" in out
    assert adapters.holds_ours(path)


def test_empty_project_previews_the_same_agent_steps_as_init(found, capsys):
    found[:] = ["generic"]
    preview = init(capsys, "--dry-run")
    actual = init(capsys)
    for out in (preview, actual):
        assert "No agent tool found here." in out
        assert "Agents: generic" not in out and "Generic agent setup" not in out
        assert "memory hooks install --agent generic" in out


def test_init_announces_user_skills_before_install(repo, tmp_path, monkeypatch, capsys):
    from cairnkit import scrum

    home = tmp_path / "tool"
    home.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(home))
    notices = []
    install = scrum.run_scrum

    def check_notice(tool, *args, **kwargs):
        if tool == "codex":
            notices.append(line(capsys.readouterr().out, "Codex: "))
        return install(tool, *args, **kwargs)

    monkeypatch.setattr(scrum, "run_scrum", check_notice)
    for args in (["--dry-run"], [], ["--no-skills"]):
        capsys.readouterr()
        assert main(["init", "--no-hooks", *args]) == 0
        assert "--no-skills" not in capsys.readouterr().out
    assert len(notices) == 2 and notices[0] == notices[1]
    for word in ("Scrum", "pstack", str(home / "skills"), "all projects", "--no-skills"):
        assert word in notices[0]


@pytest.mark.parametrize("event", ["session-start", "subagent-start", "lost"])
def test_init_and_start_give_a_command_unless_path_has_this_installed_tool(
    repo, tmp_path, capsys, monkeypatch, event
):
    import io
    import shlex
    import shutil

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "git").symlink_to(shutil.which("git"))
    monkeypatch.setenv("PATH", str(bin_dir))
    command = f"{shlex.quote(sys.executable)} -P -m cairnkit"
    if event == "lost":
        (repo / "memory-bank").symlink_to(tmp_path / "gone")
    else:
        init(capsys, "--no-hooks")
    tool = tmp_path / "tool"
    installed = tool / "bin" / "memory"
    installed.parent.mkdir(parents=True)
    installed.write_text("#!/bin/sh\nexit 1\n")
    installed.chmod(0o755)
    monkeypatch.setattr(sys, "prefix", str(tool))
    memory = bin_dir / "memory"
    receipt = tool / "uv-receipt.toml"
    for case in ("missing", "other", "temporary", "installed", "gone"):
        if case == "other":
            receipt.write_text("[tool]\n")
            memory.symlink_to(sys.executable)
        elif case == "temporary":
            receipt.unlink()
            memory.unlink()
            memory.symlink_to(installed)
        elif case == "installed":
            receipt.write_text("[tool]\n")
        elif case == "gone":
            installed.unlink()
        if event == "session-start":
            assert init(capsys, "--no-hooks").count(command) == int(case != "installed")
        monkeypatch.setattr(sys, "stdin", io.StringIO("{}"))
        hook = "session-start" if event == "lost" else event
        assert main(["hook", hook, "--agent", "claude"]) == 0
        start = capsys.readouterr().out
        if event != "session-start":
            start = json.loads(start)["hookSpecificOutput"]["additionalContext"]
        assert ("memory init --path" if event == "lost" else "Look up:") in start
        assert start.count(command) == int(case not in ("temporary", "installed"))


def test_windows_only_needs_the_hint_for_a_missing_command(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    for found in (None, "memory.exe"):
        monkeypatch.setattr(adapters.shutil, "which", lambda name, result=found: result)
        assert bool(adapters.command_hint()) == (found is None)
        assert bool(adapters.command_hint(setup=True)) == (found is None)
