"""A tool found on PATH gets connected with no step. Only real use earns the Codex trust line."""

from __future__ import annotations

import io
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import add_worktree, cut_git, git

from cairnkit import adapters, hooks_cmd, refresh
from cairnkit.cli import main
from cairnkit.paths import find_project, resolve_memory_dir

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


CLAUDE_FILE = ".claude/settings.local.json"
GROK_FILE = ".grok/hooks/cairnkit.json"
GROK_LINE = "Grok has no cairnkit hooks"
TWICE_LINE = "Grok runs cairnkit hooks twice"
ALL = {
    "SessionStart",
    "Stop",
    "PostToolUse",
    "PostToolUseFailure",
    "UserPromptSubmit",
    "SubagentStart",
    "PostCompact",
}
CLAUDE_EVENTS = sorted(ALL - {"PostCompact"})
ONLY_COMPACTION = {"PostCompact"}  # Claude Code's file has no hook that Grok runs then


def events(path):
    """The events with a hook of ours in this file, once for each hook. A bad file has none."""
    try:
        hooks = json.loads(path.read_text())["hooks"]
    except (OSError, ValueError, KeyError):
        return []
    return [
        event
        for event, groups in hooks.items()
        for command in adapters._commands(groups)
        if event in ALL and "cairnkit hook" in command
    ]


def grok_runs(checkout):
    """What Grok runs of ours in this checkout, from Claude Code's file and from its own."""
    return sorted([*events(checkout / CLAUDE_FILE), *events(checkout / GROK_FILE)])


def own(checkout):
    """The events that Grok's own file holds."""
    return set(events(checkout / GROK_FILE))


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


@pytest.mark.parametrize("words", [("rev-parse", "--is-inside-git-dir"), ("--git-path", "hooks")])
def test_a_tool_chosen_out_stays_out_after_a_cut(tools, repo, monkeypatch, capsys, words):
    tools.append("codex")
    assert main(["init", "--no-hooks"]) == 0
    with monkeypatch.context() as patch:
        cut = cut_git(patch, *words)
        assert main(["hooks", "install", "--agent", "claude"]) == 1
        assert cut
    session_start(capsys)
    assert (repo / CLAUDE_FILE).is_file()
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


def test_grok_keeps_its_file_when_claude_arrives(tools, repo, capsys):
    """A session start takes no hook away. It names the command that keeps one of each."""
    tools[:] = ["grok"]
    assert main(["init"]) == 0
    before = (repo / GROK_FILE).read_bytes()
    tools[:] = ["claude", "grok"]
    out = session_start(capsys, "codex")  # Grok itself gets the text at its first tool result
    assert (repo / GROK_FILE).read_bytes() == before
    assert set(grok_runs(repo)) == ALL and own(repo) == ALL
    assert out.count(TWICE_LINE) == 1
    assert main(["hooks", "install", "--agent", "grok"]) == 0
    assert grok_runs(repo) == sorted(ALL)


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


@pytest.mark.parametrize("others", [["cursor", "grok"], ["claude", "cursor", "grok"]])
def test_grok_is_connected_when_only_cursor_is(tools, repo, capsys, others):
    """The Claude program can be on the computer and not connected here."""
    tools[:] = others
    assert main(["init", "--no-hooks"]) == 0
    assert main(["hooks", "install", "--agent", "cursor"]) == 0
    session_start(capsys, "cursor")
    assert not (repo / ".claude" / "settings.local.json").exists()
    assert (repo / GROK_FILE).is_file()


def test_grok_that_arrives_beside_a_connected_claude_gets_the_compaction_hook(tools, repo, capsys):
    assert main(["init"]) == 0
    tools[:] = ["cursor", "grok"]  # the Claude program is gone, and its hook file is not
    session_start(capsys)
    assert (repo / ".cursor" / "hooks.json").is_file()
    assert own(repo) == ONLY_COMPACTION and grok_runs(repo) == sorted(ALL)
    assert git(repo, "status", "--porcelain") == ""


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


def test_explicit_grok_beside_claude_runs_each_hook_once(tools, repo, capsys):
    """Grok runs Claude Code's file. A second whole file would run each hook twice."""
    assert main(["init"]) == 0
    assert not (repo / GROK_FILE).exists()
    tools[:] = ["claude", "grok"]
    assert main(["hooks", "install", "--agent", "grok"]) == 0
    assert own(repo) == ONLY_COMPACTION and grok_runs(repo) == sorted(ALL)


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
    before = (other / CLAUDE_FILE).read_bytes()
    (repo / CLAUDE_FILE).unlink()
    tools[:] = ["claude", "grok"]
    session_start(capsys, "grok")
    assert own(repo) == ALL
    assert own(other) == ONLY_COMPACTION and grok_runs(other) == sorted(ALL)
    assert (other / CLAUDE_FILE).read_bytes() == before


def test_grok_goes_on_when_a_claude_that_came_later_goes(tools, repo, capsys):
    """Its own file stayed, so nothing is lost and there is nothing to say."""
    tools[:] = ["grok"]
    assert main(["init"]) == 0
    tools[:] = ["claude", "grok"]
    assert GROK_LINE not in session_start(capsys, "codex")
    (repo / CLAUDE_FILE).unlink()
    out = session_start(capsys, "codex")
    assert GROK_LINE not in out and TWICE_LINE not in out
    assert grok_runs(repo) == sorted(ALL)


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
def test_three_tools_in_any_order_leave_no_hook_out(tools, repo, capsys, order):
    """Each hook runs. When Grok came before Claude, one command ends the double runs."""
    tools[:] = [order[0]]
    assert main(["init"]) == 0
    said = ""
    for name in order[1:]:
        tools.append(name)
        said += session_start(capsys, name)
    assert (repo / ".cursor" / "hooks.json").is_file()
    assert set(grok_runs(repo)) == ALL
    said += session_start(capsys, "codex")
    twice = order.index("grok") < order.index("claude")
    assert said.count(TWICE_LINE) == twice
    assert twice or grok_runs(repo) == sorted(ALL)
    assert main(["hooks", "install", "--agent", "grok"]) == 0
    assert grok_runs(repo) == sorted(ALL)


