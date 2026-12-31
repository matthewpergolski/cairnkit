"""`memory skills status|install`, and the advisory line. Nothing here touches the real machine."""

import errno
import io
import json
import os
import shutil
import tomllib
from pathlib import Path

import pytest
from conftest import git
from test_migrate import old_repo, sibling

from cairnkit import config, skills
from cairnkit.cli import main

CMD = "memory skills install pstack --yes"
ADD = "memory skills install pstack --tool NAME --yes"
SKILLS = ("poteto-mode", "unslop", "tdd")


class World:
    """A fake home, a fake network and a fake `claude` command."""

    def __init__(self, tmp_path: Path, monkeypatch):
        self.home = Path(os.environ["HOME"])
        self.latest = "0.15.32"
        self.fetches = 0
        self.commands: list[list[str]] = []
        self.claude_ok = True
        self.commit = "9580c23696ac8d7abed0c166f2f9918800afb819"
        self.clones = 0
        self.source = tmp_path / "source"
        monkeypatch.setattr(skills, "fetch_text", self._fetch)
        monkeypatch.setattr(
            skills,
            "_which",
            lambda name: (
                "/bin/claude"
                if name == "claude" and self.claude_ok and (self.home / ".claude").is_dir()
                else None
            ),
        )
        monkeypatch.setattr(skills, "_run", self._run)
        monkeypatch.setattr(skills, "checkout", self._checkout)
        self.make_source()

    def _fetch(self, url):
        self.fetches += 1
        if self.latest is None:
            raise OSError("offline")
        return json.dumps({"name": "pstack", "version": self.latest})

    def _run(self, argv, timeout=120):
        self.commands.append(list(argv))
        return 0, ""

    def _checkout(self):
        self.clones += 1
        return self.source, self.commit

    def make_source(self, names=SKILLS, version=None):
        top = self.source / "pstack"
        for old in (top / "skills").glob("*") if (top / "skills").is_dir() else []:
            for f in sorted(old.rglob("*"), reverse=True):
                f.unlink() if f.is_file() else f.rmdir()
            old.rmdir()
        for name in names:
            folder = top / "skills" / name
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "SKILL.md").write_text(f"---\nname: {name}\n---\nBody of {name}.\n")
        (top / "LICENSE").write_text("MIT License\n")
        (top / "plugin.json").write_text(json.dumps({"version": version or self.latest}))
        agents = top / "agents"
        agents.mkdir(parents=True, exist_ok=True)
        (agents / "poteto-agent.md").write_text(
            "---\nname: poteto-agent\n"
            "description: Delegate for poteto-mode runs.\n"
            "model: claude-opus-5-5-xhigh-fast\n---\n"
            "Read the poteto-mode skill before any work.\n"
        )
        (agents / "comment-sicko.md").write_text(
            "---\nname: comment-sicko\n"
            "description: Deletes comments that hide a reshape.\n---\n"
            "Report only.\n"
        )

    def claude(self, version="0.15.32", marketplace=True):
        root = self.home / ".claude" / "plugins"
        path = root / "cache" / "cursor-plugins" / "pstack" / version
        path.mkdir(parents=True)
        (path / "plugin.json").write_text(json.dumps({"name": "pstack", "version": version}))
        entry = {"scope": "user", "installPath": str(path), "version": "wrong"}
        (root / "installed_plugins.json").write_text(
            json.dumps({"version": 2, "plugins": {"pstack@cursor-plugins": [entry]}})
        )
        if marketplace:
            self.marketplace()

    def marketplace(self):
        root = self.home / ".claude" / "plugins"
        root.mkdir(parents=True, exist_ok=True)
        (root / "known_marketplaces.json").write_text(json.dumps({"cursor-plugins": {}}))

    def mark(self, tool, version="0.15.32", names=SKILLS, bundle=True):
        base = skills.skills_dir(tool)
        (base / ".pstack").mkdir(parents=True, exist_ok=True)
        record = {"version": version, "commit": "abc", "skills": list(names)}
        if bundle and tool in ("codex", "opencode"):
            record["agents"] = ["comment-sicko", "poteto-agent"]
            record["harness"] = "codex.md" if tool == "codex" else "opencode.md"
            (base / ".pstack" / record["harness"]).write_text("adapter\n")
            agents = skills.tool_home(tool) / "agents"
            agents.mkdir(parents=True, exist_ok=True)
            suffix = ".toml" if tool == "codex" else ".md"
            for name in record["agents"]:
                (agents / f"{name}{suffix}").write_text("agent\n")
        (base / ".pstack" / "install.json").write_text(json.dumps(record))
        for name in names:
            (base / name).mkdir(exist_ok=True)
            (base / name / "SKILL.md").write_text("x")
        return base

    def dirs(self, *names):
        for name in names:
            (self.home / name).mkdir(parents=True, exist_ok=True)

    def find(self, *tools):
        """Create the user-level home folder that means each tool is present."""
        for tool in tools:
            folder = skills.tool_home(tool)
            if tool == "antigravity":
                folder = self.home / ".gemini" / "antigravity-cli"
            folder.mkdir(parents=True, exist_ok=True)


@pytest.fixture
def world(tmp_path, monkeypatch):
    return World(tmp_path, monkeypatch)


def run(capsys, *argv):
    capsys.readouterr()
    code = main(list(argv))
    return code, capsys.readouterr().out


# --- status -------------------------------------------------------------------------


def test_status_reports_claude_code_installed_and_current(world, capsys):
    world.claude("0.15.32")
    code, out = run(capsys, "skills", "status")
    assert code == 0
    line = next(x for x in out.splitlines() if "Claude Code" in x)
    assert "0.15.32" in line and "up to date" in line
    assert "latest: 0.15.32" in out


def test_status_takes_the_version_from_the_plugin_json(world, capsys):
    world.claude("0.15.30")  # installed_plugins.json says "wrong"
    _, out = run(capsys, "skills", "status")
    line = next(x for x in out.splitlines() if "Claude Code" in x)
    assert "0.15.30" in line and "behind" in line and "0.15.32" in line


def test_status_names_each_tool_that_it_finds_or_not(world, capsys):
    world.dirs(".codex")
    _, out = run(capsys, "skills", "status")
    assert "Codex" in out and "not installed" in next(x for x in out.splitlines() if "Codex" in x)
    assert "not found" in next(x for x in out.splitlines() if "Cursor" in x)
    assert "not found" in next(x for x in out.splitlines() if "OpenCode" in x)
    assert "not found" in next(x for x in out.splitlines() if x.strip().startswith("Pi:"))
    assert "not found" in next(x for x in out.splitlines() if "Grok Build" in x)


def test_status_reads_the_marker_of_a_copied_install(world, capsys):
    world.mark("codex", "0.15.32")
    _, out = run(capsys, "skills", "status")
    assert "0.15.32" in next(x for x in out.splitlines() if "Codex" in x)


# --- the latest version -------------------------------------------------------------


def test_the_latest_version_is_cached_for_one_day(world, monkeypatch):
    monkeypatch.setenv("MEMORY_NOW", "2026-10-24T08:00:00+00:00")
    assert skills.latest_version() == "0.15.32"
    assert skills.latest_version() == "0.15.32"
    assert world.fetches == 1
    monkeypatch.setenv("MEMORY_NOW", "2026-10-24T20:00:00+00:00")
    assert skills.latest_version() == "0.15.32" and world.fetches == 1
    monkeypatch.setenv("MEMORY_NOW", "2026-10-25T09:00:00+00:00")
    world.latest = "0.16.0"
    assert skills.latest_version() == "0.16.0" and world.fetches == 2


