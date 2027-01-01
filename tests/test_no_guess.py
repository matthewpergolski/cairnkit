"""No note ends, and none is left out, when git gave no sure answer: a timeout or an error."""

from __future__ import annotations

import io
import re
import shutil
import subprocess

import pytest
from conftest import add_worktree, cut_git, git, make_fact, write_facts
from test_kept_answers import land, note, statuses, work
from test_tidy_cut import LATE, trunk  # noqa: F401

from cairnkit import paths
from cairnkit.cli import main
from cairnkit.tidy import Proposal

MAIN_LINE = "refs/remotes/origin/HEAD"  # with no answer, main reads as the main line
NOT_SURE = "Git gave no sure answer."
MISSING = "Git is not on PATH"

both = pytest.mark.parametrize("code", [None, 128, -9], ids=["timeout", "error", "killed"])


def run(capsys, *args, code=0):
    capsys.readouterr()
    assert main([*args]) == code
    done = capsys.readouterr()
    return done.out + done.err


def proposals(out):
    return re.findall(r"^- (p-\w+)", out, re.M)


def ended():
    return {fact_id: status for fact_id, status in statuses().items() if status != "active"}


def pinned(number, branch):
    return {**note(number, branch), "pinned": True}


@both
def test_tidy_proposes_and_applies_no_end_on_a_guess(trunk, capsys, monkeypatch, code):  # noqa: F811
    guess, sure = pinned(1, "topic1"), pinned(2, "finished")
    write_facts(trunk, [guess, sure])

    def end_of(row, branch):
        reason = f"short-term fact ended when branch {branch} was merged or deleted"
        change = {"id": row["id"], "status": "expired", "reason": reason}
        return Proposal("pinned-expired", "", [change]).id

    for args in (["tidy"], ["tidy", "--apply", end_of(guess, "topic1")]):
        with monkeypatch.context() as patch:
            cut = cut_git(patch, MAIN_LINE, code=code)
            out = run(capsys, *args, code=len(args) > 1)
            assert cut
        assert proposals(out) == [] and NOT_SURE in out
        assert ended() == {}
    out = run(capsys, "tidy")
    assert proposals(out) == [end_of(sure, "finished")] and NOT_SURE not in out
    run(capsys, "tidy", "--apply", *proposals(out))
    assert ended() == {sure["id"]: "expired"}


@both
def test_a_note_that_can_be_over_replaces_no_other_note(trunk, capsys, monkeypatch, code):  # noqa: F811
    """The newer note is over, so the older one is the only one that holds."""
    holds = make_fact("f-20261001-0001", "The same words.")
    over = {**note(2, "finished"), "text": holds["text"]}
    over["learned_at"] = "2026-10-02T12:00:00+00:00"
    write_facts(trunk, [holds, over])
    with monkeypatch.context() as patch:
        cut = cut_git(patch, MAIN_LINE, code=code)
        assert proposals(run(capsys, "tidy")) == []
        assert cut
    assert proposals(run(capsys, "tidy")) == []


@both
def test_work_that_landed_beside_the_main_line_is_no_proposal(trunk, capsys, monkeypatch, code):  # noqa: F811
    yes = make_fact("f-20261001-0001", "Approved the change of it.", kind="decision")
    yes |= {"files": ["topic1.txt"], "learned_at": "2020-01-01T12:00:00+00:00"}
    write_facts(trunk, [yes])
    with monkeypatch.context() as patch:
        cut = cut_git(patch, MAIN_LINE, code=code)
        out = run(capsys, "tidy")
        assert cut and proposals(out) == [] and NOT_SURE in out
    assert proposals(run(capsys, "tidy")) == []


TOP, TIPS = "rev-parse --show-toplevel", "for-each-ref --format=%(objectname) %(refname)"


# After a timeout of TOP the files of Git name the folder, so nothing is missing then.
@pytest.mark.parametrize(
    ("words", "code"),
    [(w, c) for w in (TOP, TIPS, "--name-status") for c in (None, 128, -9) if c or w != TOP],
)
def test_tidy_says_when_it_cannot_read_what_landed(repo, mem, capsys, monkeypatch, words, code):
    work(repo, "topic")
    land(repo, "topic")
    yes = make_fact("f-20261001-0001", "Approved the change of it.", kind="decision")
    yes |= {"files": ["topic.txt"], "learned_at": "2020-01-01T12:00:00+00:00"}
    write_facts(mem, [yes])
    with monkeypatch.context() as patch:
        cut = cut_git(patch, words, code=code)
        out = run(capsys, "tidy")
        assert cut and proposals(out) == [] and "This list can miss a proposal." in out
    assert len(proposals(run(capsys, "tidy"))) == 1


@both
def test_an_export_keeps_a_note_that_can_be_over_and_says_so(
    trunk,  # noqa: F811
    tmp_path,
    capsys,
    monkeypatch,
    code,
):
    holds, over = note(1, "topic1"), note(2, "finished")
    write_facts(trunk, [holds, over])
    file = tmp_path / "out.md"
    for args in ([], ["--output", str(file)]):
        with monkeypatch.context() as patch:
            cut = cut_git(patch, MAIN_LINE, code=code)
            out = run(capsys, "export", *args)
            assert cut
        text = file.read_text() if args else out
        assert holds["text"] in text and over["text"] in text
        for words in (out, text):
            assert NOT_SURE in words and "can be over: 2 short-term notes." in words
    out = run(capsys, "export")
    assert holds["text"] in out and over["text"] not in out and NOT_SURE not in out


