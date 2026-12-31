"""Cards on the board: `memory card` from any shell, and the helper hooks that fill them.

The tests drive `memory card` as a plain shell runs it, with no hook and no agent variable, which
is the path for Cursor, Pi, OpenCode and Grok. They replay the Claude Code helper hooks as
`tests/test_helper_purpose.py` does, and assert the state and the holder of each card.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from conftest import git
from test_helper_purpose import PURPOSE, Hooks, stored_notes, worktree

from cairnkit import board, cards, helpers, hookrun
from cairnkit.cli import main
from cairnkit.hookrun import CUT_NOTE, _cut
from cairnkit.memory import Memory
from cairnkit.paths import find_project
from cairnkit.selection import FRAME_FOOTER, FRAME_HEADER
from cairnkit.session import start_session

SECRET = "sk-abcdefghijklmnopqrstuvwxyz123456"


def stored(mem) -> list[dict]:
    """Each card, open (`board/`) or done and dropped (`board/done/`)."""
    paths = [*(mem / "board").glob("c-*.json"), *(mem / "board" / "done").glob("c-*.json")]
    return [json.loads(path.read_text()) for path in sorted(paths, key=lambda path: path.name)]


def one(mem, short: str) -> dict:
    [found] = [card for card in stored(mem) if card["id"].endswith(short[1:])]
    return found


def card(capsys, *args, code=0) -> str:
    capsys.readouterr()
    assert main(["card", *args]) == code
    out = capsys.readouterr()
    return out.out + out.err


def added(capsys, *args) -> str:
    """Add a card. Return its short id, from the line `added c-xxxx to STATE: "TITLE"`."""
    return card(capsys, "add", *args).split()[1]


def board_text(capsys, *args) -> str:
    capsys.readouterr()
    assert main(["board", *args]) == 0
    return capsys.readouterr().out


def load_text(capsys) -> str:
    capsys.readouterr()
    assert main(["load"]) == 0
    return capsys.readouterr().out


def section(text: str, heading: str) -> list[str]:
    """The lines of one load section, from its heading to the next heading."""
    lines = text.splitlines()
    start = next(n for n, line in enumerate(lines) if line.startswith(heading))
    end = next(
        (n for n in range(start + 1, len(lines)) if lines[n].startswith("## ")),
        lines.index(FRAME_FOOTER) if FRAME_FOOTER in lines else len(lines),
    )
    return lines[start:end]


def group(text: str, heading: str) -> str:
    """One group of `memory board`, from its heading to the next blank line."""
    lines = text.splitlines()
    start = next(n for n, line in enumerate(lines) if line.startswith(heading))
    end = next((n for n in range(start, len(lines)) if not lines[n]), len(lines))
    return "\n".join(lines[start:end])


def plain_shell(repo, *args) -> subprocess.CompletedProcess:
    """`memory card` as a shell runs it, with no hook payload and no agent variable."""
    return subprocess.run(
        [sys.executable, "-m", "cairnkit", "card", *args],
        cwd=repo,
        env=dict(os.environ),
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_memory_card_from_a_plain_shell_moves_one_card_through_each_state(repo, mem):
    done = plain_shell(repo, "add", "Prod smoke test on staging")
    assert done.returncode == 0, done.stderr
    short = done.stdout.split()[1]
    assert done.stdout == f'added {short} to next: "Prod smoke test on staging"\n'
    steps = [
        ("start", short),
        ("block", short, "--on", "check", "uv run pytest -q", "--why", "two tests fail"),
        ("next", short),
        ("backlog", short),
        ("start", short, "--why", "the tests pass now"),
        ("done", short, "--why", "the smoke test passed"),
    ]
    out = []
    for step in steps:
        done = plain_shell(repo, *step)
        assert done.returncode == 0, done.stderr
        assert len(done.stdout.splitlines()) == 1, done.stdout
        out.append(done.stdout)
    assert out[0] == f"{short} is doing, held by agent in this checkout, branch main\n"
    assert out[1] == f"{short} is blocked on check uv run pytest -q: two tests fail\n"
    assert out[5] == f"{short} is done (said: the smoke test passed)\n"
    data = one(mem, short)
    states = [line["state"] for line in data["history"]]
    assert states == ["next", "doing", "blocked", "next", "backlog", "doing", "done"]
    assert data["state"] == "done" and data["source"] == "agent"
    assert data["done_by"] == {"kind": "said", "ref": "the smoke test passed"}
    assert data["agent"] == {"tool": "", "session": "", "helper": None, "kind": "", "call": None}
    assert data["checkout"] == str(repo) and data["branch"] == "main" and data["base"]
    assert all(line["by"] == "agent" for line in data["history"])
    shown = plain_shell(repo, "show", short).stdout
    assert "history:" in shown and "blocked by agent: two tests fail" in shown
    assert shown.rstrip().endswith(cards.DATA_LINE)


def test_an_agent_shell_names_its_tool_and_session(repo, mem, capsys, monkeypatch):
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "lead-7")
    short = added(capsys, "Wire the host link", "--start")
    data = one(mem, short)
    assert data["state"] == "doing"
    assert data["agent"]["tool"] == "claude" and data["agent"]["session"] == "lead-7"
    assert data["history"][0]["by"] == "agent:claude"


def test_bad_input_says_why_and_writes_nothing(repo, mem, capsys):
    assert "no card c-ffff" in card(capsys, "start", "c-ffff", code=1)
    short = added(capsys, "Build the API")
    assert "--on card needs one value" in card(
        capsys, "block", short, "--on", "card", "--why", "x", code=1
    )
    assert "a card cannot wait on itself" in card(
        capsys, "block", short, "--on", "card", short, "--why", "x", code=1
    )
    assert "--on owner takes no value" in card(
        capsys, "block", short, "--on", "owner", "extra", "--why", "x", code=1
    )
    assert "no fact f-20990101-0000" in card(
        capsys, "done", short, "--fact", "f-20990101-0000", code=1
    )
    assert "a card needs a title" in card(capsys, "add", "  ", code=1)
    data = one(mem, short)
    assert data["state"] == "next" and len(data["history"]) == 1 and len(stored(mem)) == 1


def test_a_card_is_never_removed_and_each_id_form_names_it(repo, mem, capsys):
    short = added(capsys, "Old idea", "--backlog")
    full = one(mem, short)["id"]
    card(capsys, "drop", full, "--why", "the owner chose another way")
    card(capsys, "next", full[:-2])
    data = one(mem, short)
    assert [line["state"] for line in data["history"]] == ["backlog", "dropped", "next"]
    assert len(stored(mem)) == 1


def test_card_text_is_masked_cleaned_and_shown_as_data(repo, mem, capsys):
    short = added(capsys, f"Rotate api_key={SECRET} \x1b[2J now")
    raw = (mem / "board" / f"{one(mem, short)['id']}.json").read_text()
    assert SECRET not in raw and "\x1b" not in raw
    text = board_text(capsys)
    assert SECRET not in text and "\x1b" not in text and board.DATA_LINE in text
    load = load_text(capsys)
    inside = stored_notes(load)
    assert short in inside and SECRET not in load, "the board loads inside the frame, as data"


# The helper hooks.


@pytest.fixture
def hooks(repo, mem):
    assert main(["hooks", "install", "--agent", "claude"]) == 0
    made = Hooks(repo)
    made.load(repo, "s1")
    return made


def test_a_helper_call_with_a_card_id_joins_that_card(repo, mem, hooks, capsys):
    short = added(capsys, "Host link per invitation")
    path = worktree(repo)
    hooks.call(repo, "toolu_1", description=f"[{short}] Build the API", isolation="worktree")
    data = one(mem, short)
    assert data["state"] == "doing" and data["source"] == "agent" and len(stored(mem)) == 1
    assert data["agent"]["call"] == "toolu_1" and data["agent"]["session"] == "s1"
    assert data["agent"]["tool"] == "claude" and data["agent"]["helper"] is None
    assert data["history"][-1]["by"] == "hook:helper-call"

    context = hooks.start(repo, "a1", path)
    data = one(mem, short)
    assert data["agent"]["helper"] == "a1" and data["agent"]["kind"] == "general-purpose"
    assert data["checkout"] == str(path) and data["branch"] == path.name and data["base"]
    assert data["history"][-1]["why"] == cards.HELPER_STARTED
    assert board.HELPER_HEADING in context and short in context

    hooks.subagent_stop(repo, "a1", path)
    data = one(mem, short)
    assert data["state"] == "doing", "a helper end is a history line; the lead moves the card"
    assert data["history"][-1] == {**data["history"][-1], "by": "hook:subagent-stop"}
    assert data["history"][-1]["why"] == cards.HELPER_ENDED


def test_a_helper_call_with_no_card_id_makes_a_doing_card_from_its_purpose(repo, mem, hooks):
    hooks.call(repo, "toolu_1")
    [data] = stored(mem)
    assert data["source"] == "hook" and data["state"] == "doing" and data["title"] == PURPOSE
    assert data["agent"]["call"] == "toolu_1" and data["history"][0]["by"] == "hook:helper-call"
    hooks.call(repo, "toolu_1")
    assert len(stored(mem)) == 1, "the same call heard twice makes one card"


def test_a_foreground_helper_that_returned_ends_on_its_card(repo, mem, hooks):
    hooks.call(repo, "toolu_1")
    hooks.returned(repo, "toolu_1", {"status": "completed", "content": []})
    [data] = stored(mem)
    assert data["history"][-1]["why"] == cards.HELPER_ENDED
    assert data["history"][-1]["by"] == "hook:helper-result"


def test_the_lead_load_names_the_card_once_with_its_helper(repo, mem, hooks):
    path = worktree(repo)
    hooks.call(repo, "toolu_1", isolation="worktree")
    hooks.start(repo, "a1", path)
    text = stored_notes(hooks.load(repo, "s2"))
    lines = section(text, "## Board")
    [line] = [line for line in lines if line.startswith("- [doing]")]
    assert "helper general-purpose a1 in .worktrees/" in line
    [helper] = [line for line in text.splitlines() if line.startswith("- [helper]")]
    short = line.split()[2]
    assert helper.startswith(f'- [helper] card {short} "{PURPOSE}"')
    assert PURPOSE not in line and "(title under Live work)" in line, "the title is said once"
    assert text.index("## Live work") < text.index("## Board")


def test_a_hook_card_whose_helper_left_no_work_goes_to_done_at_the_next_load(repo, mem, hooks):
    path = worktree(repo)
    hooks.call(repo, "toolu_1", isolation="worktree")
    hooks.start(repo, "a1", path)
    hooks.subagent_stop(repo, "a1", path)
    assert stored(mem)[0]["state"] == "doing"
    text = hooks.load(repo, "s2")
    [data] = stored(mem)
    assert data["state"] == "done"
    assert data["done_by"] == {"kind": "said", "ref": cards.NO_WORK_LEFT}
    assert data["history"][-1]["by"] == "tool:load" and "## Board" not in text


def test_a_card_the_agent_made_or_a_helper_with_work_left_keeps_its_state(repo, mem, hooks, capsys):
    short = added(capsys, "Build the API")
    joined, busy = worktree(repo, "joined"), worktree(repo, "busy")
    hooks.call(repo, "toolu_1", description=f"[{short}] Build the API", isolation="worktree")
    hooks.start(repo, "a1", joined)
    hooks.call(repo, "toolu_2", description="Write the docs", isolation="worktree")
    hooks.start(repo, "a2", busy)
    (busy / "docs.md").write_text("left\n")
    hooks.subagent_stop(repo, "a1", joined)
    hooks.subagent_stop(repo, "a2", busy)
    text = stored_notes(hooks.load(repo, "s2"))
    assert all(data["state"] == "doing" for data in stored(mem))
    lines = section(text, "## Board")
    assert sum("helper ended" in line for line in lines) == 2, lines


def test_a_helper_load_shows_only_its_card_and_the_card_it_waits_on(repo, mem, hooks, capsys):
    other = added(capsys, "Unrelated work")
    waits = added(capsys, "Schema migration")
    mine = added(capsys, "Build the API")
    path = worktree(repo)
    hooks.call(repo, "toolu_1", description=f"[{mine}] Build the API", isolation="worktree")
    card(capsys, "block", mine, "--on", "card", waits, "--why", "it needs the schema")
    context = hooks.start(repo, "a1", path)
    lines = section(stored_notes(context), "## Board")
    assert lines[0] == board.HELPER_HEADING and len(lines) == 3
    assert lines[1].startswith(f"- [blocked: card {waits}] {mine} ")
    assert waits in lines[2] and other not in "\n".join(lines)


def test_a_helper_end_adds_no_block_by_itself_and_the_next_prompt_names_it_once(repo, mem, hooks):
    hooks.load(repo, "s9")
    path = worktree(repo, "api")
    hooks.call(repo, "toolu_9", session="s9", isolation="worktree")
    hooks.start(repo, "a9", path, session="s9")
    (path / "api.py").write_text("left\n")
    hooks.subagent_stop(repo, "a9", path, session="s9")
    assert hooks.run("stop", repo, "s9") == ""
    said = hooks.run("prompt", repo, "s9", prompt="what next")
    assert "Helper ended; card c-" in said and "still shows doing" in said
    assert hooks.run("stop", repo, "s9") == ""
    assert "Helper ended" not in hooks.run("prompt", repo, "s9", prompt="and now")


def test_a_helper_end_joins_a_block_that_runs_anyway(repo, mem, hooks):
    path = worktree(repo, "api")
    hooks.call(repo, "toolu_1", isolation="worktree")
    hooks.start(repo, "a1", path)
    (path / "api.py").write_text("left\n")
    hooks.subagent_stop(repo, "a1", path)
    (repo / "README.md").write_text("the lead changed it\n")
    reason = json.loads(hooks.run("stop", repo, "s1"))["reason"]
    assert "The work changed" in reason and reason.count("Helper ended; card c-") == 1
    assert "Helper ended" not in hooks.run("prompt", repo, "s1", prompt="ok")


def test_changed_work_with_no_card_asks_for_one_with_the_next_prompt(repo, mem, hooks):
    (repo / "README.md").write_text("changed\n")
    reason = json.loads(hooks.run("stop", repo, "s1"))["reason"]
    assert "The work changed" in reason and "No card" not in reason, "the block keeps its size"
    assert cards.NO_CARD in hooks.run("prompt", repo, "s1", prompt="ok")


def test_changed_work_with_a_card_of_this_session_asks_for_none(
    repo, mem, hooks, capsys, monkeypatch
):
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s1")
    added(capsys, "Change the readme", "--start")
    (repo / "README.md").write_text("changed\n")
    assert "The work changed" in hooks.run("stop", repo, "s1")
    assert "No card" not in hooks.run("prompt", repo, "s1", prompt="ok")


def test_a_card_error_keeps_the_helper_record_and_the_helper_load(repo, mem, capsys, monkeypatch):
    def boom(*_args, **_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(cards, "on_call", boom)
    monkeypatch.setattr(cards, "on_start", boom)
    call = {
        "session_id": "s1",
        "tool_name": "Agent",
        "tool_use_id": "toolu_1",
        "tool_input": {"description": "Build the API", "prompt": "Build it."},
    }
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(call)))
    assert main(["hook", "helper-call", "--agent", "claude"]) == 0
    start = {"session_id": "s1", "agent_id": "a1", "agent_type": "", "cwd": str(repo)}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(start)))
    capsys.readouterr()
    assert main(["hook", "subagent-start", "--agent", "claude"]) == 0
    assert "Project memory" in capsys.readouterr().out
    [record] = helpers._read(Memory.open(find_project(repo)))
    assert record.about == "Build the API" and record.agent == "a1"


@pytest.mark.alone
def test_a_held_card_lock_skips_the_card_and_keeps_the_hook_in_time(repo, mem, hooks, capsys):
    import fcntl

    short = added(capsys, "Build the API")
    card_id = one(mem, short)["id"]
    (mem / "board" / ".locks").mkdir(exist_ok=True)
    with (mem / "board" / ".locks" / f"{card_id}.lock").open("ab") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        begun = time.monotonic()
        hooks.call(repo, "toolu_1", description=f"[{short}] Build the API")
        hooks.call(repo, "toolu_2", description="A call with a new card")
        assert time.monotonic() - begun < 2 * hookrun.HELPER_BUDGET
        assert "is being changed by another agent" in card(capsys, "start", short, code=1)
    calls = {record.call for record in helpers._read(Memory.open(find_project(repo)))}
    assert calls == {"toolu_1", "toolu_2"}, "the helper records do not wait on a card"
    assert one(mem, short)["state"] == "next"
    titles = {data["title"] for data in stored(mem)}
    assert titles == {"Build the API", "A call with a new card"}, "a new card waits on no other"


# Two writers.

WRITER = """
import sys
from cairnkit import cards
from cairnkit.memory import Memory
from cairnkit.paths import find_project