def test_offline_the_latest_is_unknown_and_nothing_fails(world, capsys):
    world.claude("0.15.30")
    world.latest = None
    code, out = run(capsys, "skills", "status")
    assert code == 0 and "latest: unknown" in out
    assert skills.advisory() is None  # installed, and no way to say it is behind


def test_offline_keeps_the_last_known_version(world, monkeypatch):
    monkeypatch.setenv("MEMORY_NOW", "2026-10-24T08:00:00+00:00")
    assert skills.latest_version() == "0.15.32"
    world.latest = None
    monkeypatch.setenv("MEMORY_NOW", "2026-10-26T08:00:00+00:00")
    assert skills.latest_version() == "0.15.32"


def test_a_bad_answer_never_raises(world, monkeypatch):
    monkeypatch.setattr(skills, "fetch_text", lambda url: "<html>not json</html>")
    assert skills.latest_version() is None
    monkeypatch.setattr(skills, "fetch_text", lambda url: json.dumps({"version": 5}))
    assert skills.latest_version() is None


# --- the advisory line --------------------------------------------------------------


def test_the_advisory_is_silent_when_every_tool_is_current(world):
    world.claude("0.15.32")
    world.mark("codex")
    assert skills.advisory() is None


def test_the_advisory_is_silent_when_no_tool_is_found(world):
    assert skills.advisory() is None


def test_no_network_when_no_tool_applies(world, mem, capsys):
    assert skills.advisory() is None  # no tool found
    assert skills.behind_line() is None
    world.dirs(".codex")
    assert skills.behind_line() is None  # a tool is found, but it has no pstack to update
    for command in ("check", "load", "status"):
        run(capsys, command)
    assert world.fetches == 0


def test_the_advisory_makes_adding_a_tool_its_own_act(world):
    world.claude("0.15.32")
    world.dirs(".codex")
    line = skills.advisory()
    assert line and "\n" not in line
    assert "Codex" in line and "Claude Code" not in line
    assert ADD in line and CMD not in line


def test_the_advisory_names_a_tool_that_is_behind(world):
    world.claude("0.15.30")
    line = skills.advisory()
    assert "Claude Code" in line and "0.15.30" in line and "0.15.32" in line and CMD in line


def test_the_behind_line_leaves_out_a_tool_with_no_pstack(world):
    world.claude("0.15.30")
    world.dirs(".codex", ".cursor")
    line = skills.behind_line()
    assert "Claude Code" in line and CMD in line
    assert "Codex" not in line and "Cursor" not in line


def test_the_command_in_the_behind_line_updates_only_what_is_installed(world, capsys):
    world.claude("0.15.30")
    world.mark("codex", "0.15.30")
    world.dirs(".cursor")
    world.find("opencode", "pi", "grok")
    line = skills.behind_line()
    command = line[line.index("memory skills") :].split()
    assert run(capsys, *command[1:])[0] == 0
    assert any(c[:3] == ["claude", "plugin", "update"] for c in world.commands)
    assert (
        json.loads((skills.skills_dir("codex") / ".pstack/install.json").read_text())["version"]
        == "0.15.32"
    )
    for tool in ("cursor", "opencode", "pi", "grok"):
        assert not skills.skills_dir(tool).exists()


def test_the_behind_line_names_a_partial_install(world, capsys):
    world.claude("0.15.32")
    world.mark("codex", names=("tdd",))
    skills.record_catalog(3, list(SKILLS))
    line = skills.behind_line()
    assert "Codex" in line and "partial" in line and CMD in line
    assert "Claude Code" not in line


def test_the_skills_line_is_not_in_the_load_or_the_check(world, mem, capsys, monkeypatch):
    world.claude("0.15.30")
    world.dirs(".codex")
    monkeypatch.setenv("CLAUDECODE", "1")
    for command in ("check", "load"):
        assert "pstack" not in run(capsys, command)[1]


def test_status_names_the_exact_update_command(world, mem, capsys):
    world.claude("0.15.30")
    world.dirs(".codex")
    _, out = run(capsys, "status")
    line = next(x for x in out.splitlines() if "pstack" in x)
    assert line.endswith(CMD) and "Claude Code" in line and "Codex" not in line
    assert world.commands == []


def test_status_is_silent_about_pstack_when_only_missing(world, mem, capsys):
    world.dirs(".codex", ".cursor")
    assert "pstack" not in run(capsys, "status")[1]


def test_check_load_and_status_are_silent_when_current(world, mem, capsys):
    world.claude("0.15.32")
    for command in ("check", "load", "status"):
        _, out = run(capsys, command)
        assert "pstack" not in out


def test_skills_check_false_silences_the_advisory(world, mem, capsys):
    world.claude("0.15.30")
    (mem / "config.toml").write_text("skills_check = false\n")
    assert "pstack" not in run(capsys, "status")[1]


def test_the_advisory_never_blocks_when_the_check_breaks(world, mem, capsys, monkeypatch):
    def boom():
        raise RuntimeError("broken")

    monkeypatch.setattr(skills, "installed_version", lambda tool: boom())
    world.dirs(".codex")
    for command in ("check", "load", "status"):
        assert run(capsys, command)[0] == 0


# --- install: the plan --------------------------------------------------------------


def test_install_shows_a_plan_and_changes_nothing_without_yes(world, capsys):
    world.dirs(".claude", ".codex")
    code, out = run(capsys, "skills", "install", "pstack", "--tool", "all")
    assert code == 0
    assert "claude plugin marketplace add cursor/plugins" in out
    assert "claude plugin install pstack@cursor-plugins --scope user" in out
    assert "Codex" in out and "--yes" in out
    assert world.commands == [] and world.clones == 0
    assert not (world.home / ".codex" / "skills").exists()


def test_the_default_plan_updates_only_what_is_installed(world, capsys):
    world.claude("0.15.30")
    world.dirs(".codex")
    code, out = run(capsys, "skills", "install", "pstack")
    assert code == 0 and "update" in out and "Claude Code" in out
    assert "Codex" not in out and CMD in out
    assert world.commands == [] and world.clones == 0


def test_the_default_installs_nothing_when_no_tool_has_pstack(world, capsys):
    world.dirs(".claude", ".codex")
    code, out = run(capsys, "skills", "install", "pstack", "--yes")
    assert code == 0 and ADD in out and "Claude Code" in out and "Codex" in out
    assert world.commands == [] and world.clones == 0
    assert not (world.home / ".codex" / "skills").exists()


def test_a_new_tool_takes_its_own_command(world, capsys):
    world.claude("0.15.32")
    world.dirs(".codex", ".cursor")
    assert run(capsys, "skills", "install", "pstack", "--tool", "codex", "--yes")[0] == 0
    assert (world.home / ".codex" / "skills" / "tdd" / "SKILL.md").is_file()
    assert not (world.home / ".cursor" / "skills").exists()


def test_install_with_no_tool_found_says_so(world, capsys):
    code, out = run(capsys, "skills", "install", "pstack", "--yes")
    assert code == 0 and "No agent tool found" in out
    assert world.commands == []


# --- install: Claude Code -----------------------------------------------------------


