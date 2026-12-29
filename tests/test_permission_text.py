"""Only a hook command makes a hook file ours. The person's own text in that file does not count."""

from __future__ import annotations

import json

import pytest
from conftest import add_worktree, git

from cairnkit import adapters, hooks_cmd, refresh
from cairnkit.cli import main
from cairnkit.paths import find_project

CLAUDE = ".claude/settings.local.json"
GROK = ".grok/hooks/cairnkit.json"
JSON_APPS = sorted(n for n, a in adapters.ADAPTERS.items() if a.rel.endswith(".json"))
TEXTS = [
    "Bash(cairnkit hooks install:*)",
    'Bash(git commit -m "Fix cairnkit hooks")',
    "Bash(grep -r 'project_memory hook' src)",
    "Bash(/gone/python -m cairnkit hook stop --agent claude)",
]


@pytest.fixture
def tools(repo, monkeypatch):
    found: list[str] = []
    monkeypatch.setattr(hooks_cmd, "INSTALL_ON_INIT", True)
    monkeypatch.setattr(adapters, "detect", lambda project: list(found))
    return found


@pytest.fixture(params=TEXTS, ids=["install", "commit", "grep", "whole-command"])
def allowed(request, repo):
    """Claude's file with one approved command, and no hook."""
    path = repo / CLAUDE
    path.parent.mkdir()
    path.write_text(json.dumps({"permissions": {"allow": [request.param]}}))
    return path


def start(agent="grok"):
    assert main(["hook", "session-start", "--agent", agent]) == 0


def ours(path) -> list[str]:
    return [c for c in adapters._commands(json.loads(path.read_text())) if "-m cairnkit hook" in c]


def test_init_connects_grok(tools, repo, allowed):
    before = allowed.read_text()
    tools[:] = ["codex", "grok"]
    assert main(["init"]) == 0
    assert ours(repo / GROK)
    assert allowed.read_text() == before


def test_grok_that_arrives_later_is_connected(tools, repo, allowed):
    tools[:] = ["codex"]
    assert main(["init"]) == 0
    tools.append("grok")
    start("codex")
    assert ours(repo / GROK)


def test_explicit_grok_writes_and_then_keeps_its_file(tools, repo, allowed, capsys):
    tools[:] = ["codex"]
    assert main(["init"]) == 0
    for _ in range(2):
        capsys.readouterr()
        assert main(["hooks", "install", "--agent", "grok"]) == 0
        assert ours(repo / GROK)
        assert "Claude Code's hooks here" not in capsys.readouterr().out


def test_explicit_grok_keeps_a_file_that_already_works(tools, repo, capsys):
    tools[:] = ["grok"]
    assert main(["init"]) == 0
    before = (repo / GROK).read_text()
    path = repo / CLAUDE
    path.parent.mkdir()
    path.write_text(json.dumps({"permissions": {"allow": [TEXTS[0]]}}))
    assert main(["hooks", "install", "--agent", "grok"]) == 0
    assert (repo / GROK).read_text() == before


def test_refresh_does_not_connect_claude(tools, repo, allowed):
    before = allowed.read_text()
    tools[:] = ["codex"]
    assert main(["init"]) == 0
    assert main(["init", "--refresh"]) == 0
    assert allowed.read_text() == before
    assert ours(repo / ".codex/hooks.json")


def test_a_new_worktree_does_not_connect_claude(tools, repo, allowed, monkeypatch):
    tools[:] = ["codex"]
    assert main(["init"]) == 0
    other = add_worktree(repo, "other")
    monkeypatch.chdir(other)
    assert main(["hook", "post-checkout"]) == 0
    assert ours(other / ".codex/hooks.json")
    assert not (other / CLAUDE).exists()


def test_uninstall_is_not_undone_by_a_refresh(tools, repo, allowed):
    before = json.loads(allowed.read_text())
    tools[:] = ["claude"]
    assert main(["init"]) == 0
    assert ours(allowed)
    assert main(["hooks", "uninstall"]) == 0
    assert json.loads(allowed.read_text()) == before
    assert main(["init", "--refresh"]) == 0
    assert json.loads(allowed.read_text()) == before


def test_with_no_record_claude_is_still_new(tools, repo, mem, allowed):
    tools[:] = ["codex"]
    assert main(["init"]) == 0
    (mem / hooks_cmd.SEEN_FILE).unlink()
    tools.append("claude")
    start("codex")
    assert ours(allowed)


def test_a_connected_claude_still_covers_grok_beside_the_permission(tools, repo, allowed, capsys):
    tools[:] = ["claude", "grok"]
    assert main(["init"]) == 0
    assert ours(allowed) and not (repo / GROK).exists()
    capsys.readouterr()
    assert main(["hooks", "install", "--agent", "grok"]) == 0
    assert "Claude Code's hooks here" in capsys.readouterr().out
    assert not (repo / GROK).exists()


def test_a_permission_is_no_stale_hook_beside_our_hooks(tools, repo, allowed):
    """The Python or the old start in a permission is not what the hooks run."""
    tools[:] = ["claude"]
    assert main(["init"]) == 0
    assert refresh.gone_pythons(find_project()) == []
    assert refresh.repo_line(find_project(), None, compare=True) is None


# --- each app, and files in other states ----------------------------------------------