def test_removing_claude_after_a_normal_init_tells_once(tools, repo, capsys):
    """Claude and Grok at init. Grok ran Claude's file, and losing that file says so."""
    tools[:] = ["claude", "grok"]
    assert main(["init"]) == 0
    assert own(repo) == ONLY_COMPACTION
    (repo / CLAUDE_FILE).unlink()
    out = session_start(capsys, "codex")
    assert out.count(GROK_LINE) == 1
    tools[:] = ["grok"]
    assert GROK_LINE not in session_start(capsys, "codex")
    assert own(repo) == ONLY_COMPACTION
    assert main(["hooks", "install", "--agent", "grok"]) == 0
    assert own(repo) == ALL


def test_a_claude_only_record_tells_once_when_grok_arrives(tools, repo, capsys):
    tools[:] = ["claude"]
    assert main(["init"]) == 0
    (repo / ".claude" / "settings.local.json").unlink()
    tools[:] = ["codex", "grok"]
    out = session_start(capsys, "codex")
    assert out.count("Grok has no cairnkit hooks") == 1
    assert not (repo / GROK_FILE).exists()
    assert "Grok has no" not in session_start(capsys, "codex")


def test_a_tracked_claude_file_without_our_hooks_gives_grok_its_own_file(tools, repo, capsys):
    path = repo / CLAUDE_FILE
    path.parent.mkdir()
    path.write_text("{}\n")
    git(repo, "add", "-f", CLAUDE_FILE)
    git(repo, "commit", "-qm", "track claude settings")
    tools[:] = ["claude", "grok"]
    assert main(["init"]) == 0
    assert own(repo) == ALL
    assert path.read_text() == "{}\n"
    assert GROK_LINE not in session_start(capsys, "codex")
    assert git(repo, "status", "--porcelain") == ""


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
    assert own(repo) == ONLY_COMPACTION
    (repo / CLAUDE_FILE).unlink()
    out = session_start(capsys, "codex")
    assert own(repo) == ONLY_COMPACTION
    assert out.count(GROK_LINE) == 1
    assert (repo / ".cursor" / "hooks.json").is_file()


def test_grok_that_arrives_under_claude_stays_as_it_is_after_cursor(tools, repo, capsys):
    tools[:] = ["claude"]
    assert main(["init"]) == 0
    tools.append("grok")
    session_start(capsys, "codex")
    tools.append("cursor")
    session_start(capsys, "codex")
    (repo / CLAUDE_FILE).unlink()
    out = session_start(capsys, "codex")
    assert own(repo) == ONLY_COMPACTION
    assert out.count(GROK_LINE) == 1


@pytest.mark.parametrize("agent", ["grok", "claude", "auto"])
def test_an_install_keeps_one_of_each_hook_and_says_so(tools, repo, capsys, agent):
    tools[:] = ["claude", "grok"]
    assert main(["init"]) == 0
    write_extra_grok(repo)
    capsys.readouterr()
    assert main(["hooks", "install", "--agent", agent]) == 0
    out = capsys.readouterr().out
    assert own(repo) == ONLY_COMPACTION and grok_runs(repo) == sorted(ALL), out
    assert "no longer holds" in out and "twice" in out
    assert main(["hooks", "install", "--agent", agent]) == 0
    assert "no longer holds" not in capsys.readouterr().out


def test_explicit_grok_keeps_what_a_person_has_in_the_file(tools, repo, capsys):
    tools[:] = ["claude", "grok"]
    assert main(["init"]) == 0
    (repo / GROK_FILE).write_text('{"kept": true}\n')
    assert main(["hooks", "install", "--agent", "grok"]) == 0
    assert json.loads((repo / GROK_FILE).read_text())["kept"] is True
    assert own(repo) == ONLY_COMPACTION


def test_an_explicit_grok_install_lets_the_line_show_again(tools, repo, capsys):
    tools[:] = ["grok"]
    assert main(["init"]) == 0
    (repo / GROK_FILE).unlink()
    assert GROK_LINE in session_start(capsys, "codex")
    assert main(["hooks", "install", "--agent", "grok"]) == 0
    tools[:] = ["claude", "grok"]
    assert main(["hooks", "install", "--agent", "claude"]) == 0
    assert grok_runs(repo) == sorted(ALL)
    (repo / CLAUDE_FILE).unlink()
    out = session_start(capsys, "codex")
    assert out.count(GROK_LINE) == 1
    assert own(repo) == ONLY_COMPACTION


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
    assert (repo / CLAUDE_FILE).is_file() and own(repo) == ONLY_COMPACTION
    assert not (other / CLAUDE_FILE).exists() and own(other) == ALL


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


def test_a_session_start_tries_again_when_git_did_not_answer(tools, repo, monkeypatch, capsys):
    assert main(["init"]) == 0
    tools.append("cursor")
    cursor = adapters.ADAPTERS["cursor"].rel
    with monkeypatch.context() as patch:
        cut = cut_git(patch, "ls-files", "--", cursor)
        session_start(capsys)
        assert cut
    assert not (repo / cursor).exists()
    session_start(capsys)
    assert (repo / cursor).is_file()


def test_the_quiet_path_runs_no_program(tools, repo, monkeypatch):
    assert main(["init"]) == 0
    project = find_project()

    def no_program(*args, **kwargs):
        raise AssertionError(f"a program ran: {args}")

    monkeypatch.setattr(subprocess, "run", no_program)
    monkeypatch.setattr(subprocess, "Popen", no_program)
    hooks_cmd.connect_new_tools(project, None)


# --- Grok runs each hook, and once where that is sure -----------------------------------


def record(repo, *names):
    """Write the record of the apps, as a release left it. With no names, return it."""
    path = repo.parent / "proj.memory" / hooks_cmd.SEEN_FILE
    if names:
        path.write_text(json.dumps(sorted(names)) + "\n")
    return set(json.loads(path.read_text()))


def hook_files(checkout):
    """The hook files with our hooks that Grok runs in this checkout."""
    return [rel for rel in (CLAUDE_FILE, GROK_FILE) if adapters.runs_ours(checkout / rel)]


def write_extra_grok(*checkouts):
    """As `memory hooks install --agent grok` of 0.4.0 to 0.5.1 did beside Claude's file."""
    for checkout in checkouts:
        (checkout / GROK_FILE).parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(adapters.ADAPTERS["grok"].add({}), indent=2) + "\n"
        (checkout / GROK_FILE).write_text(text)