def test_install_claude_adds_the_marketplace_then_the_plugin(world, capsys):
    world.dirs(".claude")
    code, out = run(capsys, "skills", "install", "pstack", "--tool", "claude", "--yes")
    assert code == 0 and "pstack installed. Restart" in out
    assert world.commands == [
        ["claude", "plugin", "marketplace", "add", "cursor/plugins"],
        ["claude", "plugin", "install", "pstack@cursor-plugins", "--scope", "user"],
    ]


def test_install_claude_skips_a_marketplace_that_is_known(world, capsys):
    world.dirs(".claude")
    world.marketplace()
    run(capsys, "skills", "install", "pstack", "--tool", "claude", "--yes")
    assert world.commands == [
        ["claude", "plugin", "install", "pstack@cursor-plugins", "--scope", "user"]
    ]


def test_install_updates_claude_that_is_behind(world, capsys):
    world.claude("0.15.30")
    code, _ = run(capsys, "skills", "install", "pstack", "--yes")
    assert code == 0
    assert world.commands == [
        ["claude", "plugin", "marketplace", "update", "cursor-plugins"],
        ["claude", "plugin", "update", "pstack@cursor-plugins", "--scope", "user"],
    ]


def test_a_rerun_with_nothing_to_do_says_so(world, capsys):
    world.claude("0.15.32")
    world.mark("codex")
    code, out = run(capsys, "skills", "install", "pstack", "--yes")
    assert code == 0 and "Nothing to do" in out
    assert world.commands == [] and world.clones == 0


def test_install_without_the_claude_command_fails_and_says_why(world, capsys):
    world.dirs(".claude")
    world.claude_ok = False
    code, out = run(capsys, "skills", "install", "pstack", "--tool", "claude", "--yes")
    assert code == 1 and "claude" in out and "not on PATH" in out


def test_a_failed_claude_command_fails_the_install(world, capsys, monkeypatch):
    world.dirs(".claude")
    monkeypatch.setattr(skills, "_run", lambda argv, timeout=120: (1, "boom"))
    code, out = run(capsys, "skills", "install", "pstack", "--tool", "claude", "--yes")
    assert code == 1 and "boom" in out


# --- install: copy for Codex and Cursor ---------------------------------------------


def test_install_codex_copies_the_skills_the_license_and_a_marker(world, capsys):
    world.dirs(".codex")
    code, _ = run(capsys, "skills", "install", "pstack", "--tool", "codex", "--yes")
    assert code == 0
    base = world.home / ".codex" / "skills"
    for name in SKILLS:
        assert (base / name / "SKILL.md").read_text().startswith("---")
    assert (base / ".pstack" / "LICENSE").read_text() == "MIT License\n"
    marker = json.loads((base / ".pstack" / "install.json").read_text())
    assert marker["version"] == "0.15.32" and marker["commit"] == world.commit
    assert sorted(marker["skills"]) == sorted(SKILLS)
    assert world.commands == []


def test_install_cursor_uses_its_user_skills_folder(world, capsys):
    world.dirs(".cursor")
    run(capsys, "skills", "install", "pstack", "--tool", "cursor", "--yes")
    assert (world.home / ".cursor" / "skills" / "unslop" / "SKILL.md").is_file()


def test_opencode_detection_uses_xdg_config_home(world, monkeypatch):
    other = world.home / "xdg-config"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(other))
    assert not skills.detected("opencode")
    (other / "opencode").mkdir(parents=True)
    assert skills.detected("opencode")
    assert skills.skills_dir("opencode") == other / "opencode" / "skills"


def test_opencode_default_path_when_xdg_config_home_is_unset(world, monkeypatch):
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    assert skills.tool_home("opencode") == Path.home() / ".config" / "opencode"
    assert skills.skills_dir("opencode") == Path.home() / ".config" / "opencode" / "skills"


def test_xdg_config_home_outside_fake_home_is_honoured_and_isolated(
    world, tmp_path_factory, monkeypatch
):
    """An explicit XDG_CONFIG_HOME wins even when it is not under HOME.

    The shared fixture pins XDG under the fake machine; this test then points
    it somewhere else entirely and checks HOME/.config/opencode is never used.
    """
    outside = tmp_path_factory.mktemp("xdg-outside-home")
    assert not outside.resolve().is_relative_to(Path.home().resolve())
    home_config = Path.home() / ".config" / "opencode"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(outside))
    assert skills.tool_home("opencode") == outside / "opencode"
    assert skills.skills_dir("opencode") == outside / "opencode" / "skills"
    assert not skills.detected("opencode")
    (outside / "opencode").mkdir(parents=True)
    assert skills.detected("opencode")
    world.mark("opencode", "0.15.32")
    assert (outside / "opencode" / "skills" / ".pstack" / "install.json").is_file()
    assert not home_config.exists()


def test_fixture_pins_xdg_config_home_under_the_fake_machine(world):
    """Default test env must not inherit a runner XDG_CONFIG_HOME."""
    xdg = Path(os.environ["XDG_CONFIG_HOME"])
    assert xdg.is_absolute()
    assert not xdg.resolve().is_relative_to(Path.home().resolve())
    assert skills.tool_home("opencode") == xdg / "opencode"


def test_pi_detection_uses_dot_pi_and_skills_under_agent(world):
    assert not skills.detected("pi")
    world.find("pi")
    assert skills.detected("pi")
    assert skills.skills_dir("pi") == world.home / ".pi" / "agent" / "skills"


def test_pi_honours_pi_coding_agent_dir(world, tmp_path_factory, monkeypatch):
    agent = tmp_path_factory.mktemp("pi-agent-parent") / "agent"
    monkeypatch.setenv("PI_CODING_AGENT_DIR", str(agent))
    assert not skills.detected("pi")
    assert skills.tool_home("pi") == agent
    assert skills.skills_dir("pi") == agent / "skills"
    agent.mkdir(parents=True)
    assert skills.detected("pi")
    world.mark("pi", "0.15.32")
    assert (agent / "skills" / ".pstack" / "install.json").is_file()
    assert not (world.home / ".pi" / "agent" / "skills" / ".pstack").exists()


def test_opencode_honours_opencode_config_dir(world, tmp_path_factory, monkeypatch, capsys):
    other = tmp_path_factory.mktemp("opencode-config-parent") / "opencode"
    monkeypatch.setenv("OPENCODE_CONFIG_DIR", str(other))
    xdg_default = Path(os.environ["XDG_CONFIG_HOME"]) / "opencode"
    assert skills.tool_home("opencode") == other
    assert skills.skills_dir("opencode") == other / "skills"
    assert not skills.detected("opencode")
    other.mkdir(parents=True)
    assert skills.detected("opencode")
    code, _ = run(capsys, "skills", "install", "pstack", "--tool", "opencode", "--yes")
    assert code == 0
    assert (other / "skills" / "tdd" / "SKILL.md").is_file()
    assert (other / "skills" / ".pstack" / "install.json").is_file()
    assert not (xdg_default / "skills" / ".pstack").exists()


def test_grok_detection_uses_dot_grok_and_skills(world):
    assert not skills.detected("grok")
    world.find("grok")
    assert skills.detected("grok")
    assert skills.skills_dir("grok") == world.home / ".grok" / "skills"


