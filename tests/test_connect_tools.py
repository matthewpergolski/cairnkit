"""A tool found on PATH gets connected with no step. Only real use earns the Codex trust line."""

from __future__ import annotations

import json
import os
import subprocess

import pytest
from conftest import add_worktree, git

from cairnkit import adapters, hooks_cmd
from cairnkit.cli import main
from cairnkit.paths import find_project

TRUST = " /hooks"
TODAY = "2026-11-01T12:00:00+00:00"


@pytest.fixture
def tools(repo, monkeypatch):
    """What `detect` finds. A test changes the list when a tool appears."""
    found = ["claude"]
    monkeypatch.setattr(hooks_cmd, "INSTALL_ON_INIT", True)
    monkeypatch.setattr(adapters, "detect", lambda project: list(found))
    monkeypatch.setenv("MEMORY_NOW", TODAY)
    return found


def session_start(capsys, agent="claude"):
    capsys.readouterr()
    assert main(["hook", "session-start", "--agent", agent]) == 0
    return capsys.readouterr().out


def codex_session(day: str, home=None):
    base = home or os.path.join(os.environ["HOME"], ".codex")
    folder = os.path.join(base, "sessions", *day.split("-"))
    os.makedirs(folder)
    with open(os.path.join(folder, "rollout.jsonl"), "w") as handle:
        handle.write("{}\n")


# --- the Codex trust line -------------------------------------------------------------


def test_the_trust_line_is_silent_when_codex_was_never_used(tools, capsys):
    tools.append("codex")
    assert main(["init"]) == 0
    out = capsys.readouterr().out
    assert "codex" in out and TRUST not in out


def test_the_trust_line_shows_after_any_codex_session(tools, capsys):
    tools.append("codex")
    codex_session("2026-10-20")
    assert main(["init"]) == 0
    assert TRUST in capsys.readouterr().out


def test_a_long_break_does_not_hide_the_trust_line(tools, capsys):
    tools.append("codex")
    codex_session("2020-01-01")
    assert main(["init"]) == 0
    assert TRUST in capsys.readouterr().out


def test_an_empty_codex_home_is_not_use(tools, capsys):
    tools.append("codex")
    os.makedirs(os.path.join(os.environ["HOME"], ".codex", "sessions", "2026", "11", "01"))
    assert main(["init"]) == 0
    assert TRUST not in capsys.readouterr().out


def test_codex_home_moves_with_its_environment_variable(tools, tmp_path, capsys, monkeypatch):
    tools.append("codex")
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "elsewhere"))
    codex_session("2026-10-31", str(tmp_path / "elsewhere"))
    assert main(["init"]) == 0
    assert TRUST in capsys.readouterr().out


def test_status_names_the_trust_step_once_codex_is_in_use(tools, capsys):
    tools.append("codex")
    assert main(["init"]) == 0
    capsys.readouterr()
    assert main(["status"]) == 0
    assert TRUST not in capsys.readouterr().out
    codex_session("2026-10-31")
    assert main(["status"]) == 0
    assert TRUST in capsys.readouterr().out


def test_an_explicit_codex_install_always_names_the_trust_step(tools, capsys):
    assert main(["init"]) == 0
    capsys.readouterr()
    assert main(["hooks", "install", "--agent", "codex"]) == 0
    assert TRUST in capsys.readouterr().out


# --- a tool that appears later --------------------------------------------------------


def test_a_session_start_connects_a_new_tool_and_says_nothing(tools, repo, capsys):
    assert main(["init"]) == 0
    quiet = session_start(capsys)
    tools.append("codex")
    out = session_start(capsys)
    assert "SessionStart" in json.loads((repo / ".codex" / "hooks.json").read_text())["hooks"]
    assert len(out.split()) == len(quiet.split())
    assert git(repo, "status", "--porcelain") == ""


