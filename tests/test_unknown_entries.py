"""Hook entries in a form that the tool does not know stay, and the person hears about them."""

from __future__ import annotations

import json

import pytest

from cairnkit import adapters, hooks_cmd
from cairnkit.cli import main
from cairnkit.paths import find_project

NESTED = ["claude", "codex", "grok"]
OWN = {"type": "command", "command": "make lint"}
KEPT = {
    "directly under the event": {"Stop": [OWN]},
    "text in the list": {"Stop": ["make lint"]},
    "hooks is no list": {"Stop": [{"matcher": "X", "hooks": OWN}]},
    "text among the handlers": {"Stop": [{"hooks": ["make lint", OWN]}]},
    "an empty group": {"Stop": [{"matcher": "X", "hooks": []}]},
    "another event is no list": {"Notification": {"command": "make lint"}},
    "another event is null": {"Notification": None},
    "an empty event": {"Notification": []},
    "null and an empty object in the list": {"Stop": [None, {}]},
}


def put(repo, name, hooks):
    path = repo / adapters.ADAPTERS[name].rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"hooks": hooks, "own": 1}))
    return path


def ours(path):
    data = json.loads(path.read_text())
    return [c for c in adapters._commands(data) if adapters.RUNS_OURS.search(c)]


@pytest.mark.parametrize("name", NESTED)
@pytest.mark.parametrize("form", KEPT)
def test_an_unknown_entry_stays_through_install_and_uninstall(repo, name, form):
    path = put(repo, name, KEPT[form])
    adapters.apply(find_project(), name, True, False)
    once = ours(path)
    assert once
    data = json.loads(path.read_text())
    for event, entries in KEPT[form].items():
        now = data["hooks"][event]
        assert now == entries if not isinstance(entries, list) else now[: len(entries)] == entries
    assert adapters.apply(find_project(), name, True, False) == []  # no second copy
    assert ours(path) == once
    adapters.apply(find_project(), name, False, False)
    assert json.loads(path.read_text()) == {"hooks": KEPT[form], "own": 1}


@pytest.mark.parametrize("name", NESTED)
@pytest.mark.parametrize("value", [OWN, "make lint", None, {"hooks": [OWN]}])
def test_an_event_that_we_need_in_another_form_is_told_and_kept(repo, mem, capsys, name, value):
    path = put(repo, name, {"Stop": value})
    before = path.read_bytes()
    capsys.readouterr()
    assert main(["hooks", "install", "--agent", name, "--no-git-hook"]) == 1
    out = capsys.readouterr().out
    assert f"skip {name}" in out and str(path) in out and "Stop" in out
    assert path.read_bytes() == before
    assert main(["hooks", "uninstall"]) == 0
    assert path.read_bytes() == before


@pytest.mark.parametrize("name", NESTED)
def test_our_own_command_in_another_form_gets_no_second_copy(repo, mem, capsys, name):
    mine = {"type": "command", "command": adapters.hook_command("stop", name)}
    path = put(repo, name, {"Stop": [mine, OWN]})  # directly under the event: ours, so it goes
    adapters.apply(find_project(), name, True, False)
    stops = json.loads(path.read_text())["hooks"]["Stop"]
    assert stops[0] == OWN and len([c for c in ours(path) if " stop " in c]) == 1
    for hooks in ({"Notification": {"hooks": [mine]}}, {"Stop": [{"hooks": mine}]}):
        path = put(repo, name, hooks)
        before = path.read_bytes()
        capsys.readouterr()
        assert main(["hooks", "install", "--agent", name, "--no-git-hook"]) == 1
        assert str(path) in capsys.readouterr().out and path.read_bytes() == before
        assert main(["hooks", "uninstall"]) == 1  # one of ours stays, so it says so
        assert str(path) in capsys.readouterr().out and path.read_bytes() == before


def test_a_command_beside_our_hooks_in_one_group_stays(repo):
    mine = {"type": "command", "command": adapters.hook_command("stop", "claude")}
    path = put(repo, "claude", {"Stop": [{"command": "make lint", "hooks": [mine]}]})
    adapters.apply(find_project(), "claude", False, False)
    assert json.loads(path.read_text())["hooks"]["Stop"][0]["command"] == "make lint"


@pytest.mark.parametrize("name", ["cursor", "antigravity"])
@pytest.mark.parametrize("value", [{"command": "make lint"}, "make lint", ["make lint"], None])
def test_the_other_json_files_stay_too(repo, mem, capsys, name, value):
    path = repo / adapters.ADAPTERS[name].rel
    path.parent.mkdir(parents=True, exist_ok=True)
    event, top = ("stop", "hooks") if name == "cursor" else ("SessionStart", "cairnkit")
    path.write_text(json.dumps({top: {event: value}}))
    before = path.read_bytes()
    capsys.readouterr()
    assert main(["hooks", "install", "--agent", name, "--no-git-hook"]) == 1
    assert str(path) in capsys.readouterr().out and path.read_bytes() == before


@pytest.mark.parametrize("text", ['{"hooks": {"Stop": "make lint"}}', "", "{broken"])
def test_a_session_start_tells_once_that_an_app_is_not_connected(
    repo, mem, capsys, monkeypatch, text
):
    found = ["claude"]
    monkeypatch.setattr(hooks_cmd, "INSTALL_ON_INIT", True)
    monkeypatch.setattr(adapters, "detect", lambda project: list(found))
    assert main(["init"]) == 0
    found.append("codex")
    path = repo / ".codex" / "hooks.json"
    path.parent.mkdir()
    path.write_text(text)

    def start():
        capsys.readouterr()
        assert main(["hook", "session-start", "--agent", "claude"]) == 0
        return capsys.readouterr().out

    assert main(["hook", "post-merge"]) == 0  # shows no text, so it tells none
    out = start()
    assert str(path) in out and "ell the person" in out and path.read_text() == text
    assert str(path) not in start()
    path.write_text("{}")
    start()
    assert adapters.holds_ours(path)