def test_grok_honours_grok_home(world, tmp_path_factory, monkeypatch, capsys):
    other = tmp_path_factory.mktemp("grok-home-parent") / "home"
    monkeypatch.setenv("GROK_HOME", str(other))
    assert skills.tool_home("grok") == other
    assert skills.skills_dir("grok") == other / "skills"
    assert not skills.detected("grok")
    other.mkdir(parents=True)
    assert skills.detected("grok")
    code, _ = run(capsys, "skills", "install", "pstack", "--tool", "grok", "--yes")
    assert code == 0
    assert (other / "skills" / "unslop" / "SKILL.md").is_file()
    assert (other / "skills" / ".pstack" / "install.json").is_file()
    assert not (world.home / ".grok" / "skills" / ".pstack").exists()


def test_install_grok_copies_into_native_skills(world, capsys):
    world.find("grok")
    code, _ = run(capsys, "skills", "install", "pstack", "--tool", "grok", "--yes")
    assert code == 0
    base = world.home / ".grok" / "skills"
    for name in SKILLS:
        assert (base / name / "SKILL.md").is_file()
    marker = json.loads((base / ".pstack" / "install.json").read_text())
    assert marker["version"] == "0.15.32" and sorted(marker["skills"]) == sorted(SKILLS)


def test_tool_all_installs_every_tool_that_it_finds(world, capsys):
    world.dirs(".claude", ".codex")
    run(capsys, "skills", "install", "pstack", "--tool", "all", "--yes")
    assert (world.home / ".codex" / "skills" / "tdd" / "SKILL.md").is_file()
    assert not (world.home / ".cursor" / "skills").exists()
    assert any(c[:3] == ["claude", "plugin", "install"] for c in world.commands)


def test_a_copy_install_rerun_changes_nothing(world, capsys):
    world.dirs(".codex")
    run(capsys, "skills", "install", "pstack", "--tool", "codex", "--yes")
    world.clones = 0
    code, out = run(capsys, "skills", "install", "pstack", "--tool", "codex", "--yes")
    assert code == 0 and "Nothing to do" in out and world.clones == 0


def test_an_update_replaces_owned_skills_and_drops_the_ones_that_left(world, capsys):
    world.dirs(".codex")
    run(capsys, "skills", "install", "pstack", "--tool", "codex", "--yes")
    world.latest = "0.16.0"
    world.make_source(names=("unslop", "tdd", "newone"), version="0.16.0")
    (world.home / ".codex" / "skills" / "tdd" / "SKILL.md").write_text("old local edit")
    code, _ = run(capsys, "skills", "install", "pstack", "--tool", "codex", "--yes")
    base = world.home / ".codex" / "skills"
    assert code == 0
    assert (base / "newone" / "SKILL.md").is_file()
    assert not (base / "poteto-mode").exists()
    assert "Body of tdd" in (base / "tdd" / "SKILL.md").read_text()
    assert json.loads((base / ".pstack" / "install.json").read_text())["version"] == "0.16.0"


def test_a_skill_of_the_user_with_the_same_name_is_kept(world, capsys):
    world.dirs(".codex")
    mine = world.home / ".codex" / "skills" / "tdd"
    mine.mkdir(parents=True)
    (mine / "SKILL.md").write_text("mine")
    code, out = run(capsys, "skills", "install", "pstack", "--tool", "codex", "--yes")
    assert code == 0 and (mine / "SKILL.md").read_text() == "mine"
    assert "tdd" in out and "kept" in out
    assert (world.home / ".codex" / "skills" / "unslop" / "SKILL.md").is_file()


def test_clean_install_copies_every_skill_and_reports_counts(world, capsys):
    world.dirs(".codex")
    code, out = run(capsys, "skills", "install", "pstack", "--tool", "codex", "--yes")
    assert code == 0
    base = world.home / ".codex" / "skills"
    for name in SKILLS:
        assert (base / name / "SKILL.md").is_file()
    assert "3 skill(s) installed" in out or "installed 3" in out
    assert "0 skipped" in out
    marker = json.loads((base / ".pstack" / "install.json").read_text())
    assert sorted(marker["skills"]) == sorted(SKILLS)


def test_preexisting_same_named_are_kept_without_adopt_and_counts_say_why(world, capsys):
    world.dirs(".codex")
    base = world.home / ".codex" / "skills"
    for name in SKILLS:
        (base / name).mkdir(parents=True)
        (base / name / "SKILL.md").write_text(f"mine {name}")
    code, out = run(capsys, "skills", "install", "pstack", "--tool", "codex", "--yes")
    assert code == 0
    for name in SKILLS:
        assert (base / name / "SKILL.md").read_text() == f"mine {name}"
    assert "0 skill(s) installed" in out or "installed 0" in out
    assert "3 skipped" in out
    assert "kept your own" in out
    marker = json.loads((base / ".pstack" / "install.json").read_text())
    assert marker["skills"] == []


def test_adopt_replaces_same_named_folders_and_installs_every_skill(world, capsys):
    world.dirs(".codex")
    base = world.home / ".codex" / "skills"
    for name in SKILLS:
        (base / name).mkdir(parents=True)
        (base / name / "SKILL.md").write_text(f"mine {name}")
    code, out = run(capsys, "skills", "install", "pstack", "--tool", "codex", "--adopt", "--yes")
    assert code == 0
    for name in SKILLS:
        assert "Body of" in (base / name / "SKILL.md").read_text()
    assert "3 skill(s) installed" in out or "installed 3" in out
    assert "0 skipped" in out
    assert "adopt" in out.lower() or "replaced" in out.lower()
    marker = json.loads((base / ".pstack" / "install.json").read_text())
    assert sorted(marker["skills"]) == sorted(SKILLS)


def test_all_flag_is_the_same_as_adopt(world, capsys):
    world.dirs(".cursor")
    base = world.home / ".cursor" / "skills"
    (base / "tdd").mkdir(parents=True)
    (base / "tdd" / "SKILL.md").write_text("mine")
    code, _out = run(capsys, "skills", "install", "pstack", "--tool", "cursor", "--all", "--yes")
    assert code == 0
    assert "Body of tdd" in (base / "tdd" / "SKILL.md").read_text()
    assert sorted(json.loads((base / ".pstack" / "install.json").read_text())["skills"]) == sorted(
        SKILLS
    )


def test_stale_marker_partial_install_is_filled_on_rerun(world, capsys):
    """A marker that lists only some skills must not block installing the rest."""
    world.dirs(".codex")
    base = world.mark("codex", names=("tdd",))  # version matches latest; only one owned
    skills.record_catalog(len(SKILLS))
    # Pretend an earlier plugin left the other names (unowned): they were "kept".
    for name in ("poteto-mode", "unslop"):
        (base / name).mkdir()
        (base / name / "SKILL.md").write_text(f"old plugin {name}")
    # Without --adopt: missing owned gaps are none; unowned stay. Status must show partial.
    _, status = run(capsys, "skills", "status")
    line = next(x for x in status.splitlines() if "Codex" in x)
    assert "1/3" in line or "1 of 3" in line
    # --adopt claims the leftover same-named folders so every skill is owned and current.
    code, out = run(capsys, "skills", "install", "pstack", "--tool", "codex", "--adopt", "--yes")
    assert code == 0
    assert "Nothing to do" not in out
    for name in SKILLS:
        assert "Body of" in (base / name / "SKILL.md").read_text()
    marker = json.loads((base / ".pstack" / "install.json").read_text())
    assert sorted(marker["skills"]) == sorted(SKILLS)
    assert "3 skill(s) installed" in out or "installed 3" in out


