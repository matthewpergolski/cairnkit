"""The reserved places of a load go to the notes that fit the branch.

Five places went to the newest statements of a person, whatever the work was. Now the notes that
match the words of the branch name come first there. When the name says nothing, the newest
statements keep the places, and a statement of the last two days never loses them all.
"""

from __future__ import annotations

import pytest
from conftest import git, make_fact, write_facts

from cairnkit.cli import main
from cairnkit.load import changed_paths

NOW = "2026-11-20T12:00:00+00:00"
TRAP = "f-20261001-aaaa"
TRAP_TEXT = "The Grok hooks run twice when both hook files hold them."
PADDING = "the deploy keeps its queue drained before a restart so that no job is lost at all"


def said(number: int, day: str) -> dict:
    return make_fact(
        f"f-20261110-{number:04x}",
        f"Owner sentence {number}.",
        basis="told",
        learned_at=f"{day}T12:00:00+00:00",
    )


def busy(said_on: str) -> list[dict]:
    """40 notes, newer than the trap; five newer sentences of the owner; one old trap. An older
    trap holds the place of their area."""
    notes = [
        make_fact(
            f"f-20261105-{n:04x}",
            f"Note {n}: {PADDING}.",
            learned_at="2026-11-05T12:00:00+00:00",
        )
        for n in range(40)
    ]
    trap = make_fact(TRAP, TRAP_TEXT, kind="trap", learned_at="2026-08-01T12:00:00+00:00")
    first = make_fact("f-20260701-aaaa", "Never restart by hand.", kind="trap")
    first["learned_at"] = "2026-07-01T12:00:00+00:00"
    return [*notes, first, trap, *(said(n, said_on) for n in range(5))]


def load(capsys, *args: str) -> str:
    capsys.readouterr()
    assert main(["load", "--budget", "70", *args]) == 0
    return capsys.readouterr().out


def sentences(text: str) -> int:
    return sum(f"Owner sentence {n}." in text for n in range(5))


@pytest.fixture
def old_sentences(mem, monkeypatch):
    monkeypatch.setenv("MEMORY_NOW", NOW)
    write_facts(mem, busy("2026-11-10"))


def test_a_note_that_matches_the_branch_name_loads(old_sentences, repo, capsys):
    git(repo, "checkout", "-q", "-b", "fix/grok-hooks")
    assert TRAP_TEXT in load(capsys)


@pytest.mark.parametrize(
    "branch",
    [
        "main",
        "dev",
        "worktree-agent-a94fe09f91b4ea340",
        "grok/a94fe09f91b4ea340",  # a name before the slash is a person or a kind of work
        "fix/zebra-crossing",  # no note matches
    ],
)
def test_a_name_that_says_nothing_keeps_the_newest_statements(old_sentences, repo, capsys, branch):
    if branch != "main":
        git(repo, "checkout", "-q", "-b", branch)
    text = load(capsys)
    assert sentences(text) == 5
    assert TRAP_TEXT not in text


def test_a_detached_head_keeps_the_newest_statements(old_sentences, repo, capsys):
    git(repo, "checkout", "-q", "--detach")
    assert sentences(load(capsys)) == 5


def test_an_unusual_main_line_says_nothing(old_sentences, repo, capsys):
    """A default branch with a telling name is still the main line."""
    git(repo, "branch", "-m", "main", "grok-hooks")
    git(repo, "update-ref", "refs/remotes/origin/grok-hooks", "HEAD")
    git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/grok-hooks")
    text = load(capsys)
    assert sentences(text) == 5
    assert TRAP_TEXT not in text


@pytest.mark.parametrize(("said_on", "kept"), [("2026-11-19", 2), ("2026-11-10", 0)])
def test_what_the_owner_just_said_keeps_two_places(mem, repo, capsys, monkeypatch, said_on, kept):
    """Ten notes match the branch and would take all five places."""
    monkeypatch.setenv("MEMORY_NOW", NOW)
    matches = [
        make_fact(f"f-20261101-{n:04x}", f"Grok hooks, part {n}.", learned_at=NOW)
        for n in range(10)
    ]
    write_facts(mem, [*busy(said_on), *matches])
    git(repo, "checkout", "-q", "-b", "fix/grok-hooks")
    text = load(capsys, "--budget", "40")
    assert sentences(text) == kept
    assert "Grok hooks, part" in text
    if kept:
        assert "Owner sentence 4." in text and "Owner sentence 3." in text


def reasons(text: str) -> dict[str, str]:
    rows = [line for line in text.splitlines() if "] total " in line]
    return {row[3:18]: row.rsplit("): ", 1)[1] for row in rows}


def test_explain_says_why_each_note_has_its_place(old_sentences, repo, capsys):
    git(repo, "checkout", "-q", "-b", "fix/grok-hooks")
    why = reasons(load(capsys, "--explain"))
    assert why[TRAP] == "shown, matches the branch name (grok, hooks)"
    assert why["f-20261110-0004"] == "shown, one of the newest statements of a person"
    # One note matches, so four places stay with the newest statements.
    assert list(why.values()).count("shown, one of the newest statements of a person") == 4


def test_explain_names_the_place_of_an_area_and_the_rank(mem, repo, capsys, monkeypatch):
    monkeypatch.setenv("MEMORY_NOW", NOW)
    old = make_fact("f-20260801-0001", "An old note.", learned_at="2026-08-01T12:00:00+00:00")
    new = make_fact("f-20261101-0001", "A new note.", learned_at="2026-11-01T12:00:00+00:00")
    write_facts(mem, [old, new])
    why = reasons(load(capsys, "--explain"))
    assert why["f-20260801-0001"] == "shown, holds the place of its area"
    assert why["f-20261101-0001"] == "shown, by its total"


def commit(repo, name: str) -> None:
    (repo / name).write_text("x\n")
    git(repo, "add", name)
    git(repo, "commit", "-q", "-m", name)


def test_an_old_local_main_adds_no_changed_files(repo):
    """Nobody pulls `main` here: work starts from the copy of origin, which moved on."""
    git(repo, "checkout", "-q", "--detach")
    commit(repo, "landed.py")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(repo, "checkout", "-q", "-b", "topic")
    assert changed_paths(repo, "topic") == []
    commit(repo, "mine.py")
    (repo / "README.md").write_text("changed\n")
    assert changed_paths(repo, "topic") == ["README.md", "mine.py"]


def test_work_that_starts_on_dev_counts_only_its_own_files(repo):
    """`dev` holds work that `main` does not have yet, and that is not the work of the branch."""
    git(repo, "checkout", "-q", "-b", "dev")
    commit(repo, "next release.py")
    assert changed_paths(repo, "dev") == []
    git(repo, "checkout", "-q", "-b", "topic")
    assert changed_paths(repo, "topic") == []
    commit(repo, "mine.py")
    assert changed_paths(repo, "topic") == ["mine.py"]


def test_a_shallow_clone_does_not_count_each_file(repo, tmp_path):
    """Its oldest commit has no parent there, so Git would name each file as new."""
    git(repo, "checkout", "-q", "-b", "topic")
    commit(repo, "mine.py")
    git(repo, "checkout", "-q", "main")
    commit(repo, "landed.py")
    clone = tmp_path / "shallow"
    source = f"file://{repo}"
    git(repo, "clone", "-q", "--depth", "1", "--no-single-branch", source, str(clone))
    git(clone, "checkout", "-q", "topic")
    assert changed_paths(clone, "topic") == []
