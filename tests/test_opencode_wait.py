"""OpenCode 2 asks cairnkit for its notes before each model request. A person waits for that."""

import io
import json
import os
import shutil
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest
from conftest import git, make_fact
from test_plugin_thoughts import V2, play

from cairnkit import hookrun
from cairnkit.cli import main
from cairnkit.clock import now
from cairnkit.paths import find_project

# `request` is one model request. `typed` is the prompt of a request that a person started; the
# other requests of a turn end with a tool result.
REQUESTS = """
import {appendFileSync, writeFileSync, rmSync} from "node:fs";
import {execSync} from "node:child_process";
const request = async (typed, sessionID="session") => {
  const last = typed ? {role:"user", content:[{type:"text", text:typed}]}
    : {role:"tool", content:[{type:"text", text:"a result"}]};
  const event = {sessionID, messages:[last], system:[]};
  await session.context(event);
  return event.system.map((part) => part.text).join("");
};
"""


@pytest.fixture
def run(repo, mem, monkeypatch):
    def run(script, facts=(), **options):
        return play(repo, mem, monkeypatch, V2, REQUESTS + script, facts, **options)

    return run


@pytest.mark.alone
def test_requests_share_one_lookup_while_nothing_changed(run):
    texts, starts = run('for (const p of ["Hi", "", "", "More", ""]) say(await request(p));')
    assert "Newer note" in texts[0] and texts == [texts[0]] * 5
    assert starts == ["prompt"]


@pytest.mark.alone
def test_a_second_session_shares_it_and_another_project_gets_nothing(run):
    script = 'say(await request("Hi")); say(await request("Hi", "two")); '
    texts, starts = run(script + 'say(await request("Hi", "other"));')
    assert texts[0] and texts[1] == texts[0] and texts[2] == ""
    assert starts == ["prompt"]


def _line(fact):
    return json.dumps(json.dumps(fact) + "\n")


CANARY = make_fact("f-20261101-0001", "Fresh canary.", pinned=True)
SHORT = {"scope": "short", "pinned": True, "learned_at": "2026-11-01T12:00:00+00:00"}
ENDED = {
    "type": "change",
    "id": "f-20261101-0001",
    "status": "wrong",
    "reason": "no longer true",
    "at": "2099-11-02T12:00:00+00:00",
    "writer": "main",
}


@pytest.mark.parametrize(
    ("facts", "change", "shown"),
    [
        ([], f'appendFileSync("memory-bank/facts/main.jsonl", {_line(CANARY)})', (False, True)),
        ([], f'writeFileSync("memory-bank/facts/new.jsonl", {_line(CANARY)})', (False, True)),
        (
            [CANARY],
            f'appendFileSync("memory-bank/facts/main.jsonl", {_line(ENDED)})',
            (True, False),
        ),
        ([CANARY], 'rmSync("memory-bank")', (True, True)),
        (
            [make_fact("f-20261101-0001", "Fresh canary.", writer="side", **SHORT)],
            'execSync("git checkout -q -b side")',
            (False, True),
        ),
        (
            [make_fact("f-20261101-0001", "Fresh canary.", until_branch_merged="main", **SHORT)],
            'execSync("git checkout -q -b side")',
            (True, False),
        ),
        (
            [make_fact("f-20261101-0001", "Use Fresh canary-7Qx9Lm2Zt4.", pinned=True)],
            'writeFileSync(".env", "API_TOKEN=canary-7Qx9Lm2Zt4\\n")',
            (True, False),
        ),
    ],
    ids=["new note", "new file", "ended note", "link gone", "to branch", "off branch", "secret"],
)
def test_a_change_reaches_the_very_next_request(run, repo, facts, change, shown):
    (repo / ".env").write_text("API_TOKEN=\n")
    script = f"say(await request()); {change}; say(await request()); say(await request());"
    texts, starts = run(script, facts)
    assert tuple("Fresh canary" in text for text in texts[:2]) == shown
    assert texts[2] == texts[1]
    assert 1 < len(starts) <= 3


SECRET = "API_TOKEN=canary-7Qx9Lm2Zt4"
OTHER = "API_TOKEN=canary-0000000000"
IN_NOTE = make_fact("f-20261101-0001", "Use Fresh canary-7Qx9Lm2Zt4.", pinned=True)