def second_checkout(repo, *connected):
    """A worktree with a link to the memory, where only these apps are connected."""
    other = add_worktree(repo, "other")
    for name, adapter in adapters.ADAPTERS.items():
        if name not in connected:
            (other / adapter.rel).unlink(missing_ok=True)
    assert (other / "memory-bank").is_symlink()
    return other


def session_in(checkout, capsys, monkeypatch, agent="codex"):
    with monkeypatch.context() as there:
        there.chdir(checkout)
        return session_start(capsys, agent)


@pytest.mark.parametrize("seen", [("claude", "grok"), ("claude", "grok-covered"), ("claude",)])
def test_a_session_names_the_double_once_in_each_checkout(tools, repo, capsys, monkeypatch, seen):
    tools[:] = ["claude", "grok"]
    assert main(["init"]) == 0
    other = second_checkout(repo, "claude")
    write_extra_grok(repo, other)
    record(repo, *seen)
    before = (repo / GROK_FILE).read_bytes()
    for checkout in (repo, other):
        out = session_in(checkout, capsys, monkeypatch)
        assert out.count(TWICE_LINE) == 1 and GROK_LINE not in out
        assert CLAUDE_FILE in out and GROK_FILE in out
        assert "`memory hooks install --agent grok`" in out
        assert TWICE_LINE not in session_in(checkout, capsys, monkeypatch)
    assert (repo / GROK_FILE).read_bytes() == (other / GROK_FILE).read_bytes() == before
    assert main(["hooks", "install", "--agent", "grok"]) == 0
    for checkout in (repo, other):
        assert grok_runs(checkout) == sorted(ALL)
        out = session_in(checkout, capsys, monkeypatch)
        assert TWICE_LINE not in out and GROK_LINE not in out


def test_a_settled_double_that_comes_back_is_named_again(tools, repo, capsys):
    tools[:] = ["claude", "grok"]
    assert main(["init"]) == 0
    write_extra_grok(repo)
    assert TWICE_LINE in session_start(capsys)
    assert main(["hooks", "install"]) == 0
    write_extra_grok(repo)
    assert session_start(capsys).count(TWICE_LINE) == 1


def test_no_line_about_a_double_where_grok_is_not_on_the_machine(tools, repo, capsys):
    assert main(["init"]) == 0
    write_extra_grok(repo)
    assert TWICE_LINE not in session_start(capsys)


def test_an_install_takes_only_our_part_of_the_extra_grok_file(tools, repo, capsys):
    tools[:] = ["claude", "grok"]
    assert main(["init"]) == 0
    write_extra_grok(repo)
    path = repo / GROK_FILE
    data = json.loads(path.read_text())
    mine = {"type": "command", "command": "echo mine"}
    data["hooks"]["Stop"][0]["hooks"].append(mine)
    data["note"] = "kept"
    path.write_text(json.dumps(data))
    session_start(capsys)
    assert json.loads(path.read_text()) == data
    assert main(["hooks", "install", "--agent", "grok"]) == 0
    after = json.loads(path.read_text())
    assert after["note"] == "kept" and after["hooks"]["Stop"] == [{"hooks": [mine]}]
    assert set(after["hooks"]) == {"Stop", "PostCompact"}
    before = path.read_bytes()
    session_start(capsys)
    assert path.read_bytes() == before


def other_python(text):
    return text.replace(sys.executable, "/home/other/python")


def without_start(text):
    data = json.loads(text)
    del data["hooks"]["SessionStart"]
    return json.dumps(data)


def narrowed_start(text):
    """The matcher of 0.3.1 to 0.5.1. Grok starts a session as `new` or `load`."""
    return text.replace("startup|resume|clear|compact|new|load", "startup|resume|clear|compact")


def parked(text):
    return text.replace('"hooks": {', '"hooks_off": {', 1)


@pytest.mark.parametrize(
    ("change", "only"),
    [
        (other_python, ALL),
        (lambda text: text + "}", ALL),
        (parked, ALL),
        (without_start, {"SessionStart", "PostCompact"}),
        (narrowed_start, {"SessionStart", "PostCompact"}),
    ],
    ids=["other python", "broken", "parked", "no start", "narrowed start"],
)
def test_grok_keeps_each_hook_that_claudes_file_does_not_surely_run(
    tools, repo, capsys, change, only
):
    tools[:] = ["claude", "grok"]
    assert main(["init"]) == 0
    write_extra_grok(repo)
    claude, grok = repo / CLAUDE_FILE, repo / GROK_FILE
    text = change(claude.read_text())
    assert text != claude.read_text()
    claude.write_text(text)
    git(repo, "add", "-f", CLAUDE_FILE)  # so no install puts it right
    before = grok.read_bytes()
    out = session_start(capsys)
    assert grok.read_bytes() == before
    assert (TWICE_LINE in out) == (only != ALL)
    for agent in ("claude", "grok", "auto"):
        assert main(["hooks", "install", "--agent", agent]) == 0
        assert own(repo) == only
        assert "Not connected: grok" not in capsys.readouterr().out
    assert TWICE_LINE not in session_start(capsys)


def off_in_config(repo, home, monkeypatch):
    (home / ".grok/config.toml").write_text("[compat.claude]\nhooks = false\n")


def off_by_import(repo, home, monkeypatch):
    (home / ".grok/config.toml").write_text("[claude_compat]\nimported = true\n")


def off_in_a_config_that_nobody_can_read(repo, home, monkeypatch):
    (home / ".grok/config.toml").write_text("[compat.claude\n")


def off_in_a_managed_config(repo, home, monkeypatch):
    (home / ".grok/managed_config.toml").write_text("[compat.claude]\nhooks = false\n")


def off_in_groks_other_home(repo, home, monkeypatch):
    (home / "moved").mkdir()
    (home / "moved/config.toml").write_text("[compat.claude]\nhooks = false\n")
    monkeypatch.setenv("GROK_HOME", str(home / "moved"))


def off_by_variable(repo, home, monkeypatch):
    monkeypatch.setenv("GROK_CLAUDE_HOOKS_ENABLED", "0")


def off_in_groks_list(repo, home, monkeypatch):
    (home / ".grok/disabled-hooks").write_text("settings.local:session_start:0\n")


def off_in_claudes_file(repo, home, monkeypatch):
    path = repo / CLAUDE_FILE
    data = json.loads(path.read_text()) if path.exists() else {}
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({**data, "disableAllHooks": True}))


def off_in_claudes_shared_file(repo, home, monkeypatch):
    (repo / ".claude").mkdir(exist_ok=True)
    (repo / ".claude/settings.json").write_text('{"disableAllHooks": true}')