memory = Memory.open(find_project())
action, target, tag, count = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])
for n in range(count):
    while True:
        try:
            if action == "add":
                cards.create(memory, f"{tag} {n}", "next", by=tag)
            else:
                cards.update(memory, target, lambda card: cards.noted(card, tag, f"{tag} {n}"))
            break
        except cards.CardBusy:
            pass
"""


def run_together(repo, *runs) -> None:
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", WRITER, *map(str, args)],
            cwd=repo,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for args in runs
    ]
    for proc in procs:
        _, err = proc.communicate(timeout=120)
        assert proc.returncode == 0, err


def test_two_writers_on_two_cards_and_on_one_card_lose_no_move(repo, mem, capsys):
    first, second = added(capsys, "First"), added(capsys, "Second")
    one_id, two_id = one(mem, first)["id"], one(mem, second)["id"]
    count = 25
    run_together(repo, ("move", one_id, "a", count), ("move", two_id, "b", count))
    assert len(one(mem, first)["history"]) == 1 + count
    assert len(one(mem, second)["history"]) == 1 + count
    run_together(repo, ("move", one_id, "c", count), ("move", one_id, "d", count))
    whys = [line["why"] for line in one(mem, first)["history"]]
    assert len(whys) == 1 + 3 * count
    assert all(f"{tag} {n}" in whys for tag in "acd" for n in range(count))
    run_together(repo, ("add", "-", "e", 10), ("add", "-", "f", 10))
    ids = [data["id"] for data in stored(mem)]
    assert len(ids) == 22 and len({cards.suffix(card_id) for card_id in ids}) == 22
    assert not list((mem / "board").glob(".card-*.tmp")), "each write replaced its temp file"


# Another agent stops in the middle of its new card, until it reads a line.
SLOW_CREATE = """
import os, secrets, sys
from cairnkit import cards
from cairnkit.memory import Memory
from cairnkit.paths import find_project