def test_status_shows_installed_vs_available_skill_counts(world, capsys):
    world.dirs(".codex")
    world.mark("codex", names=("tdd", "unslop"))  # 2 of 3 from the fake source catalog
    # Seed the catalog count the status line reads (same place install writes).
    skills.record_catalog(len(SKILLS))
    _, out = run(capsys, "skills", "status")
    line = next(x for x in out.splitlines() if "Codex" in x)
    assert "2/3" in line or "2 of 3" in line


def test_install_touches_no_tracked_file_in_a_repo(world, repo, capsys):
    world.dirs(".codex", ".claude")
    run(capsys, "skills", "install", "pstack", "--tool", "all", "--yes")
    assert git(repo, "status", "--porcelain") == ""


def test_a_failed_checkout_fails_the_install_and_copies_nothing(world, capsys, monkeypatch):
    world.dirs(".codex")

    def fail():
        raise OSError("no network")

    monkeypatch.setattr(skills, "checkout", fail)
    code, out = run(capsys, "skills", "install", "pstack", "--tool", "codex", "--yes")
    assert code == 1 and "no network" in out
    assert not (world.home / ".codex" / "skills").exists()


# --- the session-start hook and auto update -----------------------------------------


def start(capsys, monkeypatch, agent="claude"):
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"session_id": "s"})))
    capsys.readouterr()
    assert main(["hook", "session-start", "--agent", agent]) == 0
    return capsys.readouterr().out


def test_session_start_is_silent_about_pstack_and_installs_nothing_by_default(
    world, mem, capsys, monkeypatch
):
    world.dirs(".codex")
    world.claude("0.15.30")
    out = start(capsys, monkeypatch, "claude")
    assert "pstack" not in out
    assert world.clones == 0 and not (world.home / ".codex" / "skills").exists()
    assert world.commands == []


def test_auto_update_updates_only_what_is_installed(world, mem, capsys, monkeypatch):
    world.mark("codex", "0.15.30")
    world.dirs(".cursor")
    (mem / "config.toml").write_text("skills_auto_update = true\n")
    out = start(capsys, monkeypatch)
    assert "pstack updated" in out and "Codex" in out and "Cursor" not in out
    assert not (world.home / ".cursor" / "skills").exists()
    assert sum("pstack" in line for line in out.splitlines()) == 1


def test_auto_update_installs_nothing_new(world, mem, capsys, monkeypatch):
    world.dirs(".codex")
    (mem / "config.toml").write_text("skills_auto_update = true\n")
    out = start(capsys, monkeypatch)
    assert "pstack" not in out and world.clones == 0


def test_auto_update_is_silent_when_current(world, mem, capsys, monkeypatch):
    world.claude("0.15.32")
    (mem / "config.toml").write_text("skills_auto_update = true\n")
    out = start(capsys, monkeypatch)
    assert "pstack" not in out and world.commands == []


def test_auto_update_that_fails_still_starts_the_session(world, mem, capsys, monkeypatch):
    world.mark("codex", "0.15.30")
    (mem / "config.toml").write_text("skills_auto_update = true\n")

    def fail():
        raise OSError("no network")

    monkeypatch.setattr(skills, "checkout", fail)
    out = start(capsys, monkeypatch, "codex")
    assert "auto-update failed" in out and "# Project memory" in out


# --- init and migrate ---------------------------------------------------------------


def test_init_sets_up_all_found_tools_once(world, repo, capsys):
    world.find(*skills.TOOLS)
    code, _ = run(capsys, "init")
    assert code == 0
    assert world.clones == 1
    assert ["claude", "plugin", "install", skills.PLUGIN, "--scope", "user"] in world.commands
    for tool in skills.TOOLS:
        base = skills.skills_dir(tool)
        assert (base / "scrum/SKILL.md").is_file()
        if tool != "claude":
            assert (base / "poteto-mode/SKILL.md").is_file()
    assert (world.home / ".codex/agents/poteto-agent.toml").is_file()
    assert (skills.tool_home("opencode") / "agents/poteto-agent.md").is_file()
    world.claude()
    code, out = run(capsys, "init")
    assert code == 0 and "--no-skills" not in out
    assert world.clones == 1


def test_init_announces_only_missing_skills_and_keeps_personal_ones(world, repo, capsys):
    world.dirs(".codex/skills/scrum", ".codex/skills/tdd")
    base = skills.skills_dir("codex")
    for name in ("scrum", "tdd"):
        (base / name / "SKILL.md").write_text("mine")
    code, out = run(capsys, "init")
    assert code == 0 and "kept custom skill" in out
    [notice] = [line for line in out.splitlines() if "--no-skills" in line]
    assert "pstack" in notice and "Scrum" not in notice
    for args in (["--dry-run"], []):
        code, out = run(capsys, "init", *args)
        assert code == 0 and "--no-skills" not in out and "pstack" not in out
    assert world.clones == 1
    for name in ("scrum", "tdd"):
        assert (base / name / "SKILL.md").read_text() == "mine"


def test_init_retries_after_offline_without_losing_scrum(world, repo, capsys, monkeypatch):
    world.find("codex")
    with monkeypatch.context() as patch:

        def offline():
            raise OSError("offline")

        patch.setattr(skills, "checkout", offline)
        code, out = run(capsys, "init")
        assert code == 0 and "offline" in out and "memory init" in out
        assert (world.home / ".codex/skills/scrum/SKILL.md").exists()
    assert run(capsys, "init")[0] == 0
    assert (world.home / ".codex/agents/poteto-agent.toml").exists()


def test_init_is_silent_when_skills_are_current(world, repo, capsys):
    world.claude("0.15.32")
    _, out = run(capsys, "init", "--no-default-rules")
    assert "pstack" not in out


def test_migrate_says_the_update_but_the_task_does_not_demand_it(world, repo, capsys):
    world.claude("0.15.30")
    world.dirs(".codex")
    old_repo(repo)
    code, out = run(capsys, "migrate", "--yes", "--no-default-rules")
    assert code == 0 and CMD in out
    assert not (sibling(repo, ".memory") / "proposals" / "migrate-followups.md").exists()


def test_a_tool_with_no_pstack_cannot_hold_a_migration_open(world, repo, capsys):
    world.dirs(".codex")
    old_repo(repo)
    code, out = run(capsys, "migrate", "--yes", "--no-default-rules")
    assert code == 0 and ADD in out
    path = sibling(repo, ".memory") / "proposals" / "migrate-followups.md"
    assert not path.exists() or "pstack" not in path.read_text()


def test_skills_check_false_keeps_migrate_off_the_network(world, repo, capsys, monkeypatch):
    # migrate makes config.toml itself, so set the value through the defaults.
    monkeypatch.setitem(config.DEFAULTS, "skills_check", False)
    world.dirs(".codex")
    old_repo(repo)
    _, out = run(capsys, "migrate", "--yes", "--no-default-rules")
    assert "pstack" not in out
    assert world.fetches == 0
    task = sibling(repo, ".memory") / "proposals" / "migrate-followups.md"
    assert not task.exists() or CMD not in task.read_text()


def test_migrate_task_has_no_install_line_when_current(world, repo, capsys):
    world.claude("0.15.32")
    old_repo(repo)
    _, out = run(capsys, "migrate", "--yes", "--no-default-rules")
    assert "pstack" not in out
    path = sibling(repo, ".memory") / "proposals" / "migrate-followups.md"
    assert not path.exists() or CMD not in path.read_text()