def off_in_claudes_home(repo, home, monkeypatch):
    (home / ".claude").mkdir(exist_ok=True)
    (home / ".claude/settings.json").write_text('{"disableAllHooks": true}')


SWITCHES = [
    off_in_config,
    off_by_import,
    off_in_a_config_that_nobody_can_read,
    off_in_a_managed_config,
    off_in_groks_other_home,
    off_by_variable,
    off_in_groks_list,
    off_in_claudes_file,
    off_in_claudes_shared_file,
    off_in_claudes_home,
]


@pytest.fixture
def grok_home():
    home = Path(os.environ["HOME"])
    (home / ".grok").mkdir(parents=True, exist_ok=True)
    return home


@pytest.mark.parametrize("switch", SWITCHES)
def test_grok_keeps_its_whole_file_when_claudes_hooks_may_be_off_for_it(
    tools, repo, grok_home, capsys, monkeypatch, switch
):
    tools[:] = ["claude", "grok"]
    assert main(["init"]) == 0
    write_extra_grok(repo)
    before = (repo / GROK_FILE).read_bytes()
    switch(repo, grok_home, monkeypatch)
    out = session_start(capsys)
    assert TWICE_LINE not in out and GROK_LINE not in out
    for agent in ("claude", "grok", "auto"):
        assert main(["hooks", "install", "--agent", agent]) == 0
        out = capsys.readouterr().out
        assert "may not run" in out and "no longer holds" not in out
    assert (repo / GROK_FILE).read_bytes() == before


@pytest.mark.parametrize("switch", SWITCHES)
def test_grok_gets_its_whole_file_when_claudes_hooks_may_be_off_for_it(
    tools, repo, grok_home, capsys, monkeypatch, switch
):
    tools[:] = ["claude", "grok"]
    switch(repo, grok_home, monkeypatch)
    assert main(["init"]) == 0
    assert own(repo) == ALL
    assert "may not run" in capsys.readouterr().out


@pytest.mark.parametrize("text", ["[compat.claude]\nhooks = true\n", "[ui]\ntheme = 'dark'\n"])
def test_a_grok_config_that_keeps_claudes_hooks_on_changes_nothing(
    tools, repo, grok_home, capsys, text
):
    (grok_home / ".grok/config.toml").write_text(text)
    (grok_home / ".grok/disabled-hooks").write_text("# settings\nlint:stop:0\n")
    tools[:] = ["claude", "grok"]
    assert main(["init"]) == 0
    assert grok_runs(repo) == sorted(ALL)
    write_extra_grok(repo)
    assert TWICE_LINE in session_start(capsys)


def add_to_line(path, event, change):
    """A person puts something of theirs into our line for this event."""
    data = json.loads(path.read_text())
    [handler] = data["hooks"][event][0]["hooks"]
    handler["command"] = change(handler["command"])
    path.write_text(json.dumps(data, indent=2) + "\n")
    return handler["command"]


def commands(path, event):
    return adapters._commands(json.loads(path.read_text())["hooks"].get(event))


@pytest.mark.parametrize(
    "change",
    [lambda line: f"{line}; echo done", lambda line: f"cd sub && {line}"],
    ids=["after", "before"],
)
@pytest.mark.parametrize(
    ("name", "event"), [("claude", "Stop"), ("grok", "Stop"), ("codex", "Stop")]
)
def test_a_line_that_a_person_added_to_stays(tools, repo, capsys, name, event, change):
    tools[:] = [name]
    assert main(["init"]) == 0
    path = repo / adapters.ADAPTERS[name].rel
    line = add_to_line(path, event, change)
    capsys.readouterr()
    for command in (["hooks", "install", "--agent", name], ["init", "--refresh"]):
        assert main(command) == 0
        assert commands(path, event) == [line]  # and no second line that runs the hook again
        assert len(commands(path, "SessionStart")) == 1
    out = capsys.readouterr().out
    assert f"note {path}" in out and line in out
    assert main(["hooks", "uninstall"]) == 0
    assert line in capsys.readouterr().out
    assert commands(path, event) == [line] and not commands(path, "SessionStart")
    before = path.read_bytes()
    assert main(["init", "--refresh"]) == 0
    session_start(capsys, "generic")
    assert path.read_bytes() == before  # nothing comes back after an uninstall


def test_a_changed_line_in_the_extra_grok_file_stays_at_an_install(tools, repo, capsys):
    tools[:] = ["claude", "grok"]
    assert main(["init"]) == 0
    write_extra_grok(repo)
    line = add_to_line(repo / GROK_FILE, "Stop", lambda line: f"{line}; echo done")
    assert main(["hooks", "install", "--agent", "grok"]) == 0
    assert line in capsys.readouterr().out
    assert own(repo) == {"Stop", "PostCompact"}
    assert commands(repo / GROK_FILE, "Stop") == [line]
    assert TWICE_LINE not in session_start(capsys)  # the command cannot settle that one


@pytest.fixture
def notes(tools, repo, tmp_path, monkeypatch):
    """This project has a memory with one fact. Return the memory of another project."""
    add = ["--area", "x", "--basis", "seen", "--source", "session:1"]
    tools[:] = ["claude", "grok"]
    assert main(["init"]) == 0
    assert main(["add", "The fact of this project.", *add]) == 0
    folder = tmp_path / "other project"
    folder.mkdir()
    with monkeypatch.context() as there:
        there.chdir(folder)
        assert main(["init", "--no-hooks"]) == 0
        assert main(["add", "The fact of the other project.", *add]) == 0
        return resolve_memory_dir(find_project(), None)[0]


def grok_reads(checkout, monkeypatch, capsys, *run):
    """The memory that each hook line gives a Grok session here, as text. `run` is the events."""
    found = ""
    monkeypatch.setenv("GROK_HOOK_EVENT", "x")
    for event in run:
        for rel in (CLAUDE_FILE, GROK_FILE):
            path = checkout / rel
            for line in commands(path, event) if path.exists() else []:
                with monkeypatch.context() as there:
                    if "MEMORY_DIR=" in line:
                        there.setenv("MEMORY_DIR", shlex.split(line)[0].partition("=")[2])
                    payload = {"session_id": "s", "source": "new", "tool_name": "Read"}
                    there.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
                    capsys.readouterr()
                    words = shlex.split(line.partition(";")[0])
                    assert main(words[words.index("hook") :]) == 0
                    found += capsys.readouterr().out
    monkeypatch.delenv("GROK_HOOK_EVENT")
    return found