@pytest.mark.parametrize("name", JSON_APPS)
def test_each_json_app_counts_only_hook_commands(repo, name):
    path = repo / adapters.ADAPTERS[name].rel
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"note": TEXTS, "statusLine": {"command": "cairnkit hook x"}}))
    assert not adapters.holds_ours(path)
    assert adapters.apply(find_project(), name, install=True, dry_run=False)
    assert adapters.holds_ours(path)
    assert adapters.apply(find_project(), name, install=False, dry_run=False)
    assert not adapters.holds_ours(path)
    assert json.loads(path.read_text())["note"] == TEXTS


@pytest.mark.parametrize("name", ["claude", "codex", "cursor", "grok"])
def test_the_persons_own_hook_with_those_words_stays(repo, name):
    path = repo / adapters.ADAPTERS[name].rel
    path.parent.mkdir(parents=True)
    own = {"type": "command", "command": "echo 'cairnkit hooks ran' >> log"}
    entry = own if name == "cursor" else {"hooks": [own]}
    event = "stop" if name == "cursor" else "Stop"
    path.write_text(json.dumps({"hooks": {event: [entry]}}))
    assert not adapters.holds_ours(path)
    adapters.apply(find_project(), name, install=True, dry_run=False)
    assert adapters.holds_ours(path)
    adapters.apply(find_project(), name, install=False, dry_run=False)
    assert json.loads(path.read_text())["hooks"] == {event: [entry]}


@pytest.mark.parametrize("name", ["pi", "opencode"])
def test_a_code_file_is_ours_by_its_first_line(repo, name):
    path = repo / adapters.ADAPTERS[name].rel
    path.parent.mkdir(parents=True)
    own = "// My own file.\n// It does what a cairnkit hook does.\n"
    path.write_text(own)
    assert not adapters.holds_ours(path)
    for install in (True, False):
        adapters.apply(find_project(), name, install=install, dry_run=False)
        assert path.read_text() == own
    path.unlink()
    adapters.apply(find_project(), name, install=True, dry_run=False)
    assert adapters.holds_ours(path)


OLD = "/old/python -m {} hook session-start --agent claude"


@pytest.mark.parametrize("module", ["cairnkit", "project_memory"])
def test_hooks_from_older_versions_are_ours(repo, module):
    path = repo / CLAUDE
    path.parent.mkdir()
    handler = {"type": "command", "command": OLD.format(module)}
    path.write_text(json.dumps({"hooks": {"SessionStart": [{"hooks": [handler]}]}}))
    assert adapters.holds_ours(path)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("", False),
        ("{}", False),
        ("[]", False),
        ("null", False),
        ('{"hooks": "cairnkit hook"}', False),
        ('{"hooks": {"Stop": null}, "x": "cairnkit hook"}', False),
        ('{"permissions": ["cairnkit hooks install"', False),
        ('{"hooks": {"Stop": [{"command": "' + OLD.format("cairnkit") + '"', True),
        ("[" * 100_000 + "cairnkit hook", False),
        ('{"x": "cairnkit hook", "hooks": ' + "[" * 2000 + "]" * 2000 + "}", False),
    ],
    ids=[
        "empty",
        "object",
        "list",
        "null",
        "text",
        "no-groups",
        "cut",
        "cut-ours",
        "deep",
        "deep-hooks",
    ],
)
def test_broken_and_empty_files(repo, text, expected):
    path = repo / CLAUDE
    path.parent.mkdir()
    path.write_text(text)
    assert adapters.holds_ours(path) is expected


# --- Claude Code's file cannot be read ------------------------------------------------


def broken(text: str) -> str:
    return text.rstrip()[:-1]  # the last brace is gone


@pytest.mark.parametrize("tracked", [False, True])
@pytest.mark.parametrize("agent", ["grok", "claude", "auto"])
def test_a_broken_claude_file_never_removes_a_working_grok_file(
    tools, repo, capsys, agent, tracked
):
    tools[:] = ["grok"]
    assert main(["init"]) == 0
    before = (repo / GROK).read_text()
    path = repo / CLAUDE
    path.parent.mkdir()
    path.write_text(broken(json.dumps({"permissions": {"allow": [TEXTS[3]]}})))
    if tracked:
        git(repo, "add", "-f", CLAUDE)
    text = path.read_text()
    tools[:] = ["claude", "grok"]
    capsys.readouterr()
    main(["hooks", "install", "--agent", agent])
    assert (repo / GROK).read_text() == before
    assert path.read_text() == text
    if not tracked or agent == "grok":
        assert f"{path} is not valid JSON" in capsys.readouterr().out


def test_grok_works_while_a_claude_file_with_our_hooks_is_broken(tools, repo, capsys):
    """No app runs a hook from a broken file. After the repair, one install ends the double."""
    tools[:] = ["claude", "grok"]
    assert main(["init"]) == 0
    path = repo / CLAUDE
    good = path.read_text()
    assert ours(path) and list(json.loads((repo / GROK).read_text())["hooks"]) == ["PostCompact"]
    path.write_text(broken(good))
    capsys.readouterr()
    assert main(["hooks", "install", "--agent", "grok"]) == 0
    out = capsys.readouterr().out
    assert f"{path} is not valid JSON" in out and "`memory hooks install`" in out
    assert "SessionStart" in json.loads((repo / GROK).read_text())["hooks"]
    path.write_text(good)
    assert main(["hooks", "install"]) == 0
    assert ours(path) and list(json.loads((repo / GROK).read_text())["hooks"]) == ["PostCompact"]