@both
def test_equal_notes_wait_for_a_sure_answer_about_the_branch(repo, mem, capsys, monkeypatch, code):
    """Both are over. A guess that the branch is open would end one as a repeat of the other."""
    work(repo, "finished")
    land(repo, "finished")
    older, newer = note(1, "finished"), note(2, "finished")
    newer |= {"text": older["text"], "learned_at": "2026-10-02T12:00:00+00:00"}
    write_facts(mem, [older, newer])
    with monkeypatch.context() as patch:
        cut = cut_git(patch, "merge-base", "--is-ancestor", times=99, code=code)
        assert "2 note(s) were not checked." in run(capsys, "tidy", "--auto")
        assert cut
    assert ended() == {}
    run(capsys, "tidy", "--auto")
    assert ended() == {older["id"]: "expired", newer["id"]: "expired"}


def test_a_branch_that_always_fails_does_not_stop_the_others(repo, mem, capsys, monkeypatch):
    broken = work(repo, "broken")
    work(repo, "finished")
    land(repo, "finished")
    write_facts(mem, [note(1, "broken"), pinned(2, "finished"), note(LATE, "finished")])
    cut_git(monkeypatch, "merge-base", "--is-ancestor", broken, times=99, code=128)
    assert len(proposals(run(capsys, "tidy"))) == 1
    assert "1 note(s) were not checked." in run(capsys, "tidy", "--auto")
    assert ended() == {LATE: "expired"}


@both
def test_a_note_that_can_be_over_does_not_stand_in_for_a_new_one(
    trunk,  # noqa: F811
    capsys,
    monkeypatch,
    code,
):
    old = pinned(1, "finished")
    write_facts(trunk, [old])
    args = ("add", old["text"], "--until-merged", "topic1", "--basis", "seen")
    with monkeypatch.context() as patch:
        cut = cut_git(patch, MAIN_LINE, code=code)
        assert "Nothing written" not in run(capsys, *args)
        assert cut
    assert len(statuses()) == 2


def plain_folder(repo):
    shutil.rmtree(repo / ".git")


def no_commit(repo):
    shutil.rmtree(repo / ".git")
    git(repo, "init", "-q", "-b", "main")


def shallow(repo):
    """A later fetch can bring the history that is not here. Until then, git says "no"."""
    (repo / ".git/shallow").write_text(git(repo, "rev-parse", "main"))


def no_reflog(repo):
    shutil.rmtree(repo / ".git/logs")


def old_git(repo, monkeypatch):
    """Before 2.38, `merge-tree` takes three trees. With another count it prints its usage."""
    real = subprocess.run

    def run(argv, *args, **kwargs):
        if argv[:2] == ["git", "merge-tree"]:
            return subprocess.CompletedProcess(argv, 128 if len(argv) == 5 else 129, "", "")
        return real(argv, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", run)


PLACES = {
    "normal": lambda repo: None,
    "plain folder": plain_folder,
    "no commit": no_commit,
    "no main line": lambda repo: git(repo, "branch", "-m", "main", "base"),
    "shallow": shallow,
    "no reflog": no_reflog,
    "old git": old_git,
}


@pytest.mark.parametrize("place", PLACES)
def test_an_ordinary_no_of_git_is_an_answer(repo, mem, capsys, monkeypatch, place):
    other = add_worktree(repo, "side")
    for name in ("open", "finished", "changed"):
        work(repo, name)
    land(repo, "finished")
    land(repo, "changed", squash=True)
    gone = make_fact("f-20261001-00aa", "No file.", scope="short", source="file:nowhere.md")
    far = note(5, "elsewhere", "1" * 40)  # the commit of another clone
    write_facts(mem, [note(1, "open"), note(2, "changed"), far, gone, note(LATE, "finished")])
    make = PLACES[place]
    make(repo, monkeypatch) if make is old_git else make(repo)
    for folder in [repo, other] if place not in ("plain folder", "no commit") else [repo]:
        monkeypatch.chdir(folder)
        for args in (["tidy"], ["export"], ["tidy", "--auto", "--dry-run"]):
            out = run(capsys, *args)
            assert NOT_SURE not in out and "not checked" not in out, args
    run(capsys, "tidy", "--auto")
    assert gone["id"] in ended()


@pytest.mark.parametrize("where", [".", ".bare"])
def test_a_folder_with_no_work_tree_is_an_answer_too(repo, tmp_path, where):
    """In the layout `proj/.bare`, git names no work tree, and the list of checkouts is not cut."""
    proj = tmp_path / "layout"
    proj.mkdir()
    git(tmp_path, "clone", "-q", "--bare", str(repo), str(proj / ".bare"))
    (proj / ".git").write_text("gitdir: ./.bare\n")
    assert paths.find_project(proj / where).unlisted is False


@pytest.mark.parametrize(
    "args",
    [
        ["tidy"],
        ["tidy", "--apply", "p-000000"],
        ["tidy", "--auto"],
        ["export"],
        ["board"],
        ["load"],
        ["add", "A new short note.", "--short", "--basis", "seen"],
        ["hook", "session-start", "--agent", "claude"],
    ],
    ids=lambda args: " ".join(args[:2]),
)
def test_without_the_git_program_each_command_asks_for_git(
    trunk,  # noqa: F811
    tmp_path,
    capsys,
    monkeypatch,
    args,
):
    write_facts(trunk, [note(1, "topic1"), note(LATE, "finished")])
    monkeypatch.setenv("PATH", str(tmp_path / "no programs"))
    monkeypatch.setattr("sys.stdin", io.StringIO("{}"))
    out = run(capsys, *args, code="--apply" in args)
    assert MISSING in out and "Install Git" in out
    for words in ("did not answer", "no sure answer", "when git answers", "no end event"):
        assert words not in out
    assert ended() == {}
