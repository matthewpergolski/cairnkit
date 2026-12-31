"""`memory board` shows the work in groups, from what cairnkit records today, and writes nothing."""

from __future__ import annotations

import io
import json
import os
import time

import pytest
from conftest import add_worktree, git

from cairnkit import board as board_module
from cairnkit import live
from cairnkit.cli import main
from cairnkit.memory import Memory
from cairnkit.paths import find_project

HEADINGS = ["In progress", "Blocked", "Next", "Done"]
STATUS_LINES = [f"- step {n} of the release" for n in range(1, 11)]


def commit(tree, file="work.txt"):
    (tree / file).write_text("x\n")
    git(tree, "add", file)
    git(tree, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "work")


def helper_row(call, agent, tree, base, **extra):
    return {
        "call": call,
        "session": "lead-1",
        "kind": "general-purpose",
        "about": f"Build the {call}",
        "task": "",
        "started_at": time.time() - 600,
        "parent": "",
        "agent": agent,
        "checkout": str(tree),
        "base": base,
        **extra,
    }


@pytest.fixture
def team(repo, mem, capsys, monkeypatch):
    """A lead at work in the main checkout. Helper `parser` works in its own worktree with one
    commit and one changed file. Helper `loader` ended with a commit not landed. Helper `docs`
    ended with nothing left. The status note has 10 lines."""
    parser = add_worktree(repo, "parser")
    parser_base = git(parser, "rev-parse", "HEAD").strip()
    commit(parser)
    (parser / "parser.py").write_text("def parse(): pass\n")
    loader = add_worktree(repo, "loader")
    loader_base = git(loader, "rev-parse", "HEAD").strip()
    commit(loader)
    docs = add_worktree(repo, "docs")
    rows = [
        helper_row("parser", "a1b2c3d4e5", parser, parser_base),
        helper_row("loader", "f6e5d4c3b2", loader, loader_base, ended=True),
        helper_row("docs", "0a0b0c0d0e", docs, "HEAD", ended=True),
    ]
    folder = mem / ".sessions" / "helpers"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "open.json").write_text(json.dumps(rows))
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"session_id": "lead-1"})))
    assert main(["hook", "prompt", "--agent", "claude"]) == 0
    live.note_working(Memory.open(find_project(parser)), "lead-1")
    (mem / "notes" / "status.md").write_text("# Status\n\n" + "\n".join(STATUS_LINES) + "\n")
    capsys.readouterr()
    return {"parser": parser, "loader": loader, "docs": docs}


def board(capsys, *args):
    capsys.readouterr()
    assert main(["board", *args]) == 0
    return capsys.readouterr().out


def test_card_list_shows_the_default_board_with_helpers(team, capsys):
    expected = board(capsys)
    assert main(["card", "list"]) == 0
    assert capsys.readouterr().out == expected


def test_card_list_uses_the_requested_memory(mem, capsys, monkeypatch):
    monkeypatch.setenv("MEMORY_DIR", str(mem.parent / "missing"))
    expected = board(capsys, "--path", str(mem))
    assert main(["card", "list", "--path", str(mem)]) == 0
    assert capsys.readouterr().out == expected


def section(text, heading):
    """The lines of one group, from its heading to the next blank line."""
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(heading))
    end = next((i for i in range(start, len(lines)) if not lines[i]), len(lines))
    return lines[start:end]


def test_the_groups_print_in_order_with_holder_checkout_branch_and_badges(team, capsys):
    text = board(capsys)
    starts = [next(i for i, line in enumerate(text.splitlines()) if line.startswith(h))
              for h in HEADINGS]  # fmt: skip
    assert starts == sorted(starts)

    doing = "\n".join(section(text, "In progress"))
    assert doing.startswith("In progress (2)")
    assert '"Build the parser"' in doing
    assert "helper general-purpose a1b2c3 in .worktrees/parser, branch parser" in doing
    assert "1 commit(s) not landed" in doing and "uncommitted parser.py" in doing
    assert "at work 1m ago" in doing
    assert "session " in doing and "in this checkout, branch main" in doing

    assert section(text, "Blocked") == ["Blocked: none. No card is blocked."]

    nxt = section(text, "Next")
    assert nxt[0] == "Next (8, from notes/status.md)"
    assert nxt[1:] == [f"  {line}" for line in STATUS_LINES[:8]]
    assert section(text, "Backlog") == [
        "Backlog: 2 more line(s) of notes/status.md. Run `memory board --all` to list them."
    ]

    done = "\n".join(section(text, "Done"))
    assert done.startswith("Done (1)")
    assert '"Build the loader"' in done and "it ended" in done
    assert "in .worktrees/loader, branch loader" in done and "1 commit(s) not landed" in done
    assert "docs" not in text.lower().replace("notes/status.md", "")