@pytest.mark.parametrize(
    "marker,tool,value",
    [
        ("CLAUDECODE", "claude", "1"),
        ("CODEX_THREAD_ID", "codex", "1"),
        ("CODEX_SANDBOX", "codex", "1"),
        ("CODEX_CI", "codex", "1"),
        ("CURSOR_AGENT", "cursor", "1"),
        ("CURSOR_TRACE_ID", "cursor", "1"),
        ("OPENCODE", "opencode", "1"),
        ("OPENCODE_SESSION_ID", "opencode", "s1"),
        ("PI_CODING_AGENT", "pi", "true"),
        ("GROK_SESSION_ID", "grok", "s1"),
        ("GROK_HOOK_EVENT", "grok", "SessionStart"),
        ("GROK_WORKSPACE_ROOT", "grok", "/tmp/ws"),
    ],
)
def test_the_running_tool_comes_from_the_environment(monkeypatch, marker, tool, value):
    monkeypatch.setenv(marker, value)
    assert skills.running_tool() == tool


def test_the_running_tool_is_unknown_with_no_marker_and_names_both_of_two(monkeypatch):
    assert skills.running_tool() is None
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("CURSOR_AGENT", "1")
    assert skills.running_tool() == "claude+cursor"


def test_status_by_hand_still_lists_every_tool(world, capsys):
    world.dirs(".codex", ".cursor")
    _, out = run(capsys, "skills", "status")
    assert "Codex" in out and "Cursor" in out and "Claude Code" in out
    assert "OpenCode" in out and "Pi:" in out and "Grok Build" in out


def test_init_dry_run_and_opt_out_do_not_install_skills(world, repo, capsys):
    world.find("codex")
    code, out = run(capsys, "init", "--dry-run")
    assert code == 0 and "pstack" in out and "scrum" in out
    assert run(capsys, "init", "--no-skills")[0] == 0
    assert world.clones == world.fetches == 0
    assert not (world.home / ".codex/skills").exists()


def test_init_says_nothing_for_a_tool_that_is_not_found(world, repo, capsys):
    assert "pstack" not in run(capsys, "init", "--no-default-rules")[1]


def test_migrate_mentions_the_update_once(world, repo, capsys):
    world.claude("0.15.30")
    old_repo(repo)
    _, out = run(capsys, "migrate", "--yes", "--no-default-rules")
    assert sum(CMD in line for line in out.splitlines()) == 1
    _, again = run(capsys, "migrate", "--yes", "--no-default-rules")
    assert "pstack" not in again


# --- Codex and OpenCode get the full pstack bundle ------------------------------------


def test_codex_install_writes_native_agents_and_a_translation_doc(world, capsys):
    world.dirs(".codex")
    code, out = run(capsys, "skills", "install", "pstack", "--tool", "codex", "--yes")
    assert code == 0
    skills_home = world.home / ".codex" / "skills"
    agents = world.home / ".codex" / "agents"
    poteto = (agents / "poteto-agent.toml").read_text()
    sicko = (agents / "comment-sicko.toml").read_text()
    parsed = tomllib.loads(poteto)
    assert parsed["name"] == "poteto-agent"
    assert "Read the poteto-mode skill" in parsed["developer_instructions"]
    assert "claude-opus-5-5" not in poteto
    assert tomllib.loads(sicko)["name"] == "comment-sicko"
    doc = (skills_home / ".pstack" / "codex.md").read_text()
    assert "AskQuestion" in doc and "AGENTS.md" in doc
    assert "session model" in doc
    marker = json.loads((skills_home / ".pstack" / "install.json").read_text())
    assert marker["commit"] == world.commit
    assert sorted(marker["agents"]) == ["comment-sicko", "poteto-agent"]
    assert marker["harness"] == "codex.md"
    skill = (skills_home / "tdd" / "SKILL.md").read_text()
    assert ".pstack/codex.md" in skill
    assert "agents" in out.lower() or "codex.md" in out


def test_opencode_install_writes_native_agents_and_a_translation_doc(world, capsys):
    world.find("opencode")
    code, _ = run(capsys, "skills", "install", "pstack", "--tool", "opencode", "--yes")
    assert code == 0
    home = skills.tool_home("opencode")
    agent = (home / "agents" / "poteto-agent.md").read_text()
    assert "mode: subagent" in agent
    assert "Read the poteto-mode skill" in agent
    assert "claude-opus-5-5" not in agent
    doc = (home / "skills" / ".pstack" / "opencode.md").read_text()
    assert "subagent" in doc and "AGENTS.md" in doc
    assert "todowrite" in doc
    marker = json.loads((home / "skills" / ".pstack" / "install.json").read_text())
    assert marker["commit"] == world.commit
    assert sorted(marker["agents"]) == ["comment-sicko", "poteto-agent"]
    assert marker["harness"] == "opencode.md"
    assert ".pstack/opencode.md" in (home / "skills" / "unslop" / "SKILL.md").read_text()


def test_status_reports_opencode_and_a_skills_only_codex_install_as_partial(world, capsys):
    world.find("opencode")
    world.mark("opencode", "0.15.32", bundle=False)
    world.mark("codex", "0.15.32", bundle=False)
    skills.record_catalog(len(SKILLS), list(SKILLS))
    _, out = run(capsys, "skills", "status")
    opencode = next(x for x in out.splitlines() if "OpenCode" in x)
    codex = next(x for x in out.splitlines() if "Codex" in x)
    assert "0.15.32" in opencode
    assert "partial" in opencode
    assert "partial" in codex


def test_the_plan_writes_no_codex_agents_or_translation_doc(world, capsys):
    world.dirs(".codex")
    code, out = run(capsys, "skills", "install", "pstack", "--tool", "codex")
    assert code == 0 and "plan" in out.lower()
    assert not (world.home / ".codex" / "agents").exists()
    assert not (world.home / ".codex" / "skills" / ".pstack" / "codex.md").exists()


@pytest.mark.parametrize("flag", ["--adopt", "--all"])
@pytest.mark.parametrize(
    "tool,variable,ext",
    [
        ("codex", "CODEX_HOME", "toml"),
        ("opencode", "OPENCODE_CONFIG_DIR", "md"),
    ],
)
def test_adopting_skills_preserves_custom_agents(
    world, capsys, monkeypatch, tool, variable, ext, flag
):
    home = world.home / tool
    monkeypatch.setenv(variable, str(home))
    agents = home / "agents"
    agents.mkdir(parents=True)
    custom = agents / f"poteto-agent.{ext}"
    custom.write_text("mine")
    args = ("skills", "install", "pstack", "--tool", tool, "--yes")
    for flags in [(), (flag,)]:
        code, out = run(capsys, *args, *flags)
        assert code == 0
        assert custom.read_text() == "mine"
        assert "poteto-agent" in out and "kept" in out
        assert (agents / f"comment-sicko.{ext}").is_file()
        assert (home / "skills" / "poteto-mode" / "SKILL.md").is_file()
        assert "partial" in run(capsys, "skills", "status")[1]
    custom.rename(home / "my-agent")
    assert run(capsys, *args)[0] == 0
    assert "poteto-agent" in custom.read_text()
    assert "partial" not in run(capsys, "skills", "status")[1]