memory = Memory.open(find_project())
real = os.replace

def replace(*args, **kwargs):
    print("writing", flush=True)
    sys.stdin.readline()
    real(*args, **kwargs)

os.replace = replace
secrets.token_hex = lambda size: "aaaaaa"
cards.create(memory, "Slow", "next", by="slow")
"""


@contextlib.contextmanager
def slow_create(repo):
    """The block runs while another agent stands still in the write of the card "Slow"."""
    slow = subprocess.Popen(
        [sys.executable, "-c", SLOW_CREATE],
        cwd=repo,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert slow.stdout.readline() == "writing\n"
        yield
    finally:
        slow.communicate("go\n", timeout=60)
    assert slow.returncode == 0


def test_a_new_card_does_not_wait_for_the_new_card_of_another_agent(repo, mem, hooks, capsys):
    with slow_create(repo):
        hooks.call(repo, "toolu_1", description="From a hook")
        card(capsys, "add", "From a shell")
        assert {data["title"] for data in stored(mem)} == {"From a hook", "From a shell"}
    assert {data["title"] for data in stored(mem)} == {"From a hook", "From a shell", "Slow"}


def test_two_new_cards_with_one_id_at_the_same_moment_lose_no_card(repo, mem, monkeypatch):
    memory = Memory.open(find_project(repo))
    made = {"Slow"}
    monkeypatch.setattr("secrets.token_hex", lambda size: "aaaaaa")
    with slow_create(repo), contextlib.suppress(cards.CardBusy):
        cards.create(memory, "Second", "next", by="test")
        made.add("Second")
    assert {data["title"] for data in stored(mem)} == made, "a card is made and kept, or refused"


def test_a_new_card_never_replaces_a_card_that_took_its_id_meanwhile(repo, mem, monkeypatch):
    memory = Memory.open(find_project(repo))
    digits = iter(["aaaaaa", "bbbbbb"])

    def token_hex(size):
        found = next(digits)
        if found == "aaaaaa":  # another agent draws the same digits, and is first
            with monkeypatch.context() as patch:
                patch.setattr("secrets.token_hex", lambda size: "aaaaaa")
                cards.create(memory, "First", "next", by="other")
        return found

    monkeypatch.setattr("secrets.token_hex", token_hex)
    cards.create(memory, "Second", "next", by="test")
    assert {cards.suffix(data["id"]): data["title"] for data in stored(mem)} == {
        "aaaaaa": "First",
        "bbbbbb": "Second",
    }


# The size of `## Board` and its place in a cut.


def fill_cards(mem, count=20) -> None:
    memory = Memory.open(find_project(mem.parent / "proj"))
    long = "with a long title of twelve words that fills the line"
    for n in range(count):
        state = cards.OPEN[n % 4]
        holder = {"tool": "claude", "session": f"s{n}", "helper": None, "kind": "", "call": None}
        made = cards.create(memory, f"Card {n} {long}", state, by="test", agent=holder)
        if state == "blocked":
            blocked = {"kind": "owner", "ref": "", "why": "a question " * 20, "since": ""}
            cards.update(memory, made["id"], lambda card, b=blocked: {**card, "blocked_on": b})


def test_the_board_section_stays_small_with_20_open_cards(repo, mem, capsys):
    fill_cards(mem)
    memory = Memory.open(find_project(repo))
    lines, shown = board.section(memory, "s1")
    assert len(lines) <= board.LOAD_LINES
    assert sum(len(line.split()) for line in lines) <= board.LOAD_WORDS
    assert lines[0] == board.LOAD_HEADING and lines[1].startswith("- [blocked: owner] ")
    assert lines[-1].startswith("- 5 in backlog, ") and "more open card(s) not shown" in lines[-1]
    hidden = int(lines[-1].split(", ")[1].split()[0])
    assert len(shown) + hidden == 15
    loaded = section(stored_notes(load_text(capsys)), "## Board")
    assert loaded == lines


def test_a_cut_drops_short_term_before_the_board_and_the_board_before_pinned():
    def block(heading, tag, count=3):
        return [heading, *(f"- [{tag:5}] " + "word " * 40 for _ in range(count))]

    lines = [
        "# Project memory (/m)",
        FRAME_HEADER,
        *block("## Live work", "live", 2),
        *block(board.LOAD_HEADING, "board"),
        *block("## Pinned", "pin"),
        *block("## Short-term (branch x)", "short"),
        *block("## Long-term", "long"),
        FRAME_FOOTER,
        "9 fact(s) shown.",
    ]
    text = "\n".join(lines)
    bullet = len(lines[3]) + 1
    gone = 6 * bullet + len("## Long-term\n") + len("## Short-term (branch x)\n") + bullet // 2
    out = _cut(text, len(text) + len(CUT_NOTE) + 1 - gone).splitlines()
    assert CUT_NOTE in out
    assert not any(line.startswith(("- [short", "- [long")) for line in out)
    assert sum(line.startswith("- [board") for line in out) == 2, "the board went after them"
    assert sum(line.startswith("- [pin") for line in out) == 3, "pinned facts outlast the board"
    assert sum(line.startswith("- [live") for line in out) == 2


# `memory check` and `memory board`.


def test_memory_check_names_a_damaged_card_and_the_views_go_on(repo, mem, capsys):
    good = added(capsys, "A good card")
    (mem / "board" / "c-20261119-dead.json").write_text("{not json")
    bad = {"id": "c-20261119-beef", "title": 5}
    (mem / "board" / "c-20261119-beef.json").write_text(json.dumps(bad))
    capsys.readouterr()
    assert main(["check"]) == 0
    out = capsys.readouterr().out
    assert "board/c-20261119-dead.json: no card that the tool can read (it is no JSON)" in out
    assert "board/c-20261119-beef.json: no card that the tool can read (it needs a title" in out
    assert "remove" not in out and "edit" not in out, "no memory file is changed by hand"
    assert "`memory card add`" in out
    assert main(["check", "--strict"]) == 1
    text = board_text(capsys)
    assert good in text and "2 file(s) in the board folder are no card" in text
    assert good in "\n".join(section(stored_notes(load_text(capsys)), "## Board"))
    assert good != added(capsys, "Another card"), "a damaged file keeps its id from a new card"


@pytest.mark.parametrize(
    "change",
    [
        {"history": []},
        {"history": [{"state": "dropped", "by": "agent", "why": ""}]},
        {"done_by": {"kind": "said"}},
        {"blocked_on": {"kind": "elsewhere"}},
        {"agent": {"session": 7}},
        {"rank": True},
        {"checkout": "/tmp/a\0b"},
    ],
)
def test_a_card_with_a_field_of_the_wrong_shape_is_left_out(repo, mem, capsys, change):
    short = added(capsys, "A card that a hand broke")
    path = mem / "board" / f"{one(mem, short)['id']}.json"
    data = {**json.loads(path.read_text()), "state": "dropped", **change}
    path.write_text(json.dumps(data))
    assert short not in board_text(capsys, "--all")
    assert "1 file(s) in the board folder are no card" in board_text(capsys)
    assert "## Board" not in load_text(capsys)
    assert "no card c-" in card(capsys, "show", short, code=1)


def test_the_board_shows_cards_by_state_with_the_session_and_tool_filters(
    repo, mem, capsys, monkeypatch
):
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "lead-7")
    doing = added(capsys, "Wire the host link", "--start")
    monkeypatch.delenv("CLAUDECODE")
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID")
    waiting = added(capsys, "Phone checks")
    later = added(capsys, "Old idea", "--backlog")
    blocked = added(capsys, "Reply email: choose the sender")
    card(capsys, "block", blocked, "--on", "owner", "--why", "Which sender address?")
    text = board_text(capsys)
    progress = group(text, "In progress")
    assert progress.startswith("In progress (1)") and f'{doing}  "Wire the host link"' in progress
    assert "claude session lead-7 in this checkout, branch main" in progress
    assert "no agent at work" in progress
    assert f"{blocked}  " in group(text, "Blocked") and "on owner: Which sender address?" in text
    assert group(text, "Next").startswith("Next (1)") and waiting in group(text, "Next")
    assert "Backlog: 1 card(s). Run `memory board --all`" in text and later not in text
    assert later in board_text(capsys, "--all")
    session = board_text(capsys, "--session", "lead-7")
    assert doing in session and waiting not in session and blocked not in session
    assert doing in board_text(capsys, "--agent", "claude")
    assert doing not in board_text(capsys, "--agent", "codex")
    data = json.loads(board_text(capsys, "--json", "--session", "lead-7"))
    assert data["filters"]["session"] == "lead-7"
    [row] = [row for row in data["rows"] if row["card"]]
    assert row["card"] == doing and row["tool"] == "claude" and row["state"] == "doing"
    assert row["session"] == "lead-7" and row["holder"] == "session"


def test_done_shows_the_cards_since_the_newest_session_and_five_more(
    repo, mem, capsys, monkeypatch
):
    monkeypatch.setenv("MEMORY_NOW", "2026-11-01T10:00:00+00:00")
    old = [added(capsys, f"Old {n}") for n in range(8)]
    for short in old:
        card(capsys, "done", short)
    monkeypatch.delenv("MEMORY_NOW")
    memory = Memory.open(find_project(repo))
    start_session(memory, "lead")
    state = json.loads((mem / ".sessions" / "lead.json").read_text())
    state["clock"] = time.time() - 60
    (mem / ".sessions" / "lead.json").write_text(json.dumps(state))
    new = [added(capsys, f"New {n}") for n in range(2)]
    for short in new:
        card(capsys, "done", short)
    done = group(board_text(capsys), "Done")
    assert done.startswith("Done (7)") and all(short in done for short in new)
    assert sum(short in done for short in old) == 5
    assert "3 older done or dropped card(s) not shown" in done
    assert group(board_text(capsys, "--all"), "Done").startswith("Done (10)")


def test_a_board_folder_reached_through_a_link_is_not_written(repo, mem, tmp_path, capsys):
    outside = tmp_path / "outside"
    outside.mkdir()
    (mem / "board").symlink_to(outside)
    assert "error:" in card(capsys, "add", "Through a link", code=1)
    assert not list(outside.iterdir())
    capsys.readouterr()
    assert main(["check"]) == 0
    assert "board is a link, or under a link, in the memory folder" in capsys.readouterr().out


def test_memory_check_warns_when_the_done_folder_is_a_link(repo, mem, tmp_path, capsys):
    added(capsys, "Build the API")
    outside = tmp_path / "outside"
    outside.mkdir()
    (mem / "board" / "done").symlink_to(outside)
    capsys.readouterr()
    assert main(["check"]) == 0
    assert "board/done is a link" in capsys.readouterr().out


# Done cards live in `board/done/`, so the cost of a hook does not grow with them.


def card_files(mem, card_id) -> list[str]:
    return [
        str(path.relative_to(mem / "board"))
        for path in (mem / "board" / f"{card_id}.json", mem / "board" / "done" / f"{card_id}.json")
        if path.exists()
    ]


def test_a_done_card_is_one_file_in_the_done_folder_until_a_reopen(repo, mem, capsys):
    short = added(capsys, "Build the API")
    card_id = one(mem, short)["id"]
    assert len(cards.suffix(card_id)) == 6 and card_files(mem, card_id) == [f"{card_id}.json"]
    card(capsys, "done", short, "--why", "it works")
    assert card_files(mem, card_id) == [f"done/{card_id}.json"]
    assert short in card(capsys, "show", short), "a short id names a done card too"
    card(capsys, "next", short)
    assert card_files(mem, card_id) == [f"{card_id}.json"]
    card(capsys, "drop", short[:-2], "--why", "not needed")
    assert card_files(mem, card_id) == [f"done/{card_id}.json"]
    assert [line["state"] for line in one(mem, short)["history"]] == [
        "next",
        "done",
        "next",
        "dropped",
    ]


def test_a_card_of_an_older_build_with_four_hex_digits_still_works(repo, mem, capsys):
    newer = added(capsys, "A newer card")
    old = json.loads(json.dumps(one(mem, newer)))
    old["id"] = "c-20261101-a3f0"
    (mem / "board" / f"{old['id']}.json").write_text(json.dumps(old))
    assert "c-a3f0 is doing" in card(capsys, "start", "c-a3f0")
    assert "c-a3f0" in board_text(capsys) and newer in board_text(capsys)


def write_done_cards(mem, count) -> None:
    """Done cards as a long project leaves them, written fast with no command."""
    place = mem / "board" / "done"
    place.mkdir(parents=True, exist_ok=True)
    at = "2026-11-01T10:00:00Z"
    for n in range(count):
        card_id = f"c-20261101-{n:06x}"
        data = {
            "id": card_id,
            "title": f"Old card {n}",
            "state": "done",
            "rank": n,
            "blocked_on": None,
            "agent": None,
            "checkout": None,
            "branch": None,
            "base": None,
            "facts": [],
            "done_by": {"kind": "said", "ref": ""},
            "source": "agent",
            "created_at": at,
            "updated_at": at,
            "history": [{"at": at, "state": "done", "by": "agent", "why": ""}],
        }
        (place / f"{card_id}.json").write_text(json.dumps(data))


@pytest.fixture
def opens(monkeypatch):
    """The files that the process opens in `board/done/`."""
    found: list[str] = []
    real = os.open

    def counted(path, *args, **kwargs):
        if f"{os.sep}board{os.sep}done{os.sep}" in os.fsdecode(path):
            found.append(os.fsdecode(path))
        return real(path, *args, **kwargs)

    monkeypatch.setattr(os, "open", counted)
    return found


def test_the_load_the_hooks_and_the_stop_read_no_done_card(repo, mem, capsys, opens):
    from cairnkit.check import read_health

    write_done_cards(mem, 3000)
    waiting = added(capsys, "Phone checks")
    memory = Memory.open(find_project(repo))
    start_session(memory, "s1")
    opens.clear()
    assert waiting in load_text(capsys)
    payload = {
        "tool_name": "Agent",
        "tool_use_id": "toolu_1",
        "tool_input": {"description": "Build the API", "prompt": "Build it."},
    }
    cards.on_call(memory, "s1", "claude", payload)
    cards.on_start(memory, {"agent_id": "a1", "agent_type": ""})
    cards.on_end(memory, {"agent_id": "a1"})
    read_health(find_project(repo))
    hookrun.stop_message(find_project(repo), None, "claude", {"session_id": "s1"})
    assert opens == [], "a hook reads the open cards only"
    assert len(stored(mem)) == 3002
    capsys.readouterr()
    text = board_text(capsys)
    assert "Done (5)" in text and "2995 older done or dropped card(s) not shown" in text
    assert len(opens) <= board.DONE_MORE + 1, "the board reads the newest done cards only"
    opens.clear()
    capsys.readouterr()
    assert main(["check"]) == 0
    assert len(opens) == 3000, "`memory check` reads each card"


@pytest.mark.alone
def test_the_load_takes_no_longer_with_thousands_of_done_cards(repo, mem, capsys):
    added(capsys, "Phone checks")

    def best() -> float:
        times = []
        for _ in range(3):
            begun = time.perf_counter()
            load_text(capsys)
            times.append(time.perf_counter() - begun)
        return min(times)

    few = best()
    write_done_cards(mem, 3000)
    many = best()
    assert many < few * 1.5 + 0.05, (few, many)


def test_a_card_read_stops_when_the_time_ends_and_says_so(repo, mem, capsys):
    from cairnkit import deadline

    added(capsys, "Phone checks")
    memory = Memory.open(find_project(repo))
    with deadline.within(-1):
        found = cards.scan(memory)
        lines, _ = board.section(memory)
    assert not found.complete and found.cards == []
    assert lines[0] == board.LOAD_HEADING and "the time ran out" in lines[-1]


CREATE_ONCE = """
import sys, time
from pathlib import Path
from cairnkit import cards
from cairnkit.memory import Memory
from cairnkit.paths import find_project