GROK_SESSION = ("SessionStart", "PostToolUse", "PostCompact", "PostToolUse", "Stop")


@pytest.mark.parametrize("changed", [CLAUDE_EVENTS, ["SessionStart"]], ids=["all", "start"])
@pytest.mark.parametrize(
    "command",
    [["hooks", "install"], ["hooks", "install", "--agent", "grok"], ["init", "--refresh"]],
    ids=["plain", "grok", "refresh"],
)
@pytest.mark.parametrize("before", ["small", "whole", "none"])
def test_a_grok_session_never_loads_two_memories(
    notes, repo, capsys, monkeypatch, command, before, changed
):
    """The person pointed our lines in Claude Code's file at the memory of another project."""
    if before == "whole":
        write_extra_grok(repo)
    elif before == "none":
        (repo / GROK_FILE).unlink()
    claude = repo / CLAUDE_FILE
    for event in changed:
        add_to_line(claude, event, lambda line: f"MEMORY_DIR={shlex.quote(str(notes))} {line}")
    text = claude.read_text()
    capsys.readouterr()
    assert main(command) == 0
    out = capsys.readouterr().out
    seen = grok_reads(repo, monkeypatch, capsys, *GROK_SESSION)
    assert "The fact of this project." not in seen
    if len(changed) > 1:
        assert "The fact of the other project." in seen
    assert claude.read_text() == text and not (repo / GROK_FILE).exists()
    if before != "none" or "--refresh" not in command:  # a refresh looks only at files that exist
        assert "it has no cairnkit hook for" in out and "SessionStart" in out
        assert "PostCompact" in out and "another memory" in out
    assert main(command) == 0
    assert not (repo / GROK_FILE).exists()


@pytest.mark.parametrize("changed", [CLAUDE_EVENTS, ["SessionStart"]], ids=["all", "start"])
def test_a_compaction_loads_no_second_memory_before_any_install(
    notes, repo, capsys, monkeypatch, changed
):
    """Grok's file with the compaction hook was there before the person changed Claude's lines."""
    for event in changed:
        pointed = f"MEMORY_DIR={shlex.quote(str(notes))} "
        add_to_line(repo / CLAUDE_FILE, event, lambda line, pointed=pointed: pointed + line)
    assert own(repo) == ONLY_COMPACTION
    seen = grok_reads(repo, monkeypatch, capsys, *GROK_SESSION)
    assert "The fact of this project." not in seen


def test_a_compaction_loads_the_memory_again_when_the_start_is_ours(
    notes, repo, capsys, monkeypatch
):
    add_to_line(repo / CLAUDE_FILE, "Stop", lambda line: f"{line}; echo done")
    assert main(["hooks", "install", "--agent", "grok"]) == 0
    seen = grok_reads(repo, monkeypatch, capsys, *GROK_SESSION)
    assert seen.count("The fact of this project.") == 2  # after the start and the compaction


def test_grok_keeps_the_hooks_that_nobody_changed_in_claudes_file(tools, repo, capsys):
    """Claude's stop is changed and its prompt hook is gone. Grok needs the second one."""
    tools[:] = ["claude", "grok"]
    assert main(["init"]) == 0
    write_extra_grok(repo)
    line = add_to_line(repo / CLAUDE_FILE, "Stop", lambda line: f"{line}; echo done")
    data = json.loads((repo / CLAUDE_FILE).read_text())
    del data["hooks"]["UserPromptSubmit"]
    (repo / CLAUDE_FILE).write_text(json.dumps(data))
    git(repo, "add", "-f", CLAUDE_FILE)
    capsys.readouterr()
    assert main(["hooks", "install", "--agent", "grok"]) == 0
    assert "it has no cairnkit hook for Stop." in capsys.readouterr().out
    assert own(repo) == {"UserPromptSubmit", "PostCompact"}  # the start is ours, so its memory is
    assert commands(repo / CLAUDE_FILE, "Stop") == [line]


def test_a_changed_line_that_grok_surely_does_not_run_leaves_grok_its_file(
    notes, repo, grok_home, capsys
):
    add_to_line(repo / CLAUDE_FILE, "SessionStart", lambda line: f"MEMORY_DIR=/other {line}")
    off_in_config(repo, grok_home, None)
    capsys.readouterr()
    assert main(["hooks", "install", "--agent", "grok"]) == 0
    out = capsys.readouterr().out
    assert own(repo) == ALL
    assert "may not run" in out and "another memory" not in out


def test_a_setting_that_nobody_can_read_does_not_give_grok_a_second_memory(
    notes, repo, grok_home, capsys
):
    add_to_line(repo / CLAUDE_FILE, "SessionStart", lambda line: f"MEMORY_DIR=/other {line}")
    off_in_a_config_that_nobody_can_read(repo, grok_home, None)
    capsys.readouterr()
    assert main(["hooks", "install", "--agent", "grok"]) == 0
    assert not own(repo) & {"SessionStart", "PostCompact"}
    out = capsys.readouterr().out
    assert "it has no cairnkit hook for" in out and "it holds all hooks" not in out


def test_grok_keeps_its_hooks_beside_a_shared_claude_file_that_does_not_work_here(
    tools, repo, capsys, monkeypatch
):
    """Git tracks a teammate's `.claude/settings.json`. Its lines start a program that is not here,
    and the person connected only Grok."""
    text = json.dumps(adapters.ADAPTERS["claude"].add({})).replace(
        sys.executable, "/home/mate/bin/uv run python"
    )
    shared = repo / ".claude/settings.json"
    shared.parent.mkdir()
    shared.write_text(text)
    git(repo, "add", "-f", ".claude/settings.json")
    git(repo, "commit", "-qm", "share the settings")
    tools[:] = ["grok"]
    assert main(["init"]) == 0
    add = ["--area", "x", "--basis", "seen", "--source", "session:1"]
    assert main(["add", "The fact of this project.", *add]) == 0
    assert own(repo) == ALL
    before = (repo / GROK_FILE).read_bytes()
    for command in (["hooks", "install", "--agent", "grok"], ["init", "--refresh"]):
        capsys.readouterr()
        assert main(command) == 0
        assert "it has no cairnkit hook for" not in capsys.readouterr().out
        assert own(repo) == ALL and (repo / GROK_FILE).read_bytes() == before
    seen = grok_reads(repo, monkeypatch, capsys, *GROK_SESSION)
    assert seen.count("The fact of this project.") == 2  # after the start and the compaction
    assert shared.read_text() == text