def test_cursor_install_stays_skills_only(world, capsys):
    world.dirs(".cursor")
    run(capsys, "skills", "install", "pstack", "--tool", "cursor", "--yes")
    assert (world.home / ".cursor" / "skills" / "tdd" / "SKILL.md").is_file()
    assert not (world.home / ".cursor" / "agents").exists()
    marker_path = world.home / ".cursor" / "skills" / ".pstack" / "install.json"
    marker = json.loads(marker_path.read_text())
    assert "agents" not in marker
    assert ".pstack/" not in (world.home / ".cursor" / "skills" / "tdd" / "SKILL.md").read_text()


def test_a_missing_pstack_agent_writes_no_codex_skills(world, capsys):
    world.dirs(".codex")
    (world.source / "pstack" / "agents" / "poteto-agent.md").unlink()
    code, out = run(capsys, "skills", "install", "pstack", "--tool", "codex", "--yes")
    assert code == 1
    assert "poteto-agent" in out
    assert not (world.home / ".codex" / "skills" / "tdd").exists()
    assert not (world.home / ".codex" / "agents").exists()


def test_a_full_codex_bundle_rerun_changes_nothing(world, capsys):
    world.dirs(".codex")
    run(capsys, "skills", "install", "pstack", "--tool", "codex", "--yes")
    world.clones = 0
    code, out = run(capsys, "skills", "install", "pstack", "--tool", "codex", "--yes")
    assert code == 0 and "Nothing to do" in out and world.clones == 0
    _, status = run(capsys, "skills", "status")
    line = next(x for x in status.splitlines() if "Codex" in x)
    assert "up to date" in line and "partial" not in line


def test_init_repairs_only_missing_files(world, repo, capsys):
    world.find("codex")
    assert run(capsys, "init")[0] == 0
    base = world.home / ".codex"
    custom = [
        base / path
        for path in (
            "skills/poteto-mode/SKILL.md",
            "skills/.pstack/codex.md",
            "agents/poteto-agent.toml",
            "skills/tdd/extra.md",
        )
    ]
    for path in custom:
        path.write_text("my edits")
    for path in [base / "agents/comment-sicko.toml", base / "skills/tdd/SKILL.md"]:
        path.unlink()
        assert run(capsys, "init")[0] == 0
        assert path.is_file()
        assert all(p.read_text() == "my edits" for p in custom)
    assert world.clones == 3
    assert run(capsys, "init")[0] == 0
    assert world.clones == 3


def test_init_legacy_conversion_preserves_edits(world, repo, capsys):
    world.find("codex")
    world.mark("codex", "0.15.30", bundle=False)
    custom = world.home / ".codex/skills/poteto-mode/SKILL.md"
    custom.write_text("my edits")
    assert run(capsys, "init")[0] == 0
    assert custom.read_text() == "my edits"
    assert (world.home / ".codex/agents/poteto-agent.toml").is_file()
    assert skills.installed_version("codex") == "0.15.30"


def test_init_recovers_after_agent_directory_collision(world, repo, capsys):
    world.find("codex")
    path = world.home / ".codex/agents"
    path.write_text("mine")
    assert run(capsys, "init")[0] == 0
    assert path.read_text() == "mine"
    path.unlink()
    assert run(capsys, "init")[0] == 0
    assert skills.installed_skill_count("codex") == len(SKILLS)


@pytest.mark.parametrize("mode", ["relative", "absolute", "linked"])
def test_keep_skill_installs_out_of_projects(world, repo, capsys, monkeypatch, mode):
    home = repo / ".codex"
    doc = home / "skills/.pstack/codex.md"
    doc.parent.mkdir(parents=True)
    doc.write_text("mine")
    git(repo, "add", "-f", ".codex")
    alias = world.home / "alias"
    alias.symlink_to(home)
    monkeypatch.setenv(
        "CODEX_HOME", {"relative": ".codex", "absolute": str(home), "linked": str(alias)}[mode]
    )
    assert run(capsys, "init", "--no-hooks")[0] == 0
    for kind in ("scrum", "pstack"):
        run(capsys, "skills", "install", kind, "--tool", "codex", "--yes")
    assert doc.read_text() == "mine"
    assert not (home / "agents").exists()
    assert not (home / "skills/scrum").exists()


def test_antigravity_uses_native_skills_only(world, capsys, monkeypatch):
    (world.home / ".gemini").mkdir()
    assert not skills.detected("antigravity")
    monkeypatch.setattr(skills, "_which", lambda name: "/bin/agy" if name == "agy" else None)
    assert skills.detected("antigravity")
    base = world.home / ".gemini" / "config" / "skills"
    for bundle in ("pstack", "scrum"):
        code, _ = run(capsys, "skills", "install", bundle, "--tool", "antigravity", "--yes")
        assert code == 0
    for name in ("poteto-mode", "scrum"):
        assert (base / name / "SKILL.md").is_file()
    assert not (world.home / ".agents").exists()


def test_missing_version_cannot_confirm_an_update(world, capsys):
    world.mark("pi", "0.15.49")
    world.latest = None
    code, out = run(capsys, "skills", "install", "pstack", "--yes")
    assert code == 1
    assert "unknown" in out and "up to date" not in out


# --- the text of the person survives an update -------------------------------------------


def edited(world, tool="cursor"):
    """An install, then an edit, a new file and an own skill in place of ours."""
    (world.home / f".{tool}").mkdir(exist_ok=True)
    assert main(["skills", "install", "pstack", "--tool", tool, "--yes"]) == 0
    base = skills.skills_dir(tool)
    skill = base / "tdd" / "SKILL.md"
    skill.write_text(skill.read_text() + "MY EDIT\n")
    (base / "unslop" / "my-notes.md").write_text("MY NOTES\n")
    world.latest = "0.16.0"
    world.commit = "f" * 40
    return base


def newer(world, names=SKILLS):
    world.make_source(names)
    for name in names:
        path = world.source / "pstack" / "skills" / name / "SKILL.md"
        path.write_text(path.read_text() + "New line.\n")


def kept(base):
    folder = base.parent / "pstack-kept"
    return sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []


def kept_text(base):
    folder = base.parent / "pstack-kept"
    return "".join(p.read_text() for p in sorted(folder.rglob("*")) if p.is_file())


@pytest.mark.parametrize("tool", ["cursor", "codex"])
def test_an_update_keeps_what_the_person_changed(world, capsys, tool):
    base = edited(world, tool)
    newer(world, ("poteto-mode", "unslop"))  # tdd is gone from pstack
    capsys.readouterr()
    assert main(["skills", "install", "pstack", "--tool", tool, "--yes"]) == 0
    out = capsys.readouterr().out
    assert "MY EDIT" in kept_text(base) and "MY NOTES" in kept_text(base)
    assert len(kept(base)) == 2 and all(name in out for name in kept(base))
    assert not (base / "tdd").exists()
    assert "New line." in (base / "unslop" / "SKILL.md").read_text()
    assert not (base / "unslop" / "my-notes.md").exists()


def test_an_update_of_unchanged_skills_keeps_no_copy(world, capsys):
    (world.home / ".codex").mkdir()
    for version in ("0.15.32", "0.16.0", "0.17.0"):
        world.latest = version
        world.commit = version
        newer(world) if version != "0.15.32" else world.make_source()
        assert main(["skills", "install", "pstack", "--tool", "codex", "--yes"]) == 0
    base = skills.skills_dir("codex")
    assert kept(base) == [] and "New line." in (base / "tdd" / "SKILL.md").read_text()
    assert list((base / ".pstack").glob("new-*")) == []


