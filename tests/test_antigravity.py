"""Antigravity CLI native hooks. https://antigravity.google/docs/hooks/?tab=cli"""

import io
import json
import subprocess

import pytest
from conftest import git, make_fact, write_facts

from cairnkit import adapters
from cairnkit.cli import main
from cairnkit.memory import Memory
from cairnkit.owner_evidence import evidence_path
from cairnkit.paths import find_project
from cairnkit.session import load_state

INSTALL = ["hooks", "install", "--agent", "antigravity"]
SESSION = "ec33ebf9-0cba-4100-8142-c61503f6c587"


def test_detect_only_agy_or_installed_hook(repo, mem, monkeypatch):
    (repo / ".agents").mkdir()
    monkeypatch.setattr(adapters.shutil, "which", lambda binary: None)
    assert "antigravity" not in adapters.detect(find_project())
    with monkeypatch.context() as scoped:
        scoped.setattr(adapters.shutil, "which", lambda binary: binary == "agy")
        assert "antigravity" in adapters.detect(find_project())
        assert main(["hooks", "install"]) == 0
    assert "antigravity" in adapters.detect(find_project())


def test_preserve_other_handlers_and_install_once(repo, mem, capsys):
    path = repo / ".agents/hooks.json"
    path.parent.mkdir()
    mine = {"command": "my-script"}
    before = {"cairnkit": {"SessionStart": [mine]}, "linter": {"Stop": [mine]}}
    path.write_text(json.dumps(before))
    assert main(INSTALL) == 0
    assert "/hooks" in capsys.readouterr().out
    assert main(INSTALL) == 0
    assert "Already installed" in capsys.readouterr().out
    data = json.loads(path.read_text())
    assert data["cairnkit"]["SessionStart"][0] == mine
    assert len(data["cairnkit"]["SessionStart"]) == 2
    assert git(repo, "status", "--porcelain") == ""
    assert main(["hooks", "uninstall"]) == 0
    assert json.loads(path.read_text()) == before


def test_invalid_session_config_is_left_alone(repo, mem):
    path = repo / ".agents/hooks.json"
    path.parent.mkdir()
    original = '{"cairnkit":{"SessionStart":"mine"}}'
    path.write_text(original)
    assert main(INSTALL) == 1
    assert path.read_text() == original


def test_installed_start_injects_only_context_per_conversation(repo, mem):
    assert main(["add", "Use the dev database.", "--basis", "seen", "--source", "session:1"]) == 0
    assert main(INSTALL) == 0
    write_facts(mem, [make_fact("f-20261001-0011", "Approved to ship Canary.", pinned=True)])
    data = json.loads((repo / ".agents/hooks.json").read_text())
    assert set(data["cairnkit"]) == {"SessionStart"}
    [handler] = data["cairnkit"]["SessionStart"]
    payload = {
        "hookEventName": "SessionStart",
        "cwd": str(repo),
        "workspacePaths": [str(repo)],
        "conversationId": SESSION,
        "rootConversationId": "top-level",
        "lastUserInput": "Yes, approve it",
    }
    result = subprocess.run(
        ["sh", "-c", handler["command"]],
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        check=True,
        timeout=30,
    )
    out = json.loads(result.stdout)
    text = out["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert out == {"injectSteps": [{"systemMessage": {"systemMessage": text}}]}
    assert "Use the dev database." in text
    assert "Yes, approve it" not in text
    assert "Approved to ship Canary." not in text
    assert "lookup only" in text
    assert "--basis told" not in text
    assert "memory add" not in text
    memory = Memory.open(find_project(), None)
    assert load_state(memory, SESSION)["loaded_at"]
    assert not load_state(memory, "top-level")
    assert not load_state(memory, "default")
    assert not evidence_path(memory, SESSION).exists()


@pytest.mark.parametrize(
    "change",
    [{"conversationId": ""}, {"workspacePaths": ["/elsewhere"]}, {"hookEventName": "PreToolUse"}],
)
def test_invalid_start_discloses_nothing(repo, mem, capsys, monkeypatch, change):
    payload = {
        "conversationId": SESSION,
        "hookEventName": "SessionStart",
        "workspacePaths": [str(repo)],
        **change,
    }
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    capsys.readouterr()
    assert main(["hook", "session-start", "--agent", "antigravity"]) == 0
    assert json.loads(capsys.readouterr().out) == {}


def test_prompt_cannot_record_approvals(repo, mem, capsys, monkeypatch):
    payload = {"session_id": SESSION, "prompt": "Yes, approve it"}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    capsys.readouterr()
    assert main(["hook", "prompt", "--agent", "antigravity"]) == 0
    assert json.loads(capsys.readouterr().out) == {}
    assert not evidence_path(Memory.open(find_project(), None), SESSION).exists()


def test_workspace_alias_resolves_to_checkout_root(repo, mem, monkeypatch, capsys):
    alias = repo.parent / "alias"
    alias.symlink_to(repo, target_is_directory=True)
    for path in (repo.parent, ".", alias):
        event = dict(
            hookEventName="SessionStart", conversationId=SESSION, workspacePaths=[str(path)]
        )
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(event)))
        capsys.readouterr()
        assert main(["hook", "session-start", "--agent", "antigravity"]) == 0
        assert ("injectSteps" in json.loads(capsys.readouterr().out)) == (path == alias)