def test_a_tool_on_the_real_path_is_found(repo, tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(hooks_cmd, "INSTALL_ON_INIT", True)
    programs = tmp_path / "programs"
    programs.mkdir()
    monkeypatch.setenv("PATH", f"{programs}{os.pathsep}/usr/bin{os.pathsep}/bin")
    (repo / ".claude").mkdir()
    assert main(["init"]) == 0
    assert not (repo / ".opencode" / "plugins" / "cairnkit.js").exists()
    program = programs / "opencode"
    program.write_text("#!/bin/sh\n")
    program.chmod(0o755)
    session_start(capsys)
    assert (repo / ".opencode" / "plugins" / "cairnkit.js").is_file()


def test_a_git_event_connects_a_new_tool_and_prints_nothing(tools, repo, capsys):
    assert main(["init"]) == 0
    tools.append("cursor")
    capsys.readouterr()
    assert main(["hook", "post-merge"]) == 0
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == ""
    assert (repo / ".cursor" / "hooks.json").is_file()


def test_a_new_tool_reaches_each_linked_worktree(tools, repo, capsys):
    assert main(["init"]) == 0
    other = add_worktree(repo, "other")
    assert main(["load"]) == 0
    assert main(["hooks", "install", "--agent", "claude"]) == 0  # links the worktree
    tools.append("codex")
    session_start(capsys)
    assert (repo / ".codex" / "hooks.json").is_file()
    assert (other / ".codex" / "hooks.json").is_file()


def test_a_tool_chosen_out_stays_out(tools, repo, capsys):
    tools.append("codex")
    assert main(["init", "--no-hooks"]) == 0
    assert main(["hooks", "install", "--agent", "claude"]) == 0
    session_start(capsys)
    assert not (repo / ".codex" / "hooks.json").exists()


def test_a_removed_adapter_does_not_come_back(tools, repo, capsys):
    tools.append("codex")
    assert main(["init"]) == 0
    (repo / ".codex" / "hooks.json").unlink()
    session_start(capsys)
    assert not (repo / ".codex" / "hooks.json").exists()


def test_a_tracked_adapter_is_never_written(tools, repo, capsys):
    assert main(["init"]) == 0
    path = repo / ".codex" / "hooks.json"
    path.parent.mkdir()
    path.write_text('{"mine": true}\n')
    git(repo, "add", "-f", ".codex/hooks.json")
    git(repo, "commit", "-qm", "track it")
    tools.append("codex")
    session_start(capsys)
    assert path.read_text() == '{"mine": true}\n'
    assert git(repo, "status", "--porcelain") == ""


def test_a_bad_config_never_stops_the_session_and_is_tried_again(tools, repo, capsys):
    assert main(["init"]) == 0
    path = repo / ".codex" / "hooks.json"
    path.parent.mkdir()
    path.write_text("{not json")
    tools.append("codex")
    assert "# Project memory" in session_start(capsys)
    assert path.read_text() == "{not json"
    path.unlink()
    session_start(capsys)
    assert path.is_file()


def test_a_memory_from_before_the_record_connects_new_tools_once(tools, repo, capsys):
    assert main(["init"]) == 0
    (repo.parent / "proj.memory" / hooks_cmd.SEEN_FILE).unlink()
    tools.append("codex")
    session_start(capsys)
    assert (repo / ".codex" / "hooks.json").is_file()


def test_no_connected_tool_and_no_record_means_no_sync(tools, repo, capsys):
    assert main(["init", "--no-hooks"]) == 0
    tools.append("codex")
    session_start(capsys)
    assert not (repo / ".claude" / "settings.local.json").exists()
    assert not (repo / ".codex" / "hooks.json").exists()


def test_grok_stops_when_claude_arrives_so_each_hook_runs_once(repo, capsys, monkeypatch):
    found = ["grok"]
    monkeypatch.setattr(hooks_cmd, "INSTALL_ON_INIT", True)
    monkeypatch.setattr(adapters, "detect", lambda project: list(found))
    assert main(["init"]) == 0
    assert (repo / ".grok" / "hooks" / "cairnkit.json").is_file()
    found[:] = ["claude"]
    session_start(capsys, "grok")
    assert (repo / ".claude" / "settings.local.json").is_file()
    assert not (repo / ".grok" / "hooks" / "cairnkit.json").exists()


def test_grok_keeps_its_hooks_beside_cursor(repo, capsys, monkeypatch):
    found = ["cursor"]
    monkeypatch.setattr(hooks_cmd, "INSTALL_ON_INIT", True)
    monkeypatch.setattr(adapters, "detect", lambda project: list(found))
    assert main(["init"]) == 0
    found[:] = ["cursor", "grok"]
    session_start(capsys, "cursor")
    assert (repo / ".cursor" / "hooks.json").is_file()
    assert (repo / ".grok" / "hooks" / "cairnkit.json").is_file()
    assert main(["hooks", "install", "--agent", "cursor"]) == 0
    assert (repo / ".grok" / "hooks" / "cairnkit.json").is_file()


GROK_FILE = ".grok/hooks/cairnkit.json"


@pytest.mark.parametrize("others", [["cursor", "grok"], ["claude", "cursor", "grok"]])
def test_grok_is_connected_when_only_cursor_is(tools, repo, capsys, others):
    """The Claude program can be on the computer and not connected here."""
    tools[:] = others
    assert main(["init", "--no-hooks"]) == 0
    assert main(["hooks", "install", "--agent", "cursor"]) == 0
    session_start(capsys, "cursor")
    assert not (repo / ".claude" / "settings.local.json").exists()
    assert (repo / GROK_FILE).is_file()


def test_grok_that_arrives_beside_a_connected_claude_stays_out(tools, repo, capsys):
    assert main(["init"]) == 0
    tools[:] = ["cursor", "grok"]  # the Claude program is gone, and its hook file is not
    session_start(capsys)
    assert (repo / ".cursor" / "hooks.json").is_file()
    assert not (repo / GROK_FILE).exists()


def test_lost_grok_hooks_are_named_once_and_not_restored(tools, repo, capsys):
    tools[:] = ["grok"]
    assert main(["init"]) == 0
    tools[:] = ["cursor", "grok"]
    assert "Grok has no" not in session_start(capsys, "cursor")
    (repo / GROK_FILE).unlink()  # as 0.4.0 to 0.5.1 did when Cursor arrived
    out = session_start(capsys, "cursor")
    assert out.count("Grok has no cairnkit hooks") == 1
    assert "`memory hooks install --agent grok`" in out
    assert not (repo / GROK_FILE).exists()
    assert "Grok has no" not in session_start(capsys, "cursor")
    assert main(["hooks", "install", "--agent", "grok"]) == 0
    assert (repo / GROK_FILE).is_file() and (repo / ".cursor" / "hooks.json").is_file()


def test_explicit_grok_beside_claude_writes_no_second_file(tools, repo, capsys):
    """Grok runs Claude Code's file. A second file would run each hook twice."""
    tools[:] = ["claude", "grok"]
    assert main(["init"]) == 0
    assert (repo / ".claude" / "settings.local.json").is_file()
    capsys.readouterr()
    assert main(["hooks", "install", "--agent", "grok"]) == 0
    out = capsys.readouterr().out
    assert not (repo / GROK_FILE).exists(), out
    assert "Claude Code" in out and "twice" in out


def test_explicit_grok_beside_a_foreign_claude_file_writes_its_own(tools, repo, capsys):
    tools[:] = ["grok"]
    assert main(["init", "--no-hooks"]) == 0
    path = repo / ".claude" / "settings.local.json"
    path.parent.mkdir(parents=True)
    path.write_text("{}\n")
    capsys.readouterr()
    assert main(["hooks", "install", "--agent", "grok"]) == 0
    assert (repo / GROK_FILE).is_file()
    assert path.read_text() == "{}\n"


def test_a_session_elsewhere_leaves_the_claude_worktree_alone(tools, repo, capsys):
    tools[:] = ["claude"]
    assert main(["init"]) == 0
    other = add_worktree(repo, "other")
    assert main(["load"]) == 0
    assert main(["hooks", "install", "--agent", "claude"]) == 0
    claude = repo / ".claude" / "settings.local.json"
    assert claude.is_file() and (other / ".claude" / "settings.local.json").is_file()
    claude.unlink()
    tools[:] = ["claude", "grok"]
    session_start(capsys, "grok")
    assert (repo / GROK_FILE).is_file()
    assert not (other / GROK_FILE).exists()
    assert (other / ".claude" / "settings.local.json").is_file()


def test_claude_removed_without_cursor_is_told_once(tools, repo, capsys):
    """Cursor is not connected. The next session that prints its notes says so, once."""
    tools[:] = ["grok"]
    assert main(["init"]) == 0
    tools[:] = ["claude", "grok"]
    assert "Grok has no" not in session_start(capsys, "codex")
    assert not (repo / GROK_FILE).exists()
    (repo / ".claude" / "settings.local.json").unlink()
    out = session_start(capsys, "codex")
    assert out.count("Grok has no cairnkit hooks") == 1
    assert "connects" in out and "restores" not in out
    assert not (repo / GROK_FILE).exists()
    assert "Grok has no" not in session_start(capsys, "codex")


def test_upgrade_with_cursor_still_connects_grok(tools, repo, capsys):
    """0.5.1 hid Grok whenever Cursor was installed, and Cursor's file stood for both."""
    tools[:] = ["cursor"]
    assert main(["init"]) == 0
    seen = repo.parent / "proj.memory" / hooks_cmd.SEEN_FILE
    seen.write_text(json.dumps(["claude", "cursor"]) + "\n")
    tools[:] = ["claude", "cursor", "grok"]
    session_start(capsys)
    assert (repo / GROK_FILE).is_file()
    assert not (repo / ".claude" / "settings.local.json").exists()


def test_upgrade_keeps_codex_only_choice(tools, repo, capsys):
    """0.5.1 recorded Claude because the program was there, and the person connected Codex."""
    tools[:] = ["codex"]
    assert main(["init"]) == 0
    seen = repo.parent / "proj.memory" / hooks_cmd.SEEN_FILE
    seen.write_text(json.dumps(["claude", "codex"]) + "\n")
    tools[:] = ["claude", "codex", "grok"]
    session_start(capsys)
    assert not (repo / GROK_FILE).exists()
    assert not (repo / ".claude" / "settings.local.json").exists()


def test_no_message_for_never_connected(tools, repo, capsys):
    tools[:] = ["codex", "grok"]
    assert main(["init", "--no-hooks"]) == 0
    assert main(["hooks", "install", "--agent", "codex"]) == 0
    assert not (repo / GROK_FILE).exists()
    tools.append("cursor")
    out = session_start(capsys, "cursor")
    assert "Grok has no" not in out
    assert "restores" not in out
    assert not (repo / GROK_FILE).exists()
    assert (repo / ".cursor" / "hooks.json").is_file()


@pytest.mark.parametrize(
    "order",
    [
        ["claude", "cursor", "grok"],
        ["claude", "grok", "cursor"],
        ["cursor", "claude", "grok"],
        ["cursor", "grok", "claude"],
        ["grok", "claude", "cursor"],
        ["grok", "cursor", "claude"],
    ],
)
def test_three_tools_in_any_order_leave_one_grok_file(tools, repo, capsys, order):
    tools[:] = [order[0]]
    assert main(["init"]) == 0
    for name in order[1:]:
        tools.append(name)
        session_start(capsys, name)
    claude = (repo / ".claude" / "settings.local.json").is_file()
    grok = (repo / GROK_FILE).is_file()
    assert (repo / ".cursor" / "hooks.json").is_file()
    assert claude and not grok


def test_removing_claude_after_a_normal_init_tells_once(tools, repo, capsys):
    """Claude and Grok at init. Grok is left out by a guess, and losing Claude's file says so."""
    tools[:] = ["claude", "grok"]
    assert main(["init"]) == 0
    assert not (repo / GROK_FILE).exists()
    (repo / ".claude" / "settings.local.json").unlink()
    out = session_start(capsys, "codex")
    assert out.count("Grok has no cairnkit hooks") == 1
    assert not (repo / GROK_FILE).exists()
    tools[:] = ["grok"]
    assert "Grok has no" not in session_start(capsys, "codex")
    assert not (repo / GROK_FILE).exists()


def test_a_claude_only_record_tells_once_when_grok_arrives(tools, repo, capsys):
    tools[:] = ["claude"]
    assert main(["init"]) == 0
    (repo / ".claude" / "settings.local.json").unlink()
    tools[:] = ["codex", "grok"]
    out = session_start(capsys, "codex")
    assert out.count("Grok has no cairnkit hooks") == 1
    assert not (repo / GROK_FILE).exists()
    assert "Grok has no" not in session_start(capsys, "codex")


def test_a_tracked_claude_file_tells_once_and_writes_no_grok_file(tools, repo, capsys):
    path = repo / ".claude" / "settings.local.json"
    path.parent.mkdir()
    path.write_text("{}\n")
    git(repo, "add", "-f", ".claude/settings.local.json")
    git(repo, "commit", "-qm", "track claude settings")
    tools[:] = ["claude", "grok"]
    assert main(["init"]) == 0
    out = session_start(capsys, "codex")
    assert out.count("Grok has no cairnkit hooks") == 1
    assert not (repo / GROK_FILE).exists()
    assert path.read_text() == "{}\n"
    assert "Grok has no" not in session_start(capsys, "codex")


def test_an_old_record_says_connects_not_restores(tools, repo, capsys):
    """0.5.1 stored Grok when it was only noticed. That record cannot prove the hooks existed."""
    tools[:] = ["codex", "grok"]
    assert main(["init", "--no-hooks"]) == 0
    assert main(["hooks", "install", "--agent", "codex"]) == 0
    seen = repo.parent / "proj.memory" / hooks_cmd.SEEN_FILE
    seen.write_text(json.dumps(["codex", "grok"]) + "\n")
    out = session_start(capsys, "codex")
    assert out.count("Grok has no cairnkit hooks") == 1
    assert "connects" in out and "restores" not in out
    assert not (repo / GROK_FILE).exists()
    assert "Grok has no" not in session_start(capsys, "codex")


def test_cursor_already_present_does_not_connect_a_refused_grok(tools, repo, capsys):
    tools[:] = ["codex"]
    assert main(["init"]) == 0
    seen = repo.parent / "proj.memory" / hooks_cmd.SEEN_FILE
    seen.write_text(json.dumps(["claude", "codex"]) + "\n")
    tools[:] = ["claude", "codex", "cursor", "grok"]
    session_start(capsys, "codex")
    assert not (repo / GROK_FILE).exists()
    assert (repo / ".cursor" / "hooks.json").is_file()


def test_cursor_that_arrives_later_does_not_connect_grok(tools, repo, capsys):
    tools[:] = ["codex"]
    assert main(["init"]) == 0
    seen = repo.parent / "proj.memory" / hooks_cmd.SEEN_FILE
    seen.write_text(json.dumps(["claude", "codex"]) + "\n")
    tools[:] = ["claude", "codex", "grok"]
    session_start(capsys, "codex")
    assert not (repo / GROK_FILE).exists()
    tools.append("cursor")
    session_start(capsys, "codex")
    assert not (repo / GROK_FILE).exists()
    assert (repo / ".cursor" / "hooks.json").is_file()


def test_cursor_named_but_not_connected_does_not_connect_grok(tools, repo, capsys):
    tools[:] = ["codex"]
    assert main(["init"]) == 0
    seen = repo.parent / "proj.memory" / hooks_cmd.SEEN_FILE
    seen.write_text(json.dumps(["codex", "cursor"]) + "\n")
    tools[:] = ["codex", "cursor", "grok"]
    session_start(capsys, "codex")
    assert not (repo / GROK_FILE).exists()
    assert not (repo / ".cursor" / "hooks.json").exists()


def test_cursor_after_a_covered_grok_does_not_reconnect(tools, repo, capsys):
    """Init left Grok on Claude's file. Cursor arriving later is not a reason to write Grok's."""
    tools[:] = ["claude", "grok"]
    assert main(["init"]) == 0
    tools.append("cursor")
    session_start(capsys, "codex")
    assert not (repo / GROK_FILE).exists()
    (repo / ".claude" / "settings.local.json").unlink()
    out = session_start(capsys, "codex")
    assert not (repo / GROK_FILE).exists()
    assert out.count("Grok has no cairnkit hooks") == 1
    assert (repo / ".cursor" / "hooks.json").is_file()


def test_grok_that_arrives_under_claude_stays_out_after_cursor(tools, repo, capsys):
    tools[:] = ["claude"]
    assert main(["init"]) == 0
    tools.append("grok")
    session_start(capsys, "codex")
    tools.append("cursor")
    session_start(capsys, "codex")
    (repo / ".claude" / "settings.local.json").unlink()
    out = session_start(capsys, "codex")
    assert not (repo / GROK_FILE).exists()
    assert out.count("Grok has no cairnkit hooks") == 1


def test_explicit_grok_removes_our_extra_file_and_says_so(tools, repo, capsys):
    tools[:] = ["claude", "grok"]
    assert main(["init"]) == 0
    adapters.apply(find_project(), "grok", install=True, dry_run=False)
    assert (repo / GROK_FILE).is_file()
    capsys.readouterr()
    assert main(["hooks", "install", "--agent", "grok"]) == 0
    out = capsys.readouterr().out
    assert not (repo / GROK_FILE).exists(), out
    assert "removes" in out and "twice" in out


def test_explicit_grok_leaves_a_file_that_is_not_ours(tools, repo, capsys):
    tools[:] = ["claude", "grok"]
    assert main(["init"]) == 0
    path = repo / GROK_FILE
    path.parent.mkdir(parents=True)
    path.write_text('{"kept": true}\n')
    capsys.readouterr()
    assert main(["hooks", "install", "--agent", "grok"]) == 0
    assert path.read_text() == '{"kept": true}\n'


def test_an_explicit_grok_install_lets_the_line_show_again(tools, repo, capsys):
    tools[:] = ["grok"]
    assert main(["init"]) == 0
    (repo / GROK_FILE).unlink()
    assert "Grok has no" in session_start(capsys, "codex")
    assert main(["hooks", "install", "--agent", "grok"]) == 0
    tools[:] = ["claude", "grok"]
    assert main(["hooks", "install", "--agent", "claude"]) == 0
    (repo / ".claude" / "settings.local.json").unlink()
    out = session_start(capsys, "codex")
    assert out.count("Grok has no cairnkit hooks") == 1
    assert not (repo / GROK_FILE).exists()


def test_claude_in_this_checkout_leaves_grok_in_the_other(tools, repo, capsys):
    tools[:] = ["grok"]
    assert main(["init"]) == 0
    other = add_worktree(repo, "other")
    assert main(["load"]) == 0
    assert main(["hooks", "install", "--agent", "grok"]) == 0
    assert (repo / GROK_FILE).is_file() and (other / GROK_FILE).is_file()
    tools[:] = ["claude", "grok"]
    code = hooks_cmd.run_install(
        find_project(), "auto", False, True, None, None, quiet=True, this_checkout=True
    )
    assert code == 0
    assert (repo / ".claude" / "settings.local.json").is_file()
    assert not (repo / GROK_FILE).exists()
    assert not (other / ".claude" / "settings.local.json").exists()
    assert (other / GROK_FILE).is_file()


def test_a_tracked_claude_file_does_not_remove_grok(tools, repo, capsys):
    tools[:] = ["grok"]
    assert main(["init"]) == 0
    path = repo / ".claude" / "settings.local.json"
    path.parent.mkdir()
    path.write_text("{}\n")
    git(repo, "add", "-f", ".claude/settings.local.json")
    git(repo, "commit", "-qm", "track claude settings")
    tools[:] = ["claude", "grok"]
    session_start(capsys, "codex")
    assert (repo / GROK_FILE).is_file()
    assert path.read_text() == "{}\n"


def test_the_quiet_path_runs_no_program(tools, repo, monkeypatch):
    assert main(["init"]) == 0
    project = find_project()

    def no_program(*args, **kwargs):
        raise AssertionError(f"a program ran: {args}")

    monkeypatch.setattr(subprocess, "run", no_program)
    monkeypatch.setattr(subprocess, "Popen", no_program)
    hooks_cmd.connect_new_tools(project, None)