def test_the_board_writes_no_file(team, repo, mem, capsys):
    old = time.time() - live.WORKING_SECONDS - 60
    stale = mem / ".sessions" / "live" / "0000000000000000-0000000000000000"
    stale.write_text(str(team["docs"]))
    os.utime(stale, (old, old))

    def snapshot():
        found = {}
        for top in (repo, mem):
            for folder, _, files in os.walk(top):
                for file in files:
                    path = os.path.join(folder, file)
                    if not os.path.islink(path):
                        info = os.stat(path)
                        found[path] = (info.st_size, info.st_mtime_ns)
        return found

    # A stat-dirty index makes `git status` write the index, unless it takes no optional lock.
    dirty = time.time() - 3600
    for tree in (repo, team["docs"]):
        os.utime(tree / "README.md", (dirty, dirty))
    before = snapshot()
    for args in ([], ["--all"], ["--json"], ["--here"], ["--agent", "lead"]):
        board(capsys, *args)
    assert snapshot() == before
    assert stale.exists(), "a load removes an old marker; the board only leaves it out"


def test_json_has_the_groups_counts_and_typed_rows(team, repo, capsys):
    data = json.loads(board(capsys, "--json"))
    assert [g["key"] for g in data["groups"]] == ["doing", "blocked", "next", "backlog", "done"]
    assert data["counts"] == {"doing": 2, "blocked": 0, "next": 8, "backlog": 2, "done": 1}
    assert data["complete"] is True
    assert data["filters"] == {"agent": None, "session": None, "here": False, "all": False}
    keys = {"group", "holder", "agent", "kind", "title", "checkout", "branch", "badges", "card"}
    keys |= {"commits", "files", "work_known", "tool", "session", "state"}
    assert all(set(row) == keys for row in data["rows"])
    assert "backlog" not in {row["group"] for row in data["rows"]}
    [parser] = [row for row in data["rows"] if row["agent"].startswith("a1b2")]
    assert parser["group"] == "doing" and parser["holder"] == "helper"
    assert parser["checkout"] == str(team["parser"].resolve()) and parser["branch"] == "parser"
    assert "1 commit(s) not landed" in parser["badges"]
    assert parser["card"] == ""
    assert parser["commits"] == 1 and parser["files"] == ["parser.py"]
    assert parser["work_known"] is True
    [session] = [row for row in data["rows"] if row["holder"] == "session"]
    assert session["checkout"] == str(repo.resolve()) and session["work_known"] is True
    assert session["commits"] is None and session["files"] == []
    queue = [row for row in data["rows"] if row["group"] == "next"]
    assert all(row["files"] is None and row["work_known"] is False for row in queue)
    all_rows = json.loads(board(capsys, "--json", "--all"))["rows"]
    assert sum(row["group"] == "backlog" for row in all_rows) == 2


def test_all_lists_the_backlog(team, capsys):
    backlog = section(board(capsys, "--all"), "Backlog")
    assert backlog == ["Backlog (2, from notes/status.md)", *(f"  {x}" for x in STATUS_LINES[8:])]


def test_agent_filter_keeps_one_holder(team, capsys):
    text = board(capsys, "--agent", "a1b2")
    assert '"Build the parser"' in text and "loader" not in text and "session " not in text
    assert "Next" not in text and "row(s) hidden by the filter" in text
    by_type = board(capsys, "--agent", "general-purpose")
    assert '"Build the parser"' in by_type and '"Build the loader"' in by_type
    lead = board(capsys, "--agent", "lead")
    assert "in this checkout, branch main" in lead and "helper " not in lead


@pytest.mark.parametrize(
    "words", [("--agent", "lead"), ("--session", "other"), ("--here",)], ids=lambda w: w[0]
)
def test_a_filter_that_hides_a_blocked_card_says_so(team, capsys, monkeypatch, words):
    assert main(["card", "add", "Pick a name"]) == 0
    short = capsys.readouterr().out.split()[1]
    assert main(["card", "block", short, "--on", "owner", "--why", "which name"]) == 0
    monkeypatch.chdir(team["parser"])
    assert section(board(capsys), "Blocked")[0] == "Blocked (1)"
    assert section(board(capsys, *words), "Blocked") == [
        "Blocked: 1 card(s), hidden by the filter. Run `memory board` to see them."
    ]


