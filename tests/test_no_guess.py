"""No note ends, and none is left out, when git gave no sure answer: a timeout or an error."""

from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
import sys

import pytest
from conftest import add_worktree, cut_git, git, make_fact, write_facts
from test_kept_answers import land, note, start, statuses, work
from test_tidy_cut import LATE, trunk  # noqa: F401

from cairnkit import autotidy, paths, store
from cairnkit.cli import main
from cairnkit.clock import now, stamp
from cairnkit.store import WRITE_LOCK
from cairnkit.tidy import Proposal

PICTURE = "for-each-ref --format=%(refname)"  # the branches, their commits and the main line
NOT_SURE = "Git gave no sure answer."
MISSING = "Git is not on PATH"
AUTO = ["tidy", "--auto"]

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
            cut = cut_git(patch, PICTURE, code=code)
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
        cut = cut_git(patch, PICTURE, code=code)
        assert proposals(run(capsys, "tidy")) == []
        assert cut
    assert proposals(run(capsys, "tidy")) == []


@both
def test_work_that_landed_beside_the_main_line_is_no_proposal(trunk, capsys, monkeypatch, code):  # noqa: F811
    yes = make_fact("f-20261001-0001", "Approved the change of it.", kind="decision")
    yes |= {"files": ["topic1.txt"], "learned_at": "2020-01-01T12:00:00+00:00"}
    write_facts(trunk, [yes])
    with monkeypatch.context() as patch:
        cut = cut_git(patch, PICTURE, code=code)
        out = run(capsys, "tidy")
        assert cut and proposals(out) == [] and NOT_SURE in out
    assert proposals(run(capsys, "tidy")) == []


TOP = "rev-parse --show-toplevel"