@pytest.mark.parametrize("path", ["--path /other", "--path=/other"])
def test_a_cursor_hook_stays_quiet_in_grok_beside_a_claude_line_with_another_memory(
    notes, repo, capsys, monkeypatch, path
):
    """Cursor's own hook here would load the memory of this project too."""
    add_to_line(
        repo / CLAUDE_FILE, "SessionStart", lambda line: line.replace(" hook ", f" hook {path} ")
    )
    monkeypatch.setenv("GROK_HOOK_EVENT", "x")
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"session_id": "s"})))
    capsys.readouterr()
    assert main(["hook", "session-start", "--agent", "cursor"]) == 0
    assert capsys.readouterr().out == ""


def test_a_new_worktree_with_a_changed_claude_line_gives_grok_no_second_memory(tools, repo):
    data = adapters.ADAPTERS["claude"].add({})
    start = data["hooks"]["SessionStart"][0]["hooks"][0]
    start["command"] = f"MEMORY_DIR=/other {start['command']}"
    add = worktree_of_a_branch_with_claudes_file(repo, json.dumps(data))
    tools[:] = ["claude", "grok"]
    assert main(["init"]) == 0
    assert not (add() / GROK_FILE).exists()


def test_a_refresh_keeps_one_of_each_hook(tools, repo, capsys):
    tools[:] = ["claude", "grok"]
    assert main(["init"]) == 0
    write_extra_grok(repo)
    assert main(["init", "--refresh"]) == 0
    assert grok_runs(repo) == sorted(ALL)


def test_a_refresh_gives_grok_its_hooks_back_when_claudes_file_is_gone(tools, repo, capsys):
    tools[:] = ["claude", "grok"]
    assert main(["init"]) == 0
    (repo / CLAUDE_FILE).unlink()
    assert main(["init", "--refresh"]) == 0
    assert own(repo) == ALL