def test_here_keeps_the_rows_of_this_checkout(team, capsys, monkeypatch):
    assert "helper " not in board(capsys, "--here")
    monkeypatch.chdir(team["parser"])
    here = board(capsys, "--here")
    assert '"Build the parser"' in here and "branch main" not in here and "loader" not in here


def test_a_failed_count_is_unknown_and_keeps_the_ended_helper(team, capsys, monkeypatch):
    run_git = live.run_git
    monkeypatch.setattr(
        live, "run_git", lambda path, *a, **kw: None if "rev-list" in a else run_git(path, *a, **kw)
    )
    done = "\n".join(section(board(capsys), "Done"))
    assert '"Build the loader"' in done and "commits unknown" in done
    assert '"Build the docs"' in done, "an unknown count is no proof that no work is left"


@pytest.mark.alone
def test_a_hung_git_gives_unknown_lines_and_no_wait(team, capsys, monkeypatch, tmp_path):
    real = git(team["parser"], "--exec-path").strip() + "/git"
    slow = tmp_path / "slowbin"
    slow.mkdir()
    (slow / "git").write_text(
        '#!/bin/sh\ncase "$1" in --no-optional-locks) sleep 20;; esac\nexec "' + real + '" "$@"\n'
    )
    (slow / "git").chmod(0o755)
    monkeypatch.setenv("PATH", f"{slow}{os.pathsep}{os.environ['PATH']}")
    begun = time.monotonic()
    text = board(capsys)
    assert time.monotonic() - begun < 10
    assert "work unknown: its checkout was not read in time" in text
    assert "Done: none" not in text
    assert "so this board can miss work" in text


def test_an_empty_project_says_why_each_group_is_empty(repo, mem, capsys):
    text = board(capsys)
    assert "In progress: none." in text and "Blocked: none. No card is blocked." in text
    assert "Next: none. No card is next, and notes/status.md is empty." in text
    assert "Done: none." in text and "Backlog" not in text


def test_a_secret_in_a_helper_purpose_is_masked(team, mem, capsys):
    path = mem / ".sessions" / "helpers" / "open.json"
    rows = json.loads(path.read_text())
    rows[0]["about"] = "Use api_key=sk-abcdefghijklmnopqrstuvwxyz123456 for the parser"
    path.write_text(json.dumps(rows))
    assert "sk-abcdefghijklmnopqrstuvwxyz123456" not in board(capsys)


def test_a_failed_worktree_list_keeps_the_helpers_as_unknown(team, capsys, monkeypatch):
    """With no list, the project names no other checkout. An unlisted folder is unknown work."""
    from cairnkit import paths

    run_git = paths.run_git
    monkeypatch.setattr(
        paths, "run_git", lambda cwd, *a, **kw: None if "worktree" in a else run_git(cwd, *a, **kw)
    )
    text = board(capsys)
    done = "\n".join(section(text, "Done"))
    assert '"Build the loader"' in done and '"Build the docs"' in done
    assert "work unknown: its folder is not a listed checkout" in done
    assert "Done: none" not in text
    doing = "\n".join(section(text, "In progress"))
    assert '"Build the parser"' in doing and "no checkout of this project" not in doing
    assert "work unknown: its folder is not a listed checkout" in doing
    assert "3 checkout(s) or helper(s) not read" in text
    data = json.loads(board(capsys, "--json"))
    assert data["complete"] is False
    helper_rows = [row for row in data["rows"] if row["holder"] == "helper"]
    assert len(helper_rows) == 3
    for row in helper_rows:
        assert row["work_known"] is False and row["commits"] is None and row["files"] is None


@pytest.mark.alone
def test_a_slow_worktree_list_keeps_the_helpers_and_ends_in_time(
    team, capsys, monkeypatch, tmp_path
):
    real = git(team["parser"], "--exec-path").strip() + "/git"
    slow = tmp_path / "slowbin"
    slow.mkdir()
    (slow / "git").write_text(
        '#!/bin/sh\ncase "$1" in worktree) sleep 20;; esac\nexec "' + real + '" "$@"\n'
    )
    (slow / "git").chmod(0o755)
    monkeypatch.setenv("PATH", f"{slow}{os.pathsep}{os.environ['PATH']}")
    begun = time.monotonic()
    data = json.loads(board(capsys, "--json"))
    assert time.monotonic() - begun < 10
    assert data["complete"] is False
    done = [row for row in data["rows"] if row["group"] == "done"]
    assert {row["title"] for row in done} == {"Build the loader", "Build the docs"}
    text = board(capsys)
    assert "Git did not answer in time while it found the checkouts" in text
    assert "Done: none" not in text