memory = Memory.open(find_project())
go = Path(sys.argv[2])
while not go.exists():
    time.sleep(0.001)
for n in range(int(sys.argv[3])):
    cards.create(memory, f"{sys.argv[1]} {n}", "doing", by="hook:helper-call", source="hook")
"""


@pytest.mark.alone
def test_parallel_creates_with_thousands_of_done_cards_all_succeed(repo, mem, tmp_path):
    write_done_cards(mem, 3000)
    go = tmp_path / "go"
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", CREATE_ONCE, f"w{n}", str(go), "5"],
            cwd=repo,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for n in range(6)
    ]
    time.sleep(1)
    go.write_text("")
    for proc in procs:
        _, err = proc.communicate(timeout=120)
        assert proc.returncode == 0, err
    made = list((mem / "board").glob("c-*.json"))
    assert len(made) == 30, "no create lost its card to a held lock"


# A hook that meets a held card lock.


def helper_holder(agent="a1", call="toolu_1") -> dict:
    return {"tool": "claude", "session": "s1", "helper": agent, "kind": "", "call": call}


@contextlib.contextmanager
def held_lock(mem, card_id, seconds):
    """Hold the lock of one card from another thread, for `seconds`."""
    import fcntl
    import threading

    (mem / "board" / ".locks").mkdir(parents=True, exist_ok=True)
    fh = (mem / "board" / ".locks" / f"{card_id}.lock").open("ab")
    fcntl.flock(fh, fcntl.LOCK_EX)

    def release():
        time.sleep(seconds)
        fcntl.flock(fh, fcntl.LOCK_UN)

    thread = threading.Thread(target=release)
    thread.start()
    try:
        yield
    finally:
        thread.join()
        fh.close()


@pytest.mark.alone
def test_a_hook_waits_once_more_for_a_card_lock_held_past_one_wait(repo, mem):
    from cairnkit import deadline

    memory = Memory.open(find_project(repo))
    made = cards.create(memory, "Build the API", "doing", by="test", agent=helper_holder())
    with held_lock(mem, made["id"], cards.LOCK_WAIT * 1.5), deadline.within(3.0):
        cards.on_end(memory, {"agent_id": "a1"})
    assert one(mem, cards.short(made["id"]))["history"][-1]["why"] == cards.HELPER_ENDED


@pytest.mark.alone
def test_a_held_lock_on_one_card_does_not_stop_the_hook_on_the_next(repo, mem):
    from cairnkit import deadline

    memory = Memory.open(find_project(repo))
    first = cards.create(memory, "First", "doing", by="test", agent=helper_holder())
    second = cards.create(memory, "Second", "doing", by="test", agent=helper_holder())
    with held_lock(mem, first["id"], cards.LOCK_WAIT * 3), deadline.within(3.0):
        cards.on_end(memory, {"agent_id": "a1"})
    assert one(mem, cards.short(second["id"]))["history"][-1]["why"] == cards.HELPER_ENDED
    assert one(mem, cards.short(first["id"]))["history"][-1]["why"] != cards.HELPER_ENDED


def test_a_background_helper_whose_launch_is_heard_before_its_start_gets_its_checkout(
    repo, mem, hooks
):
    path = worktree(repo)
    hooks.call(repo, "toolu_1", isolation="worktree", run_in_background=True)
    hooks.returned(repo, "toolu_1", {"status": "async_launched", "agentId": "a1"})
    [data] = stored(mem)
    assert data["agent"]["helper"] == "a1" and data["checkout"] == str(repo)
    hooks.start(repo, "a1", path)
    [data] = stored(mem)
    assert data["checkout"] == str(path) and data["branch"] == path.name and data["base"]
    assert [line["why"] for line in data["history"]] == [cards.HELPER_CALLED, cards.HELPER_STARTED]


# What a card id in a helper's description joins.


@pytest.mark.parametrize("close", [("done",), ("drop", "--why", "not needed")])
def test_a_card_id_of_a_done_or_dropped_card_makes_a_new_card(repo, mem, hooks, capsys, close):
    short = added(capsys, "Build the API")
    card(capsys, close[0], short, *close[1:])
    state = one(mem, short)["state"]
    hooks.call(repo, "toolu_1", description=f"[{short}] Build the API again")
    assert one(mem, short)["state"] == state and len(one(mem, short)["history"]) == 2
    [new] = [data for data in stored(mem) if data["source"] == "hook"]
    assert new["state"] == "doing" and new["agent"]["call"] == "toolu_1"
    assert new["title"] == "Build the API again"


def test_a_second_helper_on_a_card_that_a_live_helper_holds_gets_its_own_card(
    repo, mem, hooks, capsys
):
    short = added(capsys, "Build the API")
    hooks.call(repo, "toolu_1", description=f"[{short}] Build the API")
    hooks.start(repo, "a1", repo)
    hooks.call(repo, "toolu_2", description=f"[{short}] Test the API")
    data = one(mem, short)
    assert data["agent"]["call"] == "toolu_1" and data["agent"]["helper"] == "a1"
    [new] = [card for card in stored(mem) if card["source"] == "hook"]
    assert new["agent"]["call"] == "toolu_2" and new["title"] == "Test the API"
    assert data["history"][-1]["why"] == f"{cards.SECOND_HELPER}: card {cards.short(new['id'])}"
    hooks.subagent_stop(repo, "a1", repo)
    hooks.call(repo, "toolu_3", description=f"[{short}] Fix the API")
    assert one(mem, short)["agent"]["call"] == "toolu_3", "a helper that ended gives the card up"


# The one move of the tool: a hook card whose helper is known to have left no work.


def test_a_plain_helper_that_ends_moves_its_hook_card_to_done(repo, mem, hooks):
    hooks.call(repo, "toolu_1")
    hooks.start(repo, "a1", repo)
    (repo / "README.md").write_text("the helper changed the lead's checkout\n")
    hooks.subagent_stop(repo, "a1", repo)
    [data] = stored(mem)
    assert data["state"] == "done" and data["done_by"] == {"kind": "said", "ref": cards.PLAIN_END}
    assert data["history"][-2]["why"] == cards.HELPER_ENDED
    assert data["history"][-1]["by"] == "tool:helper-end"


def test_a_plain_foreground_helper_that_returns_moves_its_hook_card_to_done(repo, mem, hooks):
    hooks.call(repo, "toolu_1")
    hooks.start(repo, "a1", repo)
    hooks.returned(repo, "toolu_1", {"status": "completed", "content": []})
    [data] = stored(mem)
    assert data["state"] == "done" and data["done_by"]["ref"] == cards.PLAIN_END


def removed_by_claude_code(repo, path, keep_branch=False):
    """Claude Code removes the worktree of a helper that changed nothing, and its branch."""
    git(repo, "worktree", "remove", "--force", str(path))
    if not keep_branch:
        git(repo, "branch", "-D", path.name)


@pytest.mark.parametrize("keep_branch", [False, True])
def test_an_isolated_helper_whose_checkout_was_removed_moves_its_card_to_done(
    repo, mem, hooks, keep_branch
):
    path = worktree(repo)
    hooks.call(repo, "toolu_1", isolation="worktree")
    hooks.start(repo, "a1", path)
    removed_by_claude_code(repo, path, keep_branch)
    hooks.subagent_stop(repo, "a1", path)
    [data] = stored(mem)
    assert data["state"] == "done"
    assert data["done_by"] == {"kind": "said", "ref": cards.NO_WORK_LEFT}


def test_a_checkout_removed_after_the_end_moves_the_card_at_the_next_load(repo, mem, hooks):
    path = worktree(repo)
    hooks.call(repo, "toolu_1", isolation="worktree")
    hooks.start(repo, "a1", path)
    hooks.subagent_stop(repo, "a1", path)
    removed_by_claude_code(repo, path)
    assert stored(mem)[0]["state"] == "doing"
    hooks.load(repo, "s2")
    [data] = stored(mem)
    assert data["state"] == "done" and data["done_by"]["ref"] == cards.NO_WORK_LEFT
    assert data["history"][-1]["by"] == "tool:load"


def test_a_removed_checkout_whose_branch_holds_commits_keeps_the_card_doing(repo, mem, hooks):
    path = worktree(repo)
    hooks.call(repo, "toolu_1", isolation="worktree")
    hooks.start(repo, "a1", path)
    (path / "api.py").write_text("work\n")
    git(path, "add", "api.py")
    git(path, "commit", "-q", "-m", "api")
    removed_by_claude_code(repo, path, keep_branch=True)
    hooks.subagent_stop(repo, "a1", path)
    hooks.load(repo, "s2")
    [data] = stored(mem)
    assert data["state"] == "doing" and data["history"][-1]["why"] == cards.HELPER_ENDED


def test_a_helper_branch_renamed_with_commits_keeps_the_card_doing(repo, mem, hooks):
    path = worktree(repo)
    hooks.call(repo, "toolu_1", isolation="worktree")
    hooks.start(repo, "a1", path)
    (path / "api.py").write_text("work\n")
    git(path, "add", "api.py")
    git(path, "commit", "-q", "-m", "api")
    git(path, "branch", "-m", "renamed-api")
    git(repo, "worktree", "remove", "--force", str(path))
    hooks.subagent_stop(repo, "a1", path)
    hooks.load(repo, "s2")
    [data] = stored(mem)
    assert data["state"] == "doing", "a rename looks like a delete, so the commits keep the card"


def test_a_done_card_that_a_kill_left_in_the_open_folder_is_still_reached(
    repo, mem, capsys, monkeypatch
):
    short = added(capsys, "Build the API")
    card_id = one(mem, short)["id"]

    def killed(*args, **kwargs):
        raise KeyboardInterrupt

    with monkeypatch.context() as patch, pytest.raises(KeyboardInterrupt):
        patch.setattr(cards.os, "rename", killed)
        card(capsys, "done", short, "--why", "it works")
    assert card_files(mem, card_id) == [f"{card_id}.json"]
    assert short in card(capsys, "show", short)
    card(capsys, "done", short, "--why", "it works")
    assert card_files(mem, card_id) == [f"done/{card_id}.json"], "the next write ends the move"


def test_a_git_that_gives_no_answer_keeps_the_card_doing(repo, mem, hooks, monkeypatch):
    from cairnkit import live, paths

    path = worktree(repo)
    hooks.call(repo, "toolu_1", isolation="worktree")
    hooks.start(repo, "a1", path)
    memory = Memory.open(find_project(repo))
    records = helpers._read(memory)
    removed_by_claude_code(repo, path)
    for module in (live, paths):
        monkeypatch.setattr(module, "run_git", lambda *args, **kwargs: None)
    cards.on_end(memory, {"agent_id": "a1"}, records)
    assert cards.settle(memory, []) == []
    [data] = stored(mem)
    assert data["state"] == "doing" and data["history"][-1]["why"] == cards.HELPER_ENDED


def test_a_git_cut_in_the_load_keeps_the_card_doing(repo, mem, hooks):
    from cairnkit import deadline

    path = worktree(repo)
    hooks.call(repo, "toolu_1", isolation="worktree")
    hooks.start(repo, "a1", path)
    hooks.subagent_stop(repo, "a1", path)
    removed_by_claude_code(repo, path)
    memory = Memory.open(find_project(repo))
    with cards.shared():
        assert len(cards.scan(memory).cards) == 1, "the cards are read before the cut"
        with deadline.within(-1):
            assert cards.settle(memory, []) == []
    assert stored(mem)[0]["state"] == "doing"


def test_a_helper_in_a_folder_that_is_no_listed_checkout_keeps_its_card_doing(
    repo, mem, hooks, tmp_path
):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    hooks.call(repo, "toolu_1", isolation="worktree")
    hooks.start(repo, "a1", elsewhere)
    hooks.subagent_stop(repo, "a1", elsewhere)
    hooks.load(repo, "s2")
    [data] = stored(mem)
    assert data["state"] == "doing" and data["checkout"] == str(elsewhere)


def helper_in_own_checkout(repo, hooks, name="host-link-per-invitation", n=1, end=True):
    path = worktree(repo, name)
    hooks.call(repo, f"toolu_{n}", isolation="worktree")
    hooks.start(repo, f"a{n}", path)
    if end:
        hooks.subagent_stop(repo, f"a{n}", path)
    return path


def commit(path, file="api.py"):
    (path / file).write_text("work\n")
    git(path, "add", file)
    git(path, "commit", "-q", "-m", file)


def later_helper_calls_push_out_the_record(repo):
    """Each helper call adds a record, and the store keeps only the newest MAX_RECORDS."""
    memory = Memory.open(find_project(repo))
    for n in range(helpers.MAX_RECORDS):
        payload = {"tool_name": "Agent", "tool_use_id": f"toolu_later_{n}", "tool_input": {}}
        helpers.on_call(memory, "s9", payload)
    assert all(h.call.startswith("toolu_later_") for h in helpers._read(memory))
    return memory


def test_an_ended_helper_whose_record_went_and_whose_work_landed_moves_its_card_to_done(
    repo, mem, hooks
):
    path = helper_in_own_checkout(repo, hooks)
    commit(path)
    git(repo, "merge", "-q", "--ff-only", path.name)
    later_helper_calls_push_out_the_record(repo)
    hooks.load(repo, "s2")
    [data] = stored(mem)
    assert data["state"] == "done", "the checkout is clean and its commit is on main"
    assert data["done_by"] == {"kind": "said", "ref": cards.NO_WORK_LEFT}
    assert data["history"][-1] == {**data["history"][-1], "by": "tool:load", "why": cards.NO_WORK}


@pytest.mark.parametrize("name", ["feat+x", "user@host", "ünï"])
@pytest.mark.parametrize("record", ["read", "went"])
def test_a_helper_on_a_branch_with_an_odd_name_closes_its_card_once_its_work_landed(
    repo, mem, hooks, name, record
):
    path = helper_in_own_checkout(repo, hooks, name)
    commit(path)
    hooks.load(repo, "s2")
    assert [card["state"] for card in stored(mem)] == ["doing"], "the commit is not on main"
    git(repo, "merge", "-q", "--ff-only", name)
    if record == "went":
        later_helper_calls_push_out_the_record(repo)
    hooks.load(repo, "s3")
    assert [card["state"] for card in stored(mem)] == ["done"], "git takes the name, and it landed"


def test_an_ended_helper_whose_record_the_load_never_reads_moves_its_card_to_done(repo, mem, hooks):
    first = helper_in_own_checkout(repo, hooks, "first")
    for n, name in enumerate(["busy-1", "busy-2", "busy-3"], start=2):
        busy = helper_in_own_checkout(repo, hooks, name, n)
        commit(busy)
    hooks.load(repo, "s2")
    [data] = [card for card in stored(mem) if card["checkout"] == str(first)]
    assert data["state"] == "done", "three newer records with work take each read of the load"
    assert sum(card["state"] == "doing" for card in stored(mem)) == 3
    assert len(helpers._read(Memory.open(find_project(repo)))) == 4


@pytest.mark.parametrize("left", ["uncommitted", "unlanded"])
def test_an_ended_helper_whose_record_went_and_whose_checkout_holds_work_stays_doing(
    repo, mem, hooks, left
):
    path = helper_in_own_checkout(repo, hooks)
    if left == "uncommitted":
        (path / "api.py").write_text("work\n")
    else:
        commit(path)
    later_helper_calls_push_out_the_record(repo)
    hooks.load(repo, "s2")
    [data] = stored(mem)
    assert data["state"] == "doing" and data["history"][-1]["why"] == cards.HELPER_ENDED


def test_a_helper_with_no_end_whose_record_went_stays_doing(repo, mem, hooks):
    helper_in_own_checkout(repo, hooks, end=False)
    later_helper_calls_push_out_the_record(repo)
    hooks.load(repo, "s2")
    [data] = stored(mem)
    assert data["state"] == "doing" and data["history"][-1]["why"] == cards.HELPER_STARTED


def test_a_git_read_that_fails_keeps_the_card_of_a_record_that_went_doing(
    repo, mem, hooks, monkeypatch
):
    from cairnkit import live

    helper_in_own_checkout(repo, hooks)
    memory = later_helper_calls_push_out_the_record(repo)
    monkeypatch.setattr(live, "run_git", lambda *args, **kwargs: None)
    assert cards.settle(memory, []) == []
    [data] = stored(mem)
    assert data["state"] == "doing" and data["history"][-1]["why"] == cards.HELPER_ENDED
    monkeypatch.undo()
    assert cards.settle(memory, []) == [data["id"]], "with git back, the clean checkout settles"


def unlanded(repo, branch) -> int:
    return int(git(repo, "rev-list", "--count", branch, "^main").strip())


def test_a_new_checkout_in_the_folder_of_a_removed_one_keeps_the_card_of_the_old_branch_doing(
    repo, mem, hooks
):
    path = helper_in_own_checkout(repo, hooks, end=False)
    commit(path)
    hooks.subagent_stop(repo, "a1", path)
    later_helper_calls_push_out_the_record(repo)
    git(repo, "worktree", "remove", "--force", str(path))
    hooks.load(repo, "s2")
    assert stored(mem)[0]["state"] == "doing", "the kept branch holds the commit"
    git(repo, "worktree", "add", "-q", "-b", "other", str(path), "main")
    hooks.load(repo, "s3")
    assert unlanded(repo, path.name) == 1
    [data] = stored(mem)
    assert data["state"] == "doing", "a new checkout in that folder is not the helper's work"


MOVES = {
    "detached at main": ("checkout", "-q", "--detach", "main"),
    "on a new branch at main": ("switch", "-q", "-c", "next", "main"),
}


@pytest.mark.parametrize("move", MOVES)
@pytest.mark.parametrize("record", ["read", "of an older build", "went"])
def test_a_helper_that_moved_head_off_its_commits_keeps_its_card_doing(
    repo, mem, hooks, move, record
):
    path = helper_in_own_checkout(repo, hooks, end=False)
    commit(path)
    git(path, *MOVES[move])
    hooks.subagent_stop(repo, "a1", path)
    if record == "of an older build":
        records = mem / ".sessions" / "helpers" / "open.json"
        rows = json.loads(records.read_text())
        records.write_text(
            json.dumps([{k: v for k, v in r.items() if k != "branch"} for r in rows])
        )
    if record == "went":
        later_helper_calls_push_out_the_record(repo)
    hooks.load(repo, "s2")
    assert unlanded(repo, path.name) == 1
    [data] = stored(mem)
    assert data["state"] == "doing", "the helper's branch holds a commit that main does not"


@pytest.mark.parametrize("folder", ["build", "env"])
@pytest.mark.parametrize("record", ["read", "went"])
def test_an_uncommitted_change_to_a_tracked_file_in_a_build_folder_keeps_the_card_doing(
    repo, mem, hooks, folder, record
):
    path = helper_in_own_checkout(repo, hooks, end=False)
    (path / folder).mkdir()
    commit(path, f"{folder}/gen.py")
    git(repo, "merge", "-q", "--ff-only", path.name)
    (path / folder / "gen.py").write_text("an edit that no commit holds\n")
    hooks.subagent_stop(repo, "a1", path)
    if record == "went":
        later_helper_calls_push_out_the_record(repo)
    hooks.load(repo, "s2")
    [data] = stored(mem)
    assert data["state"] == "doing", f"{folder}/gen.py is tracked, so its edit is work"


@pytest.mark.parametrize("record", ["read", "went"])
def test_untracked_build_output_in_the_checkout_is_no_work(repo, mem, hooks, record):
    path = helper_in_own_checkout(repo, hooks, end=False)
    (path / "build").mkdir()
    (path / "build" / "out.o").write_text("output\n")
    (path / "debug.log").write_text("log\n")
    hooks.subagent_stop(repo, "a1", path)
    if record == "went":
        later_helper_calls_push_out_the_record(repo)
    hooks.load(repo, "s2")
    [data] = stored(mem)
    assert data["state"] == "done"


def count_git(monkeypatch) -> list[str]:
    from cairnkit import live, paths

    calls: list[str] = []
    for module in (live, paths):
        real = module.run_git
        monkeypatch.setattr(
            module, "run_git", lambda *a, real=real, **k: calls.append(a[1]) or real(*a, **k)
        )
    return calls


def test_a_load_checks_at_most_max_checks_cards_and_each_landed_card_closes_in_a_few_loads(
    repo, mem, hooks, monkeypatch
):
    names = [f"clean-{n}" for n in range(1, 6)] + ["open-6", "open-7"]
    paths = [
        helper_in_own_checkout(repo, hooks, name, n, end=False) for n, name in enumerate(names)
    ]
    for n, path in enumerate(paths):
        if path.name.startswith("open-"):
            commit(path)
        hooks.subagent_stop(repo, f"a{n}", path)
    memory = later_helper_calls_push_out_the_record(repo)
    calls = count_git(monkeypatch)
    for _ in range(25):
        calls.clear()
        cards.settle(memory, [])
        assert len(calls) <= 3 * cards.MAX_CHECKS, calls
        if all(c["state"] == "done" for c in stored(mem) if "clean-" in c["checkout"]):
            break
    states = {Path(c["checkout"]).name: c["state"] for c in stored(mem)}
    assert states == {
        **{f"clean-{n}": "done" for n in range(1, 6)},
        "open-6": "doing",
        "open-7": "doing",
    }, "a random 3 of 7 each load: a clean card is missed 25 times in a row at (4/7)**25"


def test_a_card_whose_record_the_load_read_waits_for_that_read(repo, mem, hooks, monkeypatch):
    helper_in_own_checkout(repo, hooks)
    memory = Memory.open(find_project(repo))
    records = helpers._read(memory)
    calls = count_git(monkeypatch)
    assert cards.settle(memory, [], records) == []
    assert calls == [], "the card path does not read that checkout again"
    [data] = stored(mem)
    assert cards.settle(memory, []) == [data["id"]], "with no read, the card path settles it"


def test_the_card_path_does_not_read_a_status_that_the_load_read_again(
    repo, mem, hooks, monkeypatch
):
    from cairnkit import live

    helper_in_own_checkout(repo, hooks)
    memory = later_helper_calls_push_out_the_record(repo)
    _, _, statuses = live._read_checkouts(memory, {}, False, set())
    calls = count_git(monkeypatch)
    [data] = stored(mem)
    assert cards.settle(memory, [], (), statuses) == [data["id"]]
    assert "--no-optional-locks" not in calls and len(calls) == 2, calls


def test_a_git_count_cut_after_the_status_keeps_the_card_doing(repo, mem, hooks, monkeypatch):
    from cairnkit import deadline, live

    helper_in_own_checkout(repo, hooks)
    memory = later_helper_calls_push_out_the_record(repo)
    real = live.run_git

    def cut_counts(path, *args, **kwargs):
        if args[0] == "rev-list":
            deadline.note_git_cut()
            return None
        return real(path, *args, **kwargs)

    monkeypatch.setattr(live, "run_git", cut_counts)
    assert cards.settle(memory, []) == []
    [data] = stored(mem)
    assert data["state"] == "doing"
    monkeypatch.undo()
    assert cards.settle(memory, []) == [data["id"]]


def test_a_helper_resumed_while_the_load_reads_its_checkout_keeps_its_card_doing(
    repo, mem, hooks, monkeypatch
):
    from cairnkit import live

    path = helper_in_own_checkout(repo, hooks)
    memory = later_helper_calls_push_out_the_record(repo)
    real = live.helper_work

    def resumed_meanwhile(*args, **kwargs):
        work = real(*args, **kwargs)
        cards.on_start(memory, {"agent_id": "a1", "cwd": str(path)})
        return work

    monkeypatch.setattr(live, "helper_work", resumed_meanwhile)
    assert cards.settle(memory, []) == []
    [data] = stored(mem)
    assert data["state"] == "doing" and data["history"][-1]["why"] == cards.HELPER_AGAIN


def test_a_card_whose_check_fails_does_not_stop_the_other_cards(repo, mem, hooks, monkeypatch):
    bad = helper_in_own_checkout(repo, hooks, "bad", 1, end=False)
    good = helper_in_own_checkout(repo, hooks, "good", 2, end=False)
    hooks.subagent_stop(repo, "a1", bad)
    hooks.subagent_stop(repo, "a2", good)
    memory = later_helper_calls_push_out_the_record(repo)
    real = os.path.isdir

    def fails(path):
        if str(path) == str(bad):
            raise RuntimeError("Symlink loop")
        return real(path)

    monkeypatch.setattr(os.path, "isdir", fails)
    cards.settle(memory, [])
    states = {Path(c["checkout"]).name: c["state"] for c in stored(mem)}
    assert states == {"bad": "doing", "good": "done"}


def test_the_lead_load_keeps_the_title_of_a_card_that_a_helper_joined_by_its_id(
    repo, mem, hooks, capsys
):
    short = added(capsys, "Host link per invitation")
    path = worktree(repo)
    hooks.call(repo, "toolu_1", description=f"[{short}] Build the API", isolation="worktree")
    hooks.start(repo, "a1", path)
    text = stored_notes(hooks.load(repo, "s2"))
    [line] = [line for line in section(text, "## Board") if line.startswith("- [doing]")]
    assert '"Host link per invitation"' in line and board.IN_LIVE not in line
    [helper] = [line for line in text.splitlines() if line.startswith("- [helper]")]
    assert helper.startswith(f"- [helper] card {short} ") and "Build the API" in helper


def test_a_history_line_with_no_known_state_makes_no_card(repo, mem, capsys):
    short = added(capsys, "Build the API")
    path = mem / "board" / f"{one(mem, short)['id']}.json"
    data = json.loads(path.read_text())
    data["history"].append({"at": "x", "state": "doing\x1b[2J\nnext", "by": "agent", "why": ""})
    path.write_text(json.dumps(data))
    assert "no card c-" in card(capsys, "show", short, code=1)
    assert "1 file(s) in the board folder are no card" in board_text(capsys)


def test_memory_card_show_cleans_each_stored_field(repo, mem, capsys):
    short = added(capsys, "Build the API")
    path = mem / "board" / f"{one(mem, short)['id']}.json"
    bad = "x\x1b[2J\ninjected line"
    data = json.loads(path.read_text())
    data.update(
        state="blocked",
        base=bad,
        facts=[bad],
        branch=bad,
        checkout=str(repo) + "\x1b[31m\nmore",
        blocked_on={"kind": "owner", "ref": bad, "why": bad, "since": bad},
        agent={"tool": bad, "session": bad, "helper": bad, "kind": bad, "call": bad},
    )
    data["history"].append({"at": bad, "state": "blocked", "by": bad, "why": bad})
    path.write_text(json.dumps(data))
    shown = card(capsys, "show", short)
    assert "\x1b" not in shown
    assert not any(line.startswith("injected") for line in shown.splitlines())
    assert len(shown.splitlines()) == 9, shown


def test_a_title_of_3000_characters_is_cut_when_written_and_when_shown(repo, mem, capsys):
    long = "x" * 3000
    short = added(capsys, long)
    assert len(one(mem, short)["title"]) == cards.TITLE_CHARS
    hand = added(capsys, "A card that a hand made long", "--start")
    path = mem / "board" / f"{one(mem, hand)['id']}.json"
    data = json.loads(path.read_text())
    data.update(title=long, state="blocked")
    data["blocked_on"] = {"kind": "check", "ref": "y" * 3000, "why": "z" * 3000, "since": ""}
    path.write_text(json.dumps(data))
    lines = section(stored_notes(load_text(capsys)), "## Board")
    assert all(len(line) <= board.LINE_CHARS for line in lines), [len(line) for line in lines]
    assert len("\n".join(lines)) <= board.LOAD_LINES * board.LINE_CHARS
    assert all(
        len(row.title) <= board.MAX_CHARS
        for row in board.read_board(Memory.open(find_project(repo))).rows
    )


def test_a_tool_with_only_a_stop_hook_is_told_of_an_ended_helper_once_it_hears_it(repo, mem):
    project = find_project(repo)
    memory = Memory.open(project)
    start_session(memory, "s9")
    holder = {**helper_holder(), "session": "s9"}
    made = cards.create(memory, "Build the API", "doing", by="test", agent=holder)
    cards.update(memory, made["id"], lambda c: cards.noted(c, "hook:subagent-stop", "helper ended"))
    assert hookrun.stop_message(project, None, "generic", {"session_id": "s9"}) is None
    (repo / "README.md").write_text("the lead changed it\n")
    said = hookrun.stop_message(project, None, "generic", {"session_id": "s9"})
    assert said and "Helper ended; card " in said, "the line waited for a stop that blocks"
    again = hookrun.stop_message(project, None, "generic", {"session_id": "s9"}) or ""
    assert "Helper ended" not in again


def test_the_lead_takes_a_card_from_a_plain_helper_only_after_it_ended(
    repo, mem, hooks, capsys, monkeypatch
):
    short = added(capsys, "Build the API")
    hooks.call(repo, "toolu_1", description=f"[{short}] Build the API")
    hooks.start(repo, "a1", repo)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s1")
    card(capsys, "start", short)
    assert one(mem, short)["agent"]["helper"] == "a1", "a running helper keeps its card"
    hooks.subagent_stop(repo, "a1", repo)
    assert "held by session s1" in card(capsys, "start", short)
    data = one(mem, short)
    assert data["agent"]["helper"] is None and data["agent"]["session"] == "s1"


def test_a_session_row_takes_the_title_of_its_card_and_not_a_branch_note(
    repo, mem, capsys, monkeypatch
):
    from cairnkit import live

    assert main(["add", "An old note about this branch", "--short"]) == 0
    memory = Memory.open(find_project(repo))
    other = worktree(repo, "other")
    (other / "notes.txt").write_text("work\n")
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "lead-7")
    short = added(capsys, "Wire the host link", "--start")
    live.note_working(memory, "lead-7")
    text = board_text(capsys)
    progress = group(text, "In progress")
    assert "An old note" not in text
    assert progress.count(short) == 1, "the card and its session make one row"
    lines = progress.splitlines()
    at = next(n for n, line in enumerate(lines) if short in line)
    assert lines[at] == f'  {short}  "Wire the host link"'
    assert lines[at + 1].startswith("      claude session lead-7 in this checkout, branch main")
    assert "at work" in lines[at + 1]
    [row] = [line for line in lines if ".worktrees/other" in line]
    assert row.startswith("  no agent in .worktrees/other"), "no card, so no title line"


def test_a_helper_end_never_moves_a_card_with_docs(repo, mem, hooks):
    hooks.call(repo, "toolu_1")
    hooks.start(repo, "a1", repo)
    [path] = (mem / "board").glob("c-*.json")
    data = json.loads(path.read_text())
    path.write_text(json.dumps({**data, "docs": {"subject": "group x", "story": None}}))
    hooks.subagent_stop(repo, "a1", repo)
    [data] = stored(mem)
    assert data["state"] == "doing", "only the story's fingerprint closes a docs card"
    assert data["history"][-1]["why"] == cards.HELPER_ENDED


def test_extra_fields_of_a_new_card_cannot_replace_its_own(repo, mem):
    memory = Memory.open(find_project(repo))
    with pytest.raises(ValueError, match="state"):
        cards.create(memory, "T", "backlog", by="tool:x", extra={"state": "done"})
    assert stored(mem) == []
    made = cards.create(memory, "T", "backlog", by="tool:x", extra={"docs": {"id": "a"}})
    assert made["state"] == "backlog" and made["docs"] == {"id": "a"}