def test_a_dry_run_names_what_the_grok_file_loses_and_changes_nothing(tools, repo, capsys):
    tools[:] = ["grok"]
    assert main(["init"]) == 0
    before = (repo / GROK_FILE).read_bytes()
    capsys.readouterr()
    assert main(["hooks", "install", "--agent", "claude", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert f"would write {repo / GROK_FILE}" in out and "no longer holds" in out
    assert hook_files(repo) == [GROK_FILE] and (repo / GROK_FILE).read_bytes() == before
    assert main(["hooks", "install", "--agent", "claude"]) == 0
    out = capsys.readouterr().out
    assert f"write {repo / GROK_FILE}" in out and "no longer holds" in out
    assert grok_runs(repo) == sorted(ALL)


def test_a_double_in_a_folder_without_git_is_named_and_settled(
    tools, tmp_path, capsys, monkeypatch
):
    folder = tmp_path / "plain"
    folder.mkdir()
    monkeypatch.chdir(folder)
    tools[:] = ["claude", "grok"]
    assert main(["init"]) == 0
    write_extra_grok(folder)
    assert session_start(capsys).count(TWICE_LINE) == 1
    assert own(folder) == ALL
    assert main(["hooks", "install", "--agent", "grok"]) == 0
    assert grok_runs(folder) == sorted(ALL)


def test_no_line_about_a_double_that_no_command_can_settle(
    tools, repo, tmp_path, capsys, monkeypatch
):
    """Git tracks one Grok file, and a link leads to the other."""
    tools[:] = ["claude", "grok"]
    assert main(["init"]) == 0
    other = second_checkout(repo, "claude")
    write_extra_grok(repo, other)
    git(repo, "add", "-f", GROK_FILE)
    (other / ".grok").rename(tmp_path / "elsewhere")
    (other / ".grok").symlink_to(tmp_path / "elsewhere")
    before = (repo / GROK_FILE).read_bytes()
    assert TWICE_LINE not in session_in(repo, capsys, monkeypatch)
    assert TWICE_LINE not in session_in(other, capsys, monkeypatch)
    assert main(["hooks", "install", "--agent", "grok"]) == 0
    assert (repo / GROK_FILE).read_bytes() == (other / GROK_FILE).read_bytes() == before


def test_an_install_leaves_a_grok_file_in_a_form_that_only_its_owner_knows(tools, repo, capsys):
    tools[:] = ["claude", "grok"]
    assert main(["init"]) == 0
    write_extra_grok(repo)
    data = json.loads((repo / GROK_FILE).read_text())
    data["hooks"]["Stop"] = {"moved": data["hooks"]["Stop"]}
    (repo / GROK_FILE).write_text(json.dumps(data))
    assert TWICE_LINE not in session_start(capsys)
    assert main(["hooks", "install", "--agent", "grok"]) == 1
    assert "skip grok" in capsys.readouterr().out
    assert json.loads((repo / GROK_FILE).read_text()) == data


def test_a_new_worktree_runs_each_hook_once_when_the_main_checkout_has_both(tools, repo, capsys):
    tools[:] = ["claude", "grok"]
    assert main(["init"]) == 0
    write_extra_grok(repo)
    other = add_worktree(repo, "other")
    assert grok_runs(other) == sorted(ALL) and own(other) == ONLY_COMPACTION
    assert git(other, "status", "--porcelain") == ""


def test_a_new_worktree_gets_the_grok_file_when_only_grok_is_connected(tools, repo, capsys):
    tools[:] = ["grok"]
    assert main(["init"]) == 0
    assert hook_files(add_worktree(repo, "other")) == [GROK_FILE]


def worktree_of_a_branch_with_claudes_file(repo, text):
    """The branch tracks the file. Start it before setup, and add the worktree after it."""
    git(repo, "checkout", "-q", "-b", "shares")
    (repo / ".claude").mkdir()
    (repo / CLAUDE_FILE).write_text(text)
    git(repo, "add", "-f", CLAUDE_FILE)
    git(repo, "commit", "-qm", "share it")
    git(repo, "checkout", "-q", "main")
    path = repo / ".worktrees" / "shares"

    def add():
        git(repo, "worktree", "add", "-q", str(path), "shares")
        return path

    return add


def test_a_new_worktree_whose_branch_holds_our_claude_hooks_runs_each_once(tools, repo):
    ours = json.dumps(adapters.ADAPTERS["claude"].add({}))
    add = worktree_of_a_branch_with_claudes_file(repo, ours)
    tools[:] = ["grok"]
    assert main(["init"]) == 0
    other = add()
    assert grok_runs(other) == sorted(ALL) and own(other) == ONLY_COMPACTION
    assert own(repo) == ALL


def test_a_new_worktree_whose_branch_holds_another_claude_file_gets_groks(tools, repo):
    add = worktree_of_a_branch_with_claudes_file(repo, "{}\n")
    tools[:] = ["claude", "grok"]
    assert main(["init"]) == 0
    write_extra_grok(repo)
    assert hook_files(add()) == [GROK_FILE]


def test_new_grok_gets_its_whole_file_only_in_the_worktree_without_claudes(tools, repo, capsys):
    assert main(["init"]) == 0
    other = second_checkout(repo)
    tools.append("grok")
    out = session_start(capsys)
    assert own(repo) == ONLY_COMPACTION and own(other) == ALL
    assert grok_runs(repo) == grok_runs(other) == sorted(ALL)
    assert GROK_LINE not in out and TWICE_LINE not in out


def test_a_worktree_where_grok_has_no_hooks_says_so_once(tools, repo, capsys, monkeypatch):
    tools[:] = ["claude", "grok"]
    assert main(["init"]) == 0
    other = second_checkout(repo)
    assert GROK_LINE not in session_start(capsys)  # the main checkout has Claude's file
    assert session_in(other, capsys, monkeypatch).count(GROK_LINE) == 1
    assert hook_files(other) == []  # a file that went is not written again unasked
    assert GROK_LINE not in session_in(other, capsys, monkeypatch)
    (repo / CLAUDE_FILE).unlink()  # the line in one checkout does not silence the other
    assert session_in(repo, capsys, monkeypatch).count(GROK_LINE) == 1
    assert GROK_LINE not in session_in(repo, capsys, monkeypatch)
    assert main(["hooks", "install", "--agent", "grok"]) == 0
    assert own(repo) == own(other) == ALL


@pytest.mark.parametrize("agent", ["codex", "pi", "opencode", "generic"])
def test_another_app_chosen_beside_claude_and_grok_leaves_grok_out(tools, repo, capsys, agent):
    tools[:] = ["claude", "codex", "grok"]
    assert main(["init", "--no-hooks"]) == 0
    assert main(["hooks", "install", "--agent", agent]) == 0
    assert GROK_LINE not in session_start(capsys, "codex")
    tools.append("cursor")
    assert GROK_LINE not in session_start(capsys, "codex")
    assert (repo / ".cursor" / "hooks.json").is_file()
    assert hook_files(repo) == []


def test_another_app_chosen_later_does_not_refuse_a_connected_grok(tools, repo, capsys):
    tools[:] = ["grok"]
    assert main(["init"]) == 0
    tools[:] = ["claude", "codex", "grok"]
    assert main(["hooks", "install", "--agent", "codex"]) == 0
    assert hook_files(repo) == [GROK_FILE]
    (repo / GROK_FILE).unlink()
    assert session_start(capsys, "codex").count(GROK_LINE) == 1


@pytest.mark.parametrize("later", [["grok"], ["claude", "grok"]])
def test_a_plain_install_that_connects_grok_lets_the_line_show_again(tools, repo, capsys, later):
    tools[:] = ["grok"]
    assert main(["init"]) == 0
    (repo / GROK_FILE).unlink()
    assert GROK_LINE in session_start(capsys, "codex")
    tools[:] = later
    assert main(["hooks", "install"]) == 0
    assert grok_runs(repo) == sorted(ALL)
    assert GROK_LINE not in session_start(capsys, "codex")
    for rel in hook_files(repo):
        (repo / rel).unlink()
    assert session_start(capsys, "codex").count(GROK_LINE) == 1
    assert hook_files(repo) == []


def test_a_plain_install_connects_a_grok_that_was_left_out(tools, repo, capsys):
    tools[:] = ["codex", "grok"]
    assert main(["init", "--no-hooks"]) == 0
    assert main(["hooks", "install", "--agent", "codex"]) == 0
    assert main(["hooks", "install"]) == 0
    assert hook_files(repo) == [GROK_FILE]
    (repo / GROK_FILE).unlink()
    assert session_start(capsys, "codex").count(GROK_LINE) == 1


@pytest.mark.parametrize(
    ("seen", "told"),
    [
        (("claude", "codex", "grok-covered"), 1),  # 0.6.0: Grok ran Claude's file
        (("claude", "codex"), 1),  # 0.5.1, which hid Grok beside Claude
        (("claude", "codex", "grok"), 1),
        (("claude", "codex", "grok-not-chosen"), 0),
        (("claude", "codex", "grok-hooks-told", "grok-not-chosen"), 0),
        (("claude", "codex", "grok", "grok-hooks-told"), 0),
    ],
)
def test_the_record_of_an_older_version_still_works(tools, repo, capsys, seen, told):
    """Claude's file is gone. Grok gets no file unasked, also when Cursor arrives."""
    tools[:] = ["codex"]
    assert main(["init"]) == 0
    record(repo, *seen)
    tools[:] = ["claude", "codex", "grok"]
    assert session_start(capsys, "codex").count(GROK_LINE) == told
    tools.append("cursor")
    assert GROK_LINE not in session_start(capsys, "codex")
    assert (repo / ".cursor" / "hooks.json").is_file()
    assert hook_files(repo) == []


def test_a_session_after_0_6_0_changes_no_file_and_an_install_adds_the_compaction(
    tools, repo, capsys
):
    """0.6.0 left Grok on Claude's file and wrote no file for it."""
    tools[:] = ["claude", "grok"]
    assert main(["init"]) == 0
    (repo / GROK_FILE).unlink()
    record(repo, "claude", "grok-covered")
    out = session_start(capsys)
    assert hook_files(repo) == [CLAUDE_FILE]
    assert GROK_LINE not in out and TWICE_LINE not in out
    assert main(["hooks", "install"]) == 0
    assert grok_runs(repo) == sorted(ALL)


def left_by(repo, version, *seen):
    """Claude's hooks and no file for Grok, as a release up to 0.6.0 left them."""
    for checkout in (repo, *(repo / ".worktrees").glob("*")):
        (checkout / GROK_FILE).unlink(missing_ok=True)
    record(repo, *seen)
    path = repo.parent / "proj.memory" / refresh.STAMP
    path.write_text(json.dumps({**json.loads(path.read_text()), "version": version}))


def refreshed(capsys, *more):
    capsys.readouterr()
    assert main(["init", "--refresh", *more]) == 0
    return capsys.readouterr().out


@pytest.mark.parametrize(
    ("version", "seen"),
    [
        ("0.6.0", ("claude", "grok-covered")),  # a plain install of 0.6.0
        ("0.6.0", ("claude", "grok")),  # `memory hooks install --agent grok` of 0.6.0
        ("0.5.1", ("claude", "grok")),
    ],
)
def test_a_refresh_after_an_older_version_gives_grok_the_compaction_hook(
    tools, repo, capsys, version, seen
):
    tools[:] = ["claude", "grok"]
    assert main(["init"]) == 0
    other = second_checkout(repo, "claude")
    left_by(repo, version, *seen)
    out = refreshed(capsys, "--dry-run")
    assert f"would write {repo / GROK_FILE}" in out and own(repo) == set()
    out = refreshed(capsys)
    assert f"write {repo / GROK_FILE}" in out
    assert own(repo) == own(other) == ONLY_COMPACTION
    assert grok_runs(repo) == grok_runs(other) == sorted(ALL)
    assert git(repo, "status", "--short") == ""
    assert GROK_FILE not in refreshed(capsys)  # settled


def test_a_refresh_does_not_bring_back_a_grok_file_that_the_person_removed(
    tools, repo, capsys, monkeypatch
):
    monkeypatch.setattr(refresh, "__version__", "0.6.1")
    tools[:] = ["claude", "grok"]
    assert main(["init"]) == 0
    left_by(repo, "0.6.0", "claude", "grok-covered")
    refreshed(capsys)
    assert own(repo) == ONLY_COMPACTION  # the one time after the update
    (repo / GROK_FILE).unlink()
    for _ in range(2):
        assert GROK_FILE not in refreshed(capsys)
        assert hook_files(repo) == [CLAUDE_FILE]


@pytest.mark.parametrize(
    ("found", "seen"),
    [
        (["claude", "grok"], ("claude", "grok-not-chosen")),  # a choice against Grok
        (["claude"], ("claude", "grok-covered")),  # Grok is no longer on the machine
        (["claude", "grok"], ("claude",)),  # new since: the next session connects it
    ],
)
def test_a_refresh_writes_no_grok_file_that_nobody_wants(tools, repo, capsys, found, seen):
    tools[:] = ["claude", "grok"]
    assert main(["init"]) == 0
    left_by(repo, "0.6.0", *seen)
    tools[:] = found
    refreshed(capsys)
    assert hook_files(repo) == [CLAUDE_FILE]


def test_a_refresh_respects_a_session_start_that_the_person_changed(tools, repo, capsys):
    """That line can load another memory, so the compaction must not load ours."""
    tools[:] = ["claude", "grok"]
    assert main(["init"]) == 0
    add_to_line(repo / CLAUDE_FILE, "SessionStart", lambda line: f"cd /elsewhere && {line}")
    left_by(repo, "0.6.0", "claude", "grok-covered")
    refreshed(capsys)
    assert own(repo) == set()


def test_a_refresh_leaves_grok_alone_where_claudes_hooks_may_be_off(
    tools, repo, grok_home, capsys, monkeypatch
):
    tools[:] = ["claude", "grok"]
    assert main(["init"]) == 0
    left_by(repo, "0.6.0", "claude", "grok-covered")
    off_in_config(repo, grok_home, monkeypatch)
    refreshed(capsys)
    assert own(repo) == set()


def test_a_grok_file_that_is_no_json_does_not_stop_the_refresh(tools, repo, capsys):
    tools[:] = ["claude", "grok"]
    assert main(["init"]) == 0
    left_by(repo, "0.6.0", "claude", "grok-covered")
    (repo / GROK_FILE).write_text("{bad")
    assert f"skip grok: {repo / GROK_FILE}" in refreshed(capsys)
    assert (repo / GROK_FILE).read_text() == "{bad"


def test_nothing_comes_back_for_grok_after_an_uninstall(tools, repo, capsys):
    tools[:] = ["claude", "grok"]
    assert main(["init"]) == 0
    assert main(["hooks", "uninstall"]) == 0
    session_start(capsys, "codex")
    assert main(["init", "--refresh"]) == 0
    assert hook_files(repo) == []


def test_claude_that_cannot_be_connected_names_grok_and_the_next_session_connects_it(
    tools, repo, capsys
):
    """Git tracks the Claude file of a teammate, whose Python is not here."""
    (repo / ".claude").mkdir()
    theirs = other_python(json.dumps(adapters.ADAPTERS["claude"].add({})))
    (repo / CLAUDE_FILE).write_text(theirs)
    git(repo, "add", "-f", CLAUDE_FILE)
    tools[:] = ["claude", "grok"]
    assert main(["init", "--no-hooks"]) == 0
    for args in (["--dry-run"], []):
        capsys.readouterr()
        assert main(["hooks", "install", "--agent", "claude", *args]) == 0
        out = capsys.readouterr().out
        assert "Not connected: claude, grok." in out
        assert "skip grok" in out and "`memory hooks install --agent grok`" in out
    assert "grok" not in record(repo)
    session_start(capsys, "codex")
    assert own(repo) == ALL


def test_claude_whose_hooks_grok_does_not_read_names_grok_too(
    tools, repo, grok_home, capsys, monkeypatch
):
    off_in_config(repo, grok_home, monkeypatch)
    tools[:] = ["claude", "grok"]
    assert main(["init", "--no-hooks"]) == 0
    capsys.readouterr()
    assert main(["hooks", "install", "--agent", "claude"]) == 0
    assert "Not connected: grok." in capsys.readouterr().out
    session_start(capsys, "codex")
    assert own(repo) == ALL


def test_claude_that_grok_runs_too_does_not_name_grok(tools, repo, capsys):
    tools[:] = ["claude", "grok"]
    assert main(["init", "--no-hooks"]) == 0
    capsys.readouterr()
    assert main(["hooks", "install", "--agent", "claude"]) == 0
    assert "Not connected" not in capsys.readouterr().out
    assert "grok" in record(repo)