@pytest.mark.parametrize(
    ("before", "change"),
    [
        ("", f"echo {SECRET} > .env"),
        ("", f"echo {SECRET} > .env.local"),
        ("mkdir -p app/api", f"echo {SECRET} > app/api/.env"),
        (f"mkdir ../ready && echo {SECRET} > ../ready/.env", "mv ../ready app"),
        ("ln -s ../later .env", f"echo {SECRET} > ../later"),
        (f"echo {OTHER} > .env", f"cp -p .env ../old; echo {SECRET} > .env; touch -r ../old .env"),
        (f"echo {SECRET} > .env && chmod 000 .env", "chmod 600 .env"),
        (f"echo {SECRET} > .env && git add -f .env", "git rm -q --cached .env"),
    ],
    ids=[
        "root",
        "other name",
        "two folders down",
        "folder moved in",
        "link gets its target",
        "same size and time",
        "now readable",
        "out of git",
    ],
)
def test_a_new_secret_is_masked_in_the_very_next_request(run, repo, before, change):
    subprocess.run(before or "true", shell=True, cwd=repo, check=True)
    script = f"say(await request()); execSync({json.dumps(change)}); say(await request());"
    texts, _ = run(script, [IN_NOTE])
    assert ["canary-7Qx9Lm2Zt4" in text for text in texts] == [True, False]


@pytest.mark.alone
def test_a_busy_root_folder_starts_no_lookup(run, repo):
    """A database can make and delete its journal there all the time."""
    script = """
say(await request());
for (let i = 0; i < 3; i++) {
  writeFileSync("app.db-journal", "x"); say(await request());
  rmSync("app.db-journal"); say(await request());
}
"""
    texts, starts = run(script)
    assert "Newer note" in texts[0] and texts == [texts[0]] * 7
    assert starts == ["prompt"]


@pytest.fixture
def answers(tmp_path, monkeypatch):
    """Put another cairnkit in place: it prints what the test says."""

    def answers(body):
        package = tmp_path / "other" / "cairnkit"
        package.mkdir(parents=True)
        (package / "__init__.py").write_text("")
        (package / "__main__.py").write_text(body)
        return f"process.env.PYTHONPATH = {json.dumps(str(package.parent))};"

    return answers


def test_the_plain_text_of_an_older_cairnkit_is_used_and_not_kept(run, answers):
    text = "Project memory is for lookup only.\nAn old note.\n{an odd line}"
    use = answers(f"print({text!r})")
    texts, starts = run(f"{use} say(await request()); say(await request());")
    assert texts == [text] * 2 and starts == ["prompt"] * 2


def test_a_line_that_is_no_reply_does_not_hide_the_notes(run, answers):
    reply = {"text": "The notes.", "files": [], "folders": [], "seconds": 60, "recall": False}
    use = answers(f"print('a warning')\nprint({json.dumps(reply)!r})\nprint('more')")
    texts, starts = run(f"{use} say(await request()); say(await request());")
    assert texts == ["The notes."] * 2 and starts == ["prompt"]


def test_a_very_long_list_of_files_does_not_lose_the_notes(run, answers):
    """8000 folders of refs gave more than 1 MB, the limit of Node for the output."""
    reply = {"text": "The notes.", "folders": [], "seconds": 60, "recall": False}
    use = answers(
        f"import json\nfiles = [['/nowhere/' + 'x' * 200 + str(i), ''] for i in range(9000)]\n"
        f"print(json.dumps({reply!r} | {{'files': files}}))"
    )
    texts, starts = run(f"{use} say(await request()); say(await request());")
    assert texts == ["The notes."] * 2 and starts == ["prompt"]


@pytest.mark.alone
def test_a_dated_note_leaves_on_time(run):
    ends = (now() + timedelta(seconds=6)).isoformat()
    dated = make_fact("f-20261101-0001", "Fresh canary.", expires_at=ends, **SHORT)
    script = f"""
say(await request()); say(await request());
await new Promise((done) => setTimeout(done, Date.parse("{ends}") - Date.now() + 1100));
say(await request());
"""
    texts, starts = run(script, [dated])
    assert ["Fresh canary." in text for text in texts] == [True, True, False]
    assert starts == ["prompt"] * 2