def test_an_ended_helper_with_no_base_shows_its_commits(team, mem, capsys):
    path = mem / ".sessions" / "helpers" / "open.json"
    rows = json.loads(path.read_text())
    rows[1]["base"] = None
    path.write_text(json.dumps(rows))
    done = "\n".join(section(board(capsys), "Done"))
    assert '"Build the loader"' in done and "1 commit(s) not landed" in done


@pytest.mark.parametrize(
    "bad", [{"kind": None}, {"started_at": "yesterday"}, {"checkout": "/tmp/a\0b"}, {"told": 3}]
)
def test_a_record_with_a_wrong_type_is_skipped(team, mem, capsys, bad):
    path = mem / ".sessions" / "helpers" / "open.json"
    rows = json.loads(path.read_text())
    rows.append({**helper_row("broken", "9z9z9z9z", team["docs"], "HEAD"), **bad})
    path.write_text(json.dumps(rows))
    text = board(capsys)
    assert '"Build the parser"' in text and "broken" not in text
    load = board_load(capsys)
    assert "## Live work" in load and '"Build the parser"' in load and "broken" not in load


def board_load(capsys):
    capsys.readouterr()
    assert main(["load"]) == 0
    return capsys.readouterr().out


def test_an_id_with_terminal_codes_is_cleaned(team, mem, capsys):
    path = mem / ".sessions" / "helpers" / "open.json"
    rows = json.loads(path.read_text())
    rows[0]["agent"] = "\x1b[2J\nX"
    path.write_text(json.dumps(rows))
    text = board(capsys)
    assert "\x1b" not in text and "\nX" not in text
    [row] = [
        r for r in json.loads(board(capsys, "--json"))["rows"] if r["title"].endswith("parser")
    ]
    assert row["agent"] == "X"


def test_a_long_title_and_a_long_queue_line_are_cut(team, mem, capsys):
    path = mem / ".sessions" / "helpers" / "open.json"
    rows = json.loads(path.read_text())
    rows[0]["about"] = "x" * 500
    path.write_text(json.dumps(rows))
    (mem / "notes" / "status.md").write_text("- " + "y" * 500 + "\n")
    data = json.loads(board(capsys, "--json"))
    titles = [row["title"] for row in data["rows"] if row["title"][:1] in "xy" and row["title"]]
    assert len(titles) == 2
    assert all(len(title) == board_module.MAX_CHARS and title.endswith("...") for title in titles)


def test_a_nul_in_a_live_marker_is_skipped(team, mem, capsys):
    (mem / ".sessions" / "live" / "1111111111111111-2222222222222222").write_text("/tmp/a\0b")
    text = board(capsys)
    assert '"Build the parser"' in text and "at work 1m ago" in text


def test_an_empty_agent_is_refused(team, capsys):
    assert main(["board", "--agent", ""]) == 1
    assert "--agent needs a value" in capsys.readouterr().err


def test_only_lead_matches_a_session(team, mem, capsys):
    data = json.loads(board(capsys, "--json"))
    [session] = [row for row in data["rows"] if row["holder"] == "session"]
    text = board(capsys, "--agent", session["agent"][:4])
    assert "session " not in text and "in this checkout, branch main" not in text


def test_more_helpers_than_it_reads_say_the_board_is_incomplete(team, mem, capsys):
    """Each record past MAX_HELPER_READS costs no git, and the board says that it can miss work."""
    path = mem / ".sessions" / "helpers" / "open.json"
    rows = json.loads(path.read_text())
    extra = board_module.MAX_HELPER_READS
    rows += [
        helper_row(f"extra{n}", f"e{n:09d}", team["docs"], "HEAD", ended=True) for n in range(extra)
    ]
    path.write_text(json.dumps(rows))
    text = board(capsys)
    assert "work unknown: more helpers than the board reads" in text
    assert "checkout(s) or helper(s) not read, so this board can miss work" in text
    assert "Done: none" not in text
    assert json.loads(board(capsys, "--json"))["complete"] is False


def test_the_board_runs_no_git_in_a_folder_that_is_no_listed_checkout(repo, mem, capsys, tmp_path):
    from test_helper_checkout_bound import planted_git, record

    marker = tmp_path / "MARKER"
    record(mem, planted_git(repo / "evil", marker), ended=True)
    text = board(capsys)
    assert '"a helper"' in text and "work unknown: its folder is not a listed checkout" in text
    assert not marker.exists()
