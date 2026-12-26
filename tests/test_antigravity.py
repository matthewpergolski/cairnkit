"""Antigravity CLI native hooks. https://antigravity.google/docs/hooks/?tab=cli"""

import io
import json
import shlex
import subprocess
import sys
from pathlib import Path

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
    before = {
        "cairnkit": {"SessionStart": [mine], "PreInvocation": [mine]},
        "linter": {"Stop": [mine]},
    }
    path.write_text(json.dumps(before))
    assert main(INSTALL) == 0
    assert "/hooks" in capsys.readouterr().out
    assert main(INSTALL) == 0
    assert "Already installed" in capsys.readouterr().out
    data = json.loads(path.read_text())
    assert data["cairnkit"]["SessionStart"][0] == mine
    assert len(data["cairnkit"]["SessionStart"]) == 2
    assert len(data["cairnkit"]["PreInvocation"]) == 2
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
    assert set(data["cairnkit"]) == {"SessionStart", "PreInvocation"}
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


def test_pre_invocation_injects_only_a_fresh_read(repo, mem, monkeypatch, capsys):
    assert main(INSTALL) == 0
    handlers = json.loads((repo / ".agents/hooks.json").read_text())["cairnkit"]
    [handler] = handlers["PreInvocation"]
    transcript = (
        Path.home()
        / ".gemini/antigravity-cli/brain"
        / SESSION
        / ".system_generated/logs/transcript.jsonl"
    )
    transcript.parent.mkdir(parents=True)
    payload = {
        "conversationId": SESSION,
        "hookEventName": "PreInvocation",
        "workspacePaths": [str(repo)],
        "cwd": str(repo),
        "transcriptPath": str(transcript),
        "lastUserInput": "Yes, merge.",
    }

    def hook(**changes):
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload | changes)))
        capsys.readouterr()
        start = changes.get("hookEventName") == "SessionStart"
        assert (
            main(["hook", "session-start" if start else "pre-invocation", "--agent", "antigravity"])
            == 0
        )
        return json.loads(capsys.readouterr().out)

    def pair(path, status="DONE"):
        call = {"name": "read_file", "args": {"Path": json.dumps(str(path))}}
        planner = dict(
            source="MODEL", type="PLANNER_RESPONSE", status="DONE", step_index=1, tool_calls=[call]
        )
        result = dict(
            source="MODEL",
            type="GENERIC",
            status=status,
            step_index=2,
            content="Created At: now\nCompleted At: now\nShowing lines 1-1 of 1\nCanary secret.",
        )
        return json.dumps(planner) + "\n" + json.dumps(result) + "\n"

    assert "pre-invocation" in handler["command"]
    linked = pair(repo / "README.md")
    transcript.write_text(linked)
    assert not hook()
    assert hook(hookEventName="SessionStart")["injectSteps"]
    write_facts(
        mem,
        [
            make_fact(
                "f-20261001-0001", "Approved to merge.", kind="decision", files=["README.md"]
            ),
            make_fact(
                "f-20261001-0002", "Keep this note local.", kind="decision", files=["README.md"]
            ),
        ],
    )
    assert not hook()
    (mem / "config.toml").write_text("thoughts = true\n")
    assert not hook(workspacePaths=[str(repo.parent)])
    assert not hook(conversationId="../invalid")
    assert not hook(transcriptPath=str(repo / "README.md"))
    assert not hook(cwd=str(repo.parent))
    other = transcript.with_name("other")
    transcript.rename(other)
    transcript.symlink_to(other)
    assert not hook()
    transcript.unlink()
    for data in (
        linked + "{}\n",
        linked + "broken",
        pair(repo / ".gitignore"),
        pair(repo / "README.md", "ERROR"),
        linked.replace("Showing lines", "Error"),
    ):
        transcript.write_text(data)
        assert not hook()
    if repo.is_relative_to("/private/tmp") and Path("/tmp").samefile("/private/tmp"):
        alias = Path("/tmp") / repo.relative_to("/private/tmp")
        linked = pair(alias / "README.md")
        payload.update(cwd=str(alias), workspacePaths=[str(alias)])
        payload["transcriptPath"] = str(transcript).replace("/private/tmp/", "/tmp/")
    transcript.write_text("X" * 100000 + "\n" + linked)
    monkeypatch.chdir(repo / ".agents")
    result = subprocess.run(
        ["sh", "-c", handler["command"]],
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        timeout=10,
        check=True,
    )
    text = json.loads(result.stdout)["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "[f-20261001-0002]" in text and "Keep this note local." in text
    assert "(no approval)" in text
    assert "Approved" not in text and "Canary" not in text and "Yes, merge" not in text
    assert not hook()
    assert not evidence_path(Memory.open(find_project(), None), SESSION).exists()
    assert not any(b"Canary secret" in p.read_bytes() for p in mem.rglob("*") if p.is_file())


SHOWN = "Created At: now\nCompleted At: now\nShowing lines 1-1 of 1\n"


@pytest.fixture
def agy(repo, mem, monkeypatch, capsys):
    """A started session with Thoughts on. Call it with one step: (file, result text) pairs."""
    (mem / "config.toml").write_text("thoughts = true\n")
    log = (
        Path.home()
        / ".gemini/antigravity-cli/brain"
        / SESSION
        / ".system_generated/logs/transcript.jsonl"
    )
    log.parent.mkdir(parents=True)

    def hook(name, event):
        payload = {
            "conversationId": SESSION,
            "hookEventName": name,
            "workspacePaths": [str(repo)],
            "cwd": str(repo),
            "transcriptPath": str(log),
        }
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
        capsys.readouterr()
        assert main(["hook", event, "--agent", "antigravity"]) == 0
        return capsys.readouterr().out

    def step(*reads):
        calls = [
            {
                "name": tool[0] if tool else "read_file",
                "args": {"Path": json.dumps(str(repo / name))},
            }
            for name, _, *tool in reads
        ]
        rows = [dict(type="PLANNER_RESPONSE", step_index=1, tool_calls=calls)]
        rows += [
            dict(type="GENERIC", step_index=n, content=text)
            for n, (_, text, *_) in enumerate(reads, 2)
        ]
        log.write_text(
            "".join(json.dumps(dict(row, source="MODEL", status="DONE")) + "\n" for row in rows)
        )
        return hook("PreInvocation", "pre-invocation")

    hook("SessionStart", "session-start")
    return step


def linked(number, *files):
    return make_fact(
        f"f-20261001-{number:04d}", f"Stored rule {number}.", kind="decision", files=list(files)
    )


def test_a_shown_note_does_not_hide_the_next_one(repo, mem, agy):
    (repo / "b.md").write_text("b\n")
    write_facts(mem, [linked(1, "README.md", "b.md"), linked(2, "b.md")])
    assert "Stored rule 1." in agy(("README.md", SHOWN))
    assert "Stored rule 2." in agy(("b.md", SHOWN))
    assert json.loads(agy(("b.md", SHOWN))) == {}


def test_several_reads_in_one_step_give_one_reminder(repo, mem, agy):
    (repo / "b.md").write_text("b\n")
    write_facts(mem, [linked(1, "b.md")])
    # A result does not say which file it holds, so one failed read makes the step unclear.
    assert json.loads(agy(("README.md", SHOWN), ("b.md", "Error: no such file"))) == {}
    assert "Stored rule 1." in agy(("README.md", SHOWN), ("b.md", SHOWN))


def test_another_tool_does_not_vouch_for_a_failed_read(repo, mem, agy):
    write_facts(mem, [linked(1, "README.md")])
    other = ("b.md", SHOWN, "view_log")
    assert json.loads(agy(("README.md", "Error: no such file"), other)) == {}
    assert json.loads(agy(other, ("README.md", "Error: no such file"))) == {}
    assert "Stored rule 1." in agy(("README.md", SHOWN), ("b.md", "Done.", "run_command"))


def test_a_large_read_gives_its_reminder(repo, mem, agy):
    write_facts(mem, [linked(1, "README.md")])
    assert "Stored rule 1." in agy(("README.md", SHOWN + "x" * 200_000))


@pytest.mark.parametrize("folder", [".", ".agents"])
@pytest.mark.parametrize("place", ["link", "path file", "variable", "none"])
def test_thoughts_off_starts_no_python_before_a_model_call(repo, mem, monkeypatch, folder, place):
    starts, python = repo.parent / "starts", repo.parent / "counting-python"
    python.write_text(f"#!/bin/sh\necho start >> {shlex.quote(str(starts))}\n")
    python.chmod(0o755)
    monkeypatch.setattr(sys, "executable", str(python))
    assert main(INSTALL) == 0
    [handler] = json.loads((repo / ".agents/hooks.json").read_text())["cairnkit"]["PreInvocation"]
    if place != "link":
        (repo / "memory-bank").unlink()
    if place == "path file":
        (repo / ".memory-path").write_text("../proj.memory\n")
    if place == "variable":
        monkeypatch.setenv("MEMORY_DIR", str(mem))

    def runs(setting):
        (mem / "config.toml").write_text(setting)
        starts.write_text("")
        # With no shell around it, the command must work too.
        out = subprocess.run(
            shlex.split(handler["command"]),
            cwd=repo / folder,
            input="{}",
            text=True,
            capture_output=True,
            timeout=10,
            check=True,
        ).stdout
        return out, starts.read_text().count("start")

    assert runs("thoughts = true\n") == ("", 1)
    # With no memory folder in sight, Python decides.
    off = ("", 1) if place == "none" else ("{}\n", 0)
    assert runs("thoughts = false\n") == off
    assert runs("# thoughts = true\n") == off