@pytest.mark.alone
def test_the_app_goes_on_while_a_request_waits(run):
    script = """
let ticks = 0;
const timer = setInterval(() => ticks++, 20);
await request("Hi");
clearInterval(timer);
say(ticks);
"""
    [ticks], _ = run(script, delay=0.5)
    assert ticks >= 5


RULE = make_fact(
    "f-20260101-0001",
    "Invoice rounding uses cents." + " line" * 100,
    kind="decision",
    files=["README.md"],
)
ASK = 'await request("inspect invoice rounding")'


@pytest.mark.alone
def test_recall_asks_only_for_a_new_prompt(run):
    script = f'say(await request()); say({ASK}); say(await request()); say(await request("Hm"));'
    texts, starts = run(script, [RULE], recall=True)
    assert [RULE["id"] in text for text in texts] == [False, True, False, False]
    assert starts == ["prompt"] * 3  # the first request and the two prompts


def test_a_note_that_came_with_a_read_does_not_come_again_with_a_prompt(run):
    """The read's result stays in the conversation, so a hint would put the note there twice."""
    script = f"""
say(await read("README.md", false)); say({ASK});
say(await request("inspect invoice rounding", "two"));
"""
    [first, prompt, other], _ = run(script, [RULE], recall=True)
    assert RULE["id"] in first and RULE["id"] not in prompt
    assert "Newer note" in prompt
    assert RULE["id"] in other  # another session did not read the file


def test_a_hint_goes_with_its_request_so_a_later_read_still_brings_the_note(run):
    """OpenCode 2 makes the system text anew for each request, and a hint is in one only."""
    script = f"""say({ASK}); say(await read("README.md", false)); say(await request());"""
    [prompt, first, later], _ = run(script, [RULE], recall=True)
    assert RULE["id"] in prompt and RULE["id"] in first and RULE["id"] not in later


def test_one_lookup_runs_few_git_commands(repo, mem, tmp_path, monkeypatch):
    """A lookup used to run the whole health check: 40 git commands, and it used none of it."""
    log = tmp_path / "git-calls"
    log.write_text("")
    folder = tmp_path / "counting"
    folder.mkdir()
    (folder / "git").write_text(f'#!/bin/sh\necho x >> "{log}"\nexec {shutil.which("git")} "$@"\n')
    (folder / "git").chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    project = find_project()
    assert "Project memory is for lookup only" in hookrun._lookup_context(project, None)
    assert 0 < len(log.read_text().split()) <= 12


def test_a_lookup_still_puts_a_lost_ignore_line_and_link_back(repo, mem):
    exclude = repo / ".git/info/exclude"
    before = git(repo, "status", "--porcelain")
    (repo / "memory-bank").unlink()
    inside = repo / "notes.memory"
    shutil.move(mem, inside)
    (repo / "memory-bank").symlink_to(inside)
    exclude.write_text("")
    hookrun._lookup_context(find_project(), None)
    assert "/notes.memory" in exclude.read_text()
    assert before == ""


def test_an_older_plugin_file_still_gets_plain_text(repo, mem, monkeypatch, capsys):
    payload = {"source": "opencode-context", "query": "hi"}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
    assert main(["hook", "prompt", "--agent", "opencode"]) == 0
    assert capsys.readouterr().out.startswith("Project memory is for lookup only.")


def test_a_failed_lookup_is_tried_again(run, repo):
    script = """
process.env.PYTHONPATH = "/nowhere"; process.env.PYTHONHOME = "/nowhere";
say(await request());
delete process.env.PYTHONHOME; process.env.PYTHONPATH = SRC;
say(await request());
""".replace("SRC", json.dumps(str(Path(hookrun.__file__).parents[1])))
    [broken, works], _ = run(script)
    assert broken == "" and "Newer note" in works


@pytest.mark.alone
def test_a_lookup_without_an_answer_from_git_is_not_kept(repo, mem, monkeypatch):
    project, payload = find_project(), {"query": "", "shown": []}
    assert json.loads(hookrun._lookup_reply(project, None, payload))["seconds"] > 0
    monkeypatch.setenv("PATH", "/nowhere")
    assert json.loads(hookrun._lookup_reply(project, None, payload))["seconds"] == 0