def test_an_older_install_without_a_record_keeps_only_what_differs(world, capsys):
    base = edited(world)
    marker = base / ".pstack" / "install.json"
    data = json.loads(marker.read_text())
    data.pop("texts", None)
    marker.write_text(json.dumps(data))
    world.make_source()  # the same text as before, under a new version
    assert main(["skills", "install", "pstack", "--tool", "cursor", "--yes"]) == 0
    assert len(kept(base)) == 2 and "MY EDIT" in kept_text(base)


def test_adopt_and_a_link_keep_the_person_s_skill(world, capsys):
    base = world.home / ".cursor" / "skills"
    (base / "tdd").mkdir(parents=True)
    (base / "tdd" / "SKILL.md").write_text("OWN SKILL\n")
    own = world.home / "own"
    own.mkdir()
    (own / "SKILL.md").write_text("LINKED\n")
    (base / "unslop").symlink_to(own)
    args = ["skills", "install", "pstack", "--tool", "cursor", "--adopt", "--yes"]
    assert main(args) == 0
    assert "OWN SKILL" in kept_text(base) and len(kept(base)) == 2
    assert (own / "SKILL.md").read_text() == "LINKED\n"
    assert "Body of tdd" in (base / "tdd" / "SKILL.md").read_text()


def test_an_edited_agent_file_is_kept(world, capsys):
    base = edited(world, "codex")
    agent = world.home / ".codex" / "agents" / "poteto-agent.toml"
    agent.write_text(agent.read_text() + "# MY AGENT\n")
    newer(world)
    capsys.readouterr()
    assert main(["skills", "install", "pstack", "--tool", "codex", "--yes"]) == 0
    assert "MY AGENT" in kept_text(base) and "MY AGENT" not in agent.read_text()
    assert sum("agent" in name for name in kept(base)) == 1
    assert "poteto-agent.toml" in capsys.readouterr().out


def test_a_repair_never_takes_an_own_file_for_ours(world, capsys):
    base = edited(world)
    (base / "poteto-mode" / "SKILL.md").unlink()
    (base / "poteto-mode" / "mine.md").write_text("MINE\n")
    source, commit = world.source, world.commit
    skills.copy_skills("cursor", source, "0.16.0", commit, repair=True)
    newer(world)
    skills.copy_skills("cursor", source, "0.16.1", "e" * 40)
    assert "MINE" in kept_text(base) and "MY EDIT" in kept_text(base)


def test_the_update_at_session_start_names_the_copy(world, capsys):
    base = edited(world)
    newer(world)
    skills.latest_version(force=True)
    note = skills.update_note()
    assert "MY EDIT" in kept_text(base) and str(base.parent / "pstack-kept") in note


@pytest.mark.parametrize("own", ["skill", "agent", "both"])
def test_an_own_skill_or_agent_with_the_same_name_is_no_update(world, capsys, own):
    """It stays for good, so no session may hear of an update, or of a command that ends it."""
    world.find("codex")
    if own != "agent":
        folder = skills.skills_dir("codex") / "tdd"
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text("MINE")
    if own != "skill":
        agent = world.home / ".codex" / "agents" / "poteto-agent.toml"
        agent.parent.mkdir(parents=True)
        agent.write_text("MINE")
    assert run(capsys, "skills", "install", "pstack", "--tool", "codex", "--yes")[0] == 0
    clones = world.clones
    for _ in range(2):
        assert skills.update_note() == "" and skills.behind_line() is None
    assert world.clones == clones
    (skills.skills_dir("codex") / "unslop" / "SKILL.md").unlink()  # a real gap
    assert "partial" in skills.behind_line()
    assert "updated for Codex" in skills.update_note()
    assert skills.update_note() == ""


def test_an_update_that_changed_nothing_is_not_called_one(world, capsys):
    world.claude("0.15.30")  # `claude plugin update` ends well and brings no newer version
    skills.latest_version(force=True)
    assert skills.update_note() == ""
    assert any(c[:3] == ["claude", "plugin", "update"] for c in world.commands)


@pytest.mark.parametrize("yes", [["--yes"], []])
def test_an_install_for_a_tool_that_is_not_here_says_so(world, capsys, yes):
    world.find("cursor")
    code, out = run(capsys, "skills", "install", "pstack", "--tool", "codex", *yes)
    assert code == 1 and "up to date" not in out
    assert "Codex is not on this machine" in out and "nothing was installed" in out
    assert f"{CMD} --tool codex" in out
    assert not skills.tool_home("codex").exists()


def test_files_that_a_tool_makes_again_are_no_own_text(world, capsys):
    base = edited(world)
    scripts = base / "poteto-mode" / "scripts"
    for number in range(3):
        for made in ("node_modules/commander", "watch-pr/__pycache__", ".cache"):
            (scripts / made).mkdir(parents=True)
            (scripts / made / "made.js").write_text("MADE\n")
        if number == 2:
            (scripts / "mine.sh").write_text("MINE\n")
        world.latest, world.commit = f"0.17.{number}", str(number) * 40
        newer(world)
        assert main(["skills", "install", "pstack", "--tool", "cursor", "--yes"]) == 0
        assert sum("poteto-mode" in name for name in kept(base)) == (number == 2)
        assert not scripts.exists()
    assert "MINE" in kept_text(base) and "MADE" not in kept_text(base)


def test_a_skills_folder_on_another_disk(world, capsys, monkeypatch):
    disk = world.home / "disk"
    disk.mkdir()
    (world.home / ".cursor").mkdir()
    (world.home / ".cursor" / "skills").symlink_to(disk)
    real = os.rename

    def rename(old, new, **more):
        sides = {
            disk.resolve() in Path(p).parent.resolve().joinpath("x").parents for p in (old, new)
        }
        if len(sides) == 2:
            raise OSError(errno.EXDEV, "Cross-device link")
        return real(old, new, **more)

    monkeypatch.setattr(os, "rename", rename)
    base = edited(world)
    newer(world, ("poteto-mode", "unslop"))
    assert main(["skills", "install", "pstack", "--tool", "cursor", "--yes"]) == 0
    assert "New line." in (disk / "poteto-mode" / "SKILL.md").read_text()
    assert "MY EDIT" in kept_text(base) and "MY NOTES" in kept_text(base)
    assert not (disk / "tdd").exists() and len(kept(base)) == 2
    assert sorted(p.name for p in (disk / ".pstack").iterdir()) == ["LICENSE", "install.json"]


@pytest.mark.parametrize("step", ["place", "keep"])
def test_a_failed_update_leaves_the_old_skill(world, capsys, monkeypatch, step):
    base = edited(world)
    newer(world)
    name = "poteto-mode" if step == "place" else "tdd"
    old = (base / name / "SKILL.md").read_text()
    owner, call = (os, "rename") if step == "place" else (shutil, "copytree")
    real, failed = getattr(owner, call), []

    def fail(source, target, **more):
        there = Path(target) == base / name or "pstack-kept" in str(target)
        if there and not failed:
            failed.append(target)
            if step == "keep":
                real(source, target, **more)
            raise OSError(errno.ENOSPC, "No space left on device")
        return real(source, target, **more)

    monkeypatch.setattr(owner, call, fail)
    assert main(["skills", "install", "pstack", "--tool", "cursor", "--yes"]) != 0
    assert failed and (base / name / "SKILL.md").read_text() == old
    assert kept(base) == []