# After a timeout of TOP the files of Git name the folder, so nothing is missing then.
@pytest.mark.parametrize(
    ("words", "code"),
    [(w, c) for w in (TOP, PICTURE, "--name-status") for c in (None, 128, -9) if c or w != TOP],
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
            cut = cut_git(patch, PICTURE, code=code)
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
        cut = cut_git(patch, "merge-base", times=99, code=code)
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
    cut_git(monkeypatch, "merge-base", broken, times=99, code=128)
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
        cut = cut_git(patch, PICTURE, times=9, code=code)
        out = run(capsys, *args)
        assert cut and "Nothing written" not in out and f"{old['id']} has the same words" in out
    assert len(statuses()) == 2


# Each of these codes is no answer to a question that always has an answer with text.
no_text = pytest.mark.parametrize("code", [1, 129, 0], ids=lambda code: f"exit {code}")


@no_text
def test_a_branch_in_a_checkout_is_live_when_git_does_not_list_it(
    repo, mem, capsys, monkeypatch, code
):
    """The branch landed, and a checkout still has it. Without the list, it reads as done."""
    work(repo, "finished")
    land(repo, "finished")
    git(repo, "worktree", "add", "-q", str(repo.parent / "side"), "finished")
    write_facts(mem, [note(1, "finished")])
    with monkeypatch.context() as patch:
        cut = cut_git(patch, "worktree list", after=1, code=code)
        assert "1 note(s) were not checked." in run(capsys, *AUTO)
        assert cut
    assert ended() == {}


def test_a_list_of_branches_with_no_branch_is_no_answer(repo, mem, capsys, monkeypatch):
    """A new branch starts at a commit of the main line. A missing branch there reads as landed."""
    git(repo, "branch", "fresh")
    write_facts(mem, [note(1, "fresh", git(repo, "rev-parse", "fresh").strip())])
    with monkeypatch.context() as patch:
        cut = cut_git(patch, PICTURE, code=0)
        assert "1 note(s) were not checked." in run(capsys, *AUTO)
        assert cut
    assert ended() == {}


def in_turn(capsys, monkeypatch, *words, code):
    """What the automatic tidy would do when the first call with `words` ends with `code`, then
    when the second one does, and so on. The last item is for a run where each call is right."""
    plans, cut = [], True
    while cut:
        with monkeypatch.context() as patch:
            cut = cut_git(patch, *words, after=len(plans), code=code)
            out = run(capsys, *AUTO, "--dry-run")
        plans.append(re.findall(r"^- f-\S+ \[(.+?)\]", out, re.M))
    return plans


def equal_notes(branch):
    """The older one is no repeat to settle while nobody knows if the branch is over."""
    older, newer = note(1, branch), {**note(2, branch), "learned_at": "2026-10-02T12:00:00+00:00"}
    return [older, {**newer, "text": older["text"]}]


@pytest.mark.parametrize("words", [PICTURE, "merge-base"])
def test_an_answer_with_no_text_ends_no_note_on_a_guess(repo, mem, capsys, monkeypatch, words):
    work(repo, "open")
    work(repo, "finished")
    land(repo, "finished")
    write_facts(mem, [*equal_notes("finished"), note(3, "open")])
    *plans, right = in_turn(capsys, monkeypatch, words, code=0)
    assert right == ["ended", "ended"]
    assert [] in plans and all(plan in ([], right) for plan in plans), plans


@pytest.mark.parametrize("args", [["tidy"], AUTO, ["export"], ["load"]], ids=" ".join)
def test_a_command_reads_the_branches_once_for_all_notes(
    repo, mem, tmp_path, capsys, monkeypatch, args
):
    """Nothing that this picture holds is asked again: the main line, a branch or its commit."""
    for number in range(3):
        work(repo, f"topic{number}")
    land(repo, "topic0")
    write_facts(mem, [note(number, f"topic{number}") for number in range(3)])
    with monkeypatch.context() as patch:
        calls = [" ".join(call[1:]) for call in git_calls(patch, lambda: run(capsys, *args))]
    checks = args == AUTO  # it ends a note, and looks once more before it writes
    assert len([call for call in calls if call.startswith("for-each-ref")]) == 1 + checks, calls
    again = ("rev-parse refs/", "rev-parse --verify --quiet refs/", "merge-base --is-ancestor")
    assert not [call for call in calls if call.startswith(again)], calls
    assert len([call for call in calls if call.startswith("worktree list")]) <= 2 + checks, calls


def git_calls(monkeypatch, step):
    real, calls = subprocess.run, []

    def counted(argv, *args, **kwargs):
        if argv[0] == "git":
            calls.append(argv)
        return real(argv, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", counted)
    step()
    return calls


def while_it_waits(monkeypatch, name, change):
    """Another agent does `change` while this command waits for the lock `name`."""
    real, left = store.locked, [change]

    def waited(path, *args, **kwargs):
        if path.name == name and left:
            left.pop()()
        return real(path, *args, **kwargs)

    for module in (autotidy, store):
        monkeypatch.setattr(module, "locked", waited)
    return left


def goes_on(repo, branch):
    """The branch gets new work that did not land, and no checkout has it at the end."""

    def change():
        git(repo, "switch", "-q", branch)
        git(repo, "commit", "-q", "--allow-empty", "-m", "new work")
        git(repo, "switch", "-q", "main")

    return change


@pytest.mark.parametrize("name", [autotidy.LOCK_NAME, WRITE_LOCK])
@pytest.mark.parametrize("args", [AUTO, ["tidy", "--apply"]], ids=" ".join)
def test_a_branch_that_goes_on_while_a_tidy_waits_keeps_its_note(
    repo, mem, capsys, monkeypatch, args, name
):
    for branch in ("first", "second"):
        work(repo, branch)
        land(repo, branch)
    tips = [git(repo, "rev-parse", branch).strip() for branch in ("first", "second")]
    if name == autotidy.LOCK_NAME:  # then the tidy records the commit of each branch too
        tips = [None, None]
    rows = [note(1, "first", tips[0]), note(2, "second", tips[1])]
    if args != AUTO:
        name = WRITE_LOCK
        rows = [{**row, "pinned": True} for row in rows]
    write_facts(mem, rows)
    more = [] if args == AUTO else proposals(run(capsys, "tidy"))
    with monkeypatch.context() as patch:
        left = while_it_waits(patch, name, goes_on(repo, "first"))
        run(capsys, *args, *more, code=args != AUTO)
        assert not left
    # With --apply, all named proposals hold or nothing is written.
    assert ended() == ({"f-20261001-0002": "expired"} if args == AUTO else {})


@pytest.mark.parametrize("change", ["checkout", "note", "file"])
def test_a_tidy_ends_no_note_that_changed_while_it_waited(repo, mem, capsys, monkeypatch, change):
    work(repo, "finished")
    land(repo, "finished")
    row = note(1, "finished", git(repo, "rev-parse", "finished").strip())
    if change == "file":
        row = {**note(1, "main"), "source": "file:only-side.md"}
    write_facts(mem, [row])
    side = repo.parent / "side"

    def other():
        if change == "note":
            args = [row["id"], "--status", "active", "--reason", "It still holds."]
            subprocess.run(
                [sys.executable, "-P", "-m", "cairnkit", "change", *args],
                cwd=repo,
                check=True,
                capture_output=True,
            )
        else:
            git(
                repo,
                "worktree",
                "add",
                "-q",
                str(side),
                *(["finished"] if change != "file" else []),
            )
            (side / "only-side.md").write_text("x\n")

    with monkeypatch.context() as patch:
        left = while_it_waits(patch, WRITE_LOCK, other)
        out = run(capsys, *AUTO)
        assert not left and "Retired" not in out and "1 note(s) stay for now" in out
    assert ended() == {}


def test_a_start_loads_a_note_whose_branch_was_checked_out_while_it_waited(
    repo, mem, capsys, monkeypatch
):
    """No branch moved. Only the checkout is new, and the load must not use the older answer."""
    (mem / "config.toml").write_text('auto_tidy = "on"\n')
    work(repo, "topic")
    land(repo, "topic")
    row = note(1, "topic", git(repo, "rev-parse", "topic").strip())
    write_facts(mem, [row])
    with monkeypatch.context() as patch:
        left = while_it_waits(patch, WRITE_LOCK, lambda: git(repo, "switch", "-q", "topic"))
        out = start(patch, capsys)
        assert not left and ended() == {}
    assert row["text"] in out


@pytest.mark.parametrize("gone", ["deleted", "renamed", "at origin"])
def test_work_on_another_branch_does_not_keep_a_note_whose_branch_is_gone(
    repo, mem, capsys, monkeypatch, gone
):
    tip = work(repo, "topic")
    land(repo, "topic")
    if gone == "renamed":
        git(repo, "branch", "-m", "topic", "later")
    else:
        git(repo, "branch", "-D", "topic")
    if gone == "at origin":
        git(repo, "update-ref", "refs/remotes/origin/topic", tip)
    git(repo, "branch", "busy")
    write_facts(mem, [note(1, "topic", tip)])
    with monkeypatch.context() as patch:
        left = while_it_waits(patch, WRITE_LOCK, goes_on(repo, "busy"))
        run(capsys, *AUTO)
        assert not left
    assert ended() == {"f-20261001-0001": "expired"}


@pytest.mark.parametrize("change", ["copy", "new name", "main line", "made again"])
def test_a_note_whose_branch_is_gone_stays_when_its_evidence_changed(
    repo, mem, capsys, monkeypatch, change
):
    tip = work(repo, "topic")
    land(repo, "topic")
    if change == "new name":
        git(repo, "branch", "-m", "topic", "later")
    else:
        git(repo, "branch", "-D", "topic")
    write_facts(mem, [note(1, "topic", tip)])

    def other():
        if change == "main line":
            git(repo, "reset", "-q", "--hard", "HEAD~1")
        else:
            git(repo, "commit", "-q", "--allow-empty", "-m", "new work")
            name = {"copy": "remotes/origin/topic", "new name": "heads/later"}
            git(repo, "update-ref", f"refs/{name.get(change, 'heads/topic')}", "HEAD")
            git(repo, "reset", "-q", "--hard", "HEAD~1")

    with monkeypatch.context() as patch:
        left = while_it_waits(patch, WRITE_LOCK, other)
        assert "1 note(s) stay for now" in run(capsys, *AUTO)
        assert not left
    assert ended() == {}


def test_a_new_note_does_not_settle_an_equal_one_whose_branch_changed(
    repo, mem, capsys, monkeypatch
):
    work(repo, "topic")
    old = {**note(1, "topic"), "pinned": True}
    write_facts(mem, [old])
    args = ("add", old["text"], "--until-merged", "topic", "--basis", "seen")
    with monkeypatch.context() as patch:
        left = while_it_waits(patch, WRITE_LOCK, lambda: land(repo, "topic"))
        out = run(capsys, *args)
        assert not left and "Nothing written" not in out
    assert len(statuses()) == 2


def test_a_list_of_branches_that_is_cut_off_is_no_answer(repo, mem, capsys, monkeypatch):
    work(repo, "finished")
    land(repo, "finished")
    write_facts(mem, [note(1, "finished")])
    real = subprocess.run

    def cut_off(argv, *args, **kwargs):
        done = real(argv, *args, **kwargs)
        if " ".join(argv[1:]).startswith(PICTURE):
            done.stdout = done.stdout[:-9]
        return done

    with monkeypatch.context() as patch:
        patch.setattr(subprocess, "run", cut_off)
        assert "1 note(s) were not checked." in run(capsys, *AUTO)
    assert ended() == {}


def test_main_counts_before_master_in_each_answer(repo, mem, capsys, monkeypatch):
    """Git lists main. So no other answer about main can make master the main line."""
    git(repo, "branch", "master")
    work(repo, "topic")
    git(repo, "switch", "-q", "master")
    land(repo, "topic")
    git(repo, "switch", "-q", "main")
    write_facts(mem, [note(1, "topic")])
    assert not any(in_turn(capsys, monkeypatch, "refs/heads/main", code=1))


def test_a_branch_with_a_strange_name_stops_no_tidy(repo, mem, capsys):
    """Git ends a line with LF only. Python also splits at U+2028, which a name can have."""
    work(repo, "finished")
    land(repo, "finished")
    git(repo, "update-ref", "refs/remotes/far/a\u2028b", "main")
    git(repo, "worktree", "add", "-q", "-b", "c\u2028d", str(repo.parent / "side"))
    assert "c\u2028d" in paths._checkouts(repo).branches
    write_facts(mem, [note(1, "finished")])
    assert NOT_SURE not in run(capsys, *AUTO)
    assert ended() == {"f-20261001-0001": "expired"}


def test_a_decision_stays_while_its_file_is_only_on_a_branch_in_a_folder_named_dev(
    repo, mem, capsys
):
    fact = make_fact("f-20261001-0001", "Use the one table.", kind="decision")
    end = {"type": "change", "id": fact["id"], "status": "promoted", "held_by": "table.md"}
    git(repo, "switch", "-qc", "dev/topic")
    (repo / "table.md").write_text("Use the one table.\n")
    git(repo, "add", "table.md")
    git(repo, "commit", "-qm", "the table")
    write_facts(mem, [fact, {**end, "at": stamp(now()), "writer": "main"}])
    assert fact["text"] in run(capsys, "load")
    git(repo, "branch", "-m", "dev")
    assert fact["text"] not in run(capsys, "load")


def test_a_main_line_that_is_gone_at_origin_still_counts(trunk, repo, capsys, monkeypatch):  # noqa: F811
    """A prune removes the branch and leaves origin/HEAD. Git then lists neither of them, so its
    name is one more question."""
    git(repo, "update-ref", "-d", "refs/remotes/origin/trunk")
    write_facts(trunk, [note(1, "topic1"), note(2, "finished")])
    with monkeypatch.context() as patch:
        cut = cut_git(patch, "refs/remotes/origin/HEAD", times=9, code=128)
        assert "2 note(s) were not checked." in run(capsys, *AUTO)
        assert cut
    assert ended() == {}
    assert NOT_SURE not in run(capsys, *AUTO)
    assert ended() == {"f-20261001-0002": "expired"}


def test_a_copied_commit_is_no_squash_when_git_lists_no_commits(repo, mem, capsys, monkeypatch):
    work(repo, "topic")
    (repo / "more.txt").write_text("more\n")
    git(repo, "add", "more.txt")
    git(repo, "commit", "-qm", "more")
    git(repo, "cherry-pick", "topic")
    write_facts(mem, [note(1, "topic")])
    plans = in_turn(capsys, monkeypatch, "log --format=%ae", code=0)
    assert len(plans) > 2 and not any(plans), plans


def test_a_branch_in_a_folder_named_dev_is_no_main_line(repo, mem, capsys):
    """Git lists dev/topic too when it is asked for dev."""
    git(repo, "switch", "-qc", "dev/topic")
    git(repo, "commit", "-q", "--allow-empty", "-m", "open work")
    git(repo, "switch", "-q", "main")
    write_facts(mem, [note(1, "dev/topic")])
    run(capsys, *AUTO)
    assert ended() == {}


@pytest.mark.parametrize("still", [None, "at origin", "made again"])
@pytest.mark.parametrize("code", [None, 128, 1, 129], ids=lambda code: f"exit {code}")
def test_a_load_says_when_a_note_can_belong_to_an_earlier_name(
    repo, mem, capsys, monkeypatch, code, still
):
    """The old name can still be there, at origin or as a new branch. That shows no answer."""
    git(repo, "branch", "other")
    git(repo, "switch", "-qc", "before")
    git(repo, "commit", "-q", "--allow-empty", "-m", "open work")
    git(repo, "branch", "-m", "after")
    if still:
        ref = "refs/remotes/origin/before" if still == "at origin" else "refs/heads/before"
        git(repo, "update-ref", ref, "after")
    mine, other = note(1, "before"), note(2, "other")
    write_facts(mem, [mine, other])
    with monkeypatch.context() as patch:
        cut = cut_git(patch, "reflog show", code=code)
        out = run(capsys, "load")
        assert cut and mine["text"] not in out and other["text"] not in out
        said = "2 fact(s) held back" if code is None else "2 short-term note(s) can belong"
        assert said in out
    out = run(capsys, "load")
    assert mine["text"] in out and "can belong" not in out


@pytest.mark.parametrize("code", [None, 128, 1, 129, 0], ids=lambda code: f"exit {code}")
def test_the_board_says_when_git_did_not_list_the_checkouts(repo, mem, capsys, monkeypatch, code):
    with monkeypatch.context() as patch:
        cut = cut_git(patch, "worktree list", code=code)
        assert "This board can miss work." in run(capsys, "board")
        assert cut
    assert "can miss work" not in run(capsys, "board")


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
        for args in (["tidy"], ["export"], [*AUTO, "--dry-run"], ["load"], ["board"]):
            out = run(capsys, *args)
            for words in (NOT_SURE, "not checked", "can miss work", "held back"):
                assert words not in out, args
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


def away(repo, side):
    """The worktree stays, and its repo is on a disk that is not there."""
    repo.rename(repo.with_name("away"))
    return side


def points_to_nothing(repo, side):
    (side / ".git").write_text("gitdir: /nowhere/at/all\n")
    return side


def empty_git_file(repo, side):
    (side / ".git").write_text("")
    return side


def submodule(repo, side):
    source = repo.parent / "source"
    source.mkdir()
    git(source, "init", "-q")
    git(source, "config", "user.name", "Test")
    git(source, "config", "user.email", "test@example.invalid")
    git(source, "commit", "-q", "--allow-empty", "-m", "first")
    git(repo, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(source), "part")
    (repo / "part/memory-bank").symlink_to((side / "memory-bank").resolve())
    (repo / ".git/modules").rename(repo / ".git/was")
    return repo / "part"


def no_head(repo, side):
    (repo / ".git/HEAD").unlink()
    return repo


def below_no_head(repo, side):
    (repo / "deep").mkdir()
    return no_head(repo, side) / "deep"


def unreadable(repo, side):
    (repo / ".git").chmod(0)
    return repo


def unreadable_from_the_worktree(repo, side):
    (repo / ".git").chmod(0)
    return side


def unreadable_git_file(repo, side):
    (side / ".git").chmod(0)
    return side


@pytest.fixture
def side(repo, mem):
    """A worktree beside the repo. Each of the two holds one file that the other has not."""
    side = repo.parent / "side"
    git(repo, "worktree", "add", "-q", "-b", "side", str(side))
    if not (side / "memory-bank").exists():
        (side / "memory-bank").symlink_to(mem)
    (repo / "only-main.md").write_text("x\n")
    (side / "only-side.md").write_text("x\n")
    yield side
    for path in (repo / ".git", side / ".git"):
        if path.exists():
            path.chmod(0o755)


@pytest.mark.parametrize(
    "harm",
    [
        away,
        points_to_nothing,
        empty_git_file,
        submodule,
        no_head,
        below_no_head,
        unreadable,
        unreadable_from_the_worktree,
        unreadable_git_file,
    ],
    ids=lambda harm: harm.__name__,
)
def test_a_repo_that_git_cannot_use_gives_no_sure_answer(
    repo, mem, side, capsys, monkeypatch, harm
):
    if "unreadable" in harm.__name__ and not getattr(os, "geteuid", lambda: 0)():
        pytest.skip("this user can read each file")
    work(repo, "finished")
    land(repo, "finished")
    files = [
        make_fact(f"f-20261001-00a{n}", f"About {name}.", scope="short", source=f"file:{name}")
        for n, name in enumerate(("only-main.md", "only-side.md"))
    ]
    dated = make_fact("f-20261001-00b0", "Dated.", scope="short")
    dated |= {"expires_at": "2026-10-02T00:00:00+00:00"}
    write_facts(mem, [*files, dated, note(LATE, "finished")])
    monkeypatch.chdir(harm(repo, side))
    assert "This list can miss a proposal." in run(capsys, "tidy")
    assert "can be over: 1 short-term note." in run(capsys, "export")
    run(capsys, "board")
    out = run(capsys, "tidy", "--auto")
    assert NOT_SURE in out and "were not checked." in out
    monkeypatch.setenv("MEMORY_DIR", str(mem))
    assert ended() == {dated["id"]: "expired"}


@both
def test_a_repo_that_only_git_dir_names_is_a_repo(
    trunk,  # noqa: F811
    repo,
    tmp_path,
    capsys,
    monkeypatch,
    code,
):
    (repo / ".git").rename(tmp_path / "elsewhere.git")
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "elsewhere.git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(repo))
    holds = note(1, "topic1")
    write_facts(trunk, [holds, note(LATE, "finished")])
    for args, words in ((["export"], "can be over: 2 short-term notes."), (AUTO, "not checked.")):
        with monkeypatch.context() as patch:
            cut = cut_git(patch, PICTURE, times=9, code=code)
            out = run(capsys, *args)
            assert cut and NOT_SURE in out and words in out
    assert holds["text"] in run(capsys, "export")
    assert ended() == {}
    run(capsys, *AUTO)
    assert ended() == {LATE: "expired"}


def test_a_folder_that_nobody_can_look_into_can_hold_a_repo(tmp_path):
    inside = tmp_path / "locked/inside"
    inside.mkdir(parents=True)
    assert not paths._git_above(inside)
    if not getattr(os, "geteuid", lambda: 0)():
        pytest.skip("this user can look into each folder")
    inside.parent.chmod(0)
    try:
        assert paths._git_above(inside)
    finally:
        inside.parent.chmod(0o755)


COMMANDS = [
    ["tidy"],
    ["tidy", "--apply", "p-000000"],
    ["tidy", "--auto"],
    ["export"],
    ["board"],
    ["load"],
    ["add", "A new short note.", "--short", "--basis", "seen"],
    ["hook", "session-start", "--agent", "claude"],
]
each_command = pytest.mark.parametrize("args", COMMANDS, ids=lambda args: " ".join(args[:2]))


@each_command
def test_with_no_repo_and_no_git_program_a_command_does_not_speak_of_git(
    repo, mem, tmp_path, capsys, monkeypatch, args
):
    plain_folder(repo)
    write_facts(mem, [note(1, "topic1"), note(LATE, "finished")])
    monkeypatch.setattr("sys.stdin", io.StringIO("{}"))
    monkeypatch.setenv("PATH", str(tmp_path / "no programs"))
    out = run(capsys, *args, code="--apply" in args)
    for words in (MISSING, "Install Git", "this repo", "did not answer", "no sure answer"):
        assert words not in out
    assert ended() == {}


@each_command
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
