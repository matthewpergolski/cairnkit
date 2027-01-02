"""The tidy keeps "this commit is not in that commit". It ends the same notes as without that."""

from __future__ import annotations

import io
import json
import re
import subprocess
import uuid
from types import SimpleNamespace

import pytest
from conftest import add_worktree, cut_git, git, make_fact, write_facts

from cairnkit import deadline, not_landed, plainfile
from cairnkit.autotidy import find
from cairnkit.cli import main
from cairnkit.memory import Memory
from cairnkit.paths import find_project
from cairnkit.skills import cache_dir

LATE = "f-20261001-ffff"
TIP, BASE = "a" * 40, "b" * 40


def work(repo, branch, start="main"):
    """A branch with one commit of its own, in no checkout."""
    git(repo, "switch", "-qc", branch, start)
    (repo / f"{branch}.txt").write_text(f"{branch}\n")
    git(repo, "add", f"{branch}.txt")
    git(repo, "commit", "-qm", f"work on {branch}")
    git(repo, "switch", "-q", "main")
    return git(repo, "rev-parse", branch).strip()


def land(repo, branch, squash=False):
    git(repo, "merge", "-q", *(["--squash"] if squash else ["--no-ff", "--no-edit"]), branch)
    if squash:
        git(repo, "commit", "-qm", f"{branch} (#1)")


def note(number, branch, tip=None):
    fid = number if isinstance(number, str) else f"f-20261001-{number:04x}"
    extra = {"branch_tip": tip} if tip else {}
    text = f"Note {fid} about {branch}."
    return make_fact(fid, text, scope="short", until_branch_merged=branch, **extra)


def ended(capsys):
    capsys.readouterr()
    assert main(["tidy", "--auto", "--dry-run"]) == 0
    return set(re.findall(r"^- (\S+) \[ended\]", capsys.readouterr().out, re.M))


def kept_file():
    (path,) = (cache_dir() / not_landed.FOLDER).glob("*.json")
    return path


def pairs():
    return json.loads(kept_file().read_text())["pairs"]


def git_log(monkeypatch, *, cost=0.0, fails=None):
    """Each git call, and a clock that only git moves. `fails` names a git command and its code."""
    calls, clock, run = [], [1000.0], subprocess.run
    monkeypatch.setattr(deadline, "time", SimpleNamespace(monotonic=lambda: clock[0]))

    def counted(args, *rest, **options):
        if args[0] != "git":
            return run(args, *rest, **options)
        calls.append(args[1:])
        clock[0] += cost
        if fails and args[1] == fails[0]:
            if fails[1] is None:
                raise subprocess.TimeoutExpired(args, 1)
            return subprocess.CompletedProcess(args, fails[1], "", "")
        return run(args, *rest, **{**options, "timeout": 60})

    monkeypatch.setattr(subprocess, "run", counted)
    return calls


def start(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"session_id": str(uuid.uuid4())})))
    capsys.readouterr()
    assert main(["hook", "session-start", "--agent", "claude"]) == 0
    return capsys.readouterr().out


@pytest.mark.parametrize("squash", [False, True], ids=["merge", "squash"])
def test_work_that_lands_after_a_kept_no_ends_the_note(repo, mem, capsys, squash):
    tip = work(repo, "topic")
    write_facts(mem, [note(1, "topic")])
    assert ended(capsys) == set()
    assert pairs() == [f"{tip} {git(repo, 'rev-parse', 'main').strip()}"]
    land(repo, "topic", squash)
    assert ended(capsys) == {"f-20261001-0001"}


def test_a_second_tidy_compares_no_commit_again(repo, mem, capsys, monkeypatch):
    work(repo, "topic")
    write_facts(mem, [note(1, "topic")])
    memory = Memory.open(find_project(), None)
    calls = git_log(monkeypatch)
    compared = []
    for _ in range(2):
        calls.clear()
        assert find(memory) == []
        compared.append([c for c in calls if c[0] in ("merge-base", "merge-tree", "diff", "log")])
    assert compared[0] and not compared[1]


def test_a_branch_that_gets_new_work_is_asked_again(repo, mem, capsys):
    work(repo, "topic")
    write_facts(mem, [note(1, "topic")])
    ended(capsys)
    git(repo, "switch", "-q", "topic")
    git(repo, "commit", "-q", "--allow-empty", "-m", "more")
    git(repo, "switch", "-q", "main")
    ended(capsys)
    assert len(pairs()) == 2


def mixed(repo, mem):
    """A note for each way that a branch can look. Return the ids that end."""
    rows, done = [], set()
    for number, (branch, squash) in enumerate(
        [("merged", False), ("squashed", True), ("gone-merged", False), ("gone-squashed", True)], 1
    ):
        tip = work(repo, branch)
        land(repo, branch, squash)
        if branch.startswith("gone"):
            git(repo, "branch", "-qD", branch)
        rows.append(note(number, branch, tip))
        done.add(rows[-1]["id"])
    for number, branch in enumerate(("open", "gone-open", "old-name"), 10):
        rows.append(note(number, branch, work(repo, branch)))
    git(repo, "branch", "-qD", "gone-open")
    git(repo, "branch", "-m", "old-name", "new-name")
    git(repo, "branch", "no-work")
    add_worktree(repo, "checked-out")
    rows += [note(20, "no-work"), note(21, "checked-out"), note(22, "never-here")]
    write_facts(mem, rows)
    return done


def test_the_same_notes_end_with_and_without_kept_answers(repo, mem, capsys, monkeypatch):
    done = mixed(repo, mem)
    with monkeypatch.context() as patch:
        patch.setattr(not_landed, "known", lambda tip, base: False)
        assert ended(capsys) == done
    kept_file().unlink()
    assert ended(capsys) == done  # it asks, and keeps
    tips = {pair.split()[0] for pair in pairs()}
    assert git(repo, "rev-parse", "open").strip() in tips
    assert git(repo, "rev-parse", "squashed").strip() not in tips
    assert ended(capsys) == done  # it reads what it kept
    land(repo, "open", squash=True)
    land(repo, "new-name")
    assert ended(capsys) == done | {"f-20261001-000a", "f-20261001-000c"}


@pytest.mark.parametrize("code", [None, 128, -9], ids=["timeout", "error", "killed"])
@pytest.mark.parametrize("command", ["merge-base", "merge-tree", "log", "diff"])
def test_a_git_that_did_not_answer_keeps_nothing(repo, mem, capsys, monkeypatch, command, code):
    work(repo, "topic")
    write_facts(mem, [note(1, "topic")])
    git(repo, "merge", "-q", "--squash", "topic")
    if command == "merge-tree":  # only a merge shows a squash that holds more than the branch
        (repo / "more.txt").write_text("more\n")
        git(repo, "add", "more.txt")
    git(repo, "commit", "-qm", "topic (#1)")
    if command != "merge-tree":  # only the lines show a squash that the base changed later
        (repo / "topic.txt").write_text("later\n")
        git(repo, "commit", "-qam", "later")
    with monkeypatch.context() as patch:
        git_log(patch, fails=(command, code))
        assert ended(capsys) == set()
    assert not list(cache_dir().glob(f"{not_landed.FOLDER}/*")) or pairs() == []
    assert ended(capsys) == {"f-20261001-0001"}


def test_a_git_without_this_merge_tree_still_keeps_its_answers(repo, mem, capsys, monkeypatch):
    work(repo, "topic")
    write_facts(mem, [note(1, "topic")])
    git_log(monkeypatch, fails=("merge-tree", 129))  # git before 2.38 prints its usage
    assert ended(capsys) == set()
    assert len(pairs()) == 1


BAD = {
    "empty": b"",
    "half": b'{"repo": ',
    "no object": b"[1, 2]",
    "null": b"null",
    "no text": b"\xff\xfe\x00",
    "deep": b"[" * 100_000,
    "other types": b'{"repo": "REPO", "pairs": [1, null, {}, ["x"], "short long"]}',
    "pairs is text": b'{"repo": "REPO", "pairs": "PAIR"}',
    "another repo": b'{"repo": "/elsewhere/.git", "pairs": ["PAIR"]}',
}


@pytest.mark.parametrize("bad", BAD.values(), ids=BAD)
def test_a_bad_file_means_no_answers(repo, mem, capsys, bad):
    tip = work(repo, "topic")
    write_facts(mem, [note(1, "topic")])
    ended(capsys)
    land(repo, "topic")
    path, common = kept_file(), json.loads(kept_file().read_text())["repo"]
    pair = f"{tip} {git(repo, 'rev-parse', 'main').strip()}"
    path.write_bytes(bad.replace(b"REPO", common.encode()).replace(b"PAIR", pair.encode()))
    assert ended(capsys) == {"f-20261001-0001"}
    work(repo, "other")
    write_facts(mem, [note(2, "other")])
    assert ended(capsys) == {"f-20261001-0001"}
    assert len(pairs()) == 1  # a good file is back


def test_a_place_that_takes_no_file_costs_only_the_answers(repo, mem, capsys):
    work(repo, "topic")
    write_facts(mem, [note(1, "topic")])
    ended(capsys)
    path = kept_file()
    path.unlink()
    path.mkdir()
    assert ended(capsys) == set()
    path.rmdir()
    path.parent.rmdir()
    path.parent.write_text("a file where the folder goes")
    assert ended(capsys) == set()


def other_program(folder, tip):
    """A whole run of another program: it reads, asks and saves."""
    token = not_landed._run.set(None)
    with not_landed.kept(folder, folder / ".git"):
        assert not not_landed.known(TIP, BASE)
        not_landed.keep(tip, BASE)
    not_landed._run.reset(token)


def test_a_program_that_saves_during_a_run_loses_nothing(tmp_path):
    other = "c" * 40
    with not_landed.kept(tmp_path, tmp_path / ".git"):
        not_landed.keep(TIP, BASE)
        other_program(tmp_path, other)
    with not_landed.kept(tmp_path, tmp_path / ".git"):
        assert not_landed.known(TIP, BASE) and not_landed.known(other, BASE)


def test_two_saves_at_the_same_moment_leave_one_whole_file(tmp_path, monkeypatch):
    other, write, late = "c" * 40, plainfile.write_text, []

    def overtaken(path, text, **options):
        if not late:  # the other program saves after this one read the file again
            late.append(True)
            other_program(tmp_path, other)
            assert json.loads(path.read_text())["pairs"] == [f"{other} {BASE}"]
        return write(path, text, **options)

    monkeypatch.setattr(plainfile, "write_text", overtaken)
    with not_landed.kept(tmp_path, tmp_path / ".git"):
        not_landed.keep(TIP, BASE)
    (path,) = tmp_path.iterdir()
    assert json.loads(path.read_text())["pairs"] == [f"{TIP} {BASE}"]  # the other one asks again


def test_the_file_stays_small_and_the_oldest_answers_go(tmp_path, monkeypatch):
    monkeypatch.setattr(not_landed, "MOST", 3)
    tips = [f"{n:040x}" for n in range(5)]
    for tip in tips[:3]:
        with not_landed.kept(tmp_path, tmp_path / ".git"):
            not_landed.keep(tip, BASE)
    with not_landed.kept(tmp_path, tmp_path / ".git"):
        assert not_landed.known(tips[0], BASE)  # used now, so it is no longer the oldest
        not_landed.keep(tips[3], BASE)
    (path,) = tmp_path.glob("*.json")
    assert json.loads(path.read_text())["pairs"] == [
        f"{t} {BASE}" for t in (*tips[2:3], tips[0], tips[3])
    ]


def test_an_error_in_the_block_still_keeps_what_was_asked(tmp_path):
    with pytest.raises(KeyboardInterrupt), not_landed.kept(tmp_path, tmp_path / ".git"):
        not_landed.keep(TIP, BASE)
        raise KeyboardInterrupt
    with not_landed.kept(tmp_path, tmp_path / ".git"):
        assert not_landed.known(TIP, BASE)


def test_a_finished_note_late_in_a_long_list_is_found_within_a_few_starts(
    repo, mem, capsys, monkeypatch
):
    rows = []
    for number in range(8):
        work(repo, f"open{number}")
        rows.append(note(number, f"open{number}"))
    work(repo, "finished")
    land(repo, "finished")
    write_facts(mem, [*rows, note(LATE, "finished")])
    git_log(monkeypatch, cost=0.06)  # the tidy gets 4 of the 7 seconds: about 65 calls
    found = [LATE in start(monkeypatch, capsys).split("# Project memory")[0] for _ in range(4)]
    assert not found[0], "the list is too short to test a cut"
    assert found[-1]


def statuses():
    return {fid: s["status"] for fid, s in Memory.open(find_project(), None).states.items()}


@pytest.mark.parametrize("early", [False, True], ids=["never asked before", "asked while shallow"])
def test_a_deeper_fetch_ends_the_same_one_of_two_equal_notes(
    repo, mem, tmp_path, capsys, monkeypatch, early
):
    """The older note is on work that is still open. The newer one is on work that landed."""
    still_open, done = work(repo, "still-open"), work(repo, "done")
    land(repo, "done")
    for depth in range(3):
        git(repo, "commit", "-q", "--allow-empty", "-m", f"later {depth}")
    clone = tmp_path / "clone"
    git(tmp_path, "clone", "-q", "--depth=1", repo.as_uri(), str(clone))
    for tip in ("still-open", "done"):
        git(clone, "fetch", "-q", "--depth=1", "origin", tip)
    monkeypatch.chdir(clone)
    assert main(["init"]) == 0
    older, newer = note(1, "gone", still_open), note(2, "gone", done)
    older["text"] = newer["text"] = "The same words."
    newer["learned_at"] = "2026-10-02T12:00:00+00:00"
    write_facts(tmp_path / "clone.memory", [older, newer])
    if early:
        assert ended(capsys) == set()
    git(clone, "fetch", "-q", "--unshallow", "origin", "main", "still-open", "done")
    assert main(["tidy", "--auto"]) == 0
    assert statuses() == {older["id"]: "active", newer["id"]: "expired"}


def open_list(repo, mem, count):
    rows = []
    for number in range(count):
        work(repo, f"open{number}")
        rows.append(note(number, f"open{number}"))
    work(repo, "finished")
    land(repo, "finished")
    write_facts(mem, [*rows, note(LATE, "finished")])


def test_a_branch_with_a_kept_answer_costs_no_git_call(repo, mem, capsys, monkeypatch):
    """So kept answers cannot take the time of a note that stands late in the list."""
    open_list(repo, mem, 8)
    ended(capsys)  # every answer is kept
    tips = [git(repo, "rev-parse", f"open{number}").strip() for number in range(8)]
    calls = git_log(monkeypatch)
    assert LATE in ended(capsys)
    assert calls and not [call for call in calls if any(tip in " ".join(call) for tip in tips)]
    assert not [call for call in calls if "refs/heads/open" in " ".join(call)]


def test_a_note_after_many_kept_answers_ends_at_the_first_start(repo, mem, capsys, monkeypatch):
    open_list(repo, mem, 8)
    with monkeypatch.context() as patch:
        git_log(patch, cost=0.2)  # 20 calls: two or three of the nine notes
        assert LATE not in start(patch, capsys).split("# Project memory")[0]
    for _ in range(4):
        ended(capsys)  # every answer is kept
    git_log(monkeypatch, cost=0.2)
    assert LATE in start(monkeypatch, capsys).split("# Project memory")[0]


def test_a_question_that_hangs_stops_no_write(repo, mem, capsys, monkeypatch):
    """The run asks git no more about history then, but the check before the write still runs."""
    work(repo, "finished")
    land(repo, "finished")
    write_facts(mem, [note("f-20261001-0000", "finished"), note(LATE, "gone")])
    (mem / "config.toml").write_text('auto_tidy = "on"\n')
    cut = cut_git(monkeypatch, "log -g --all", times=99)
    start(monkeypatch, capsys)
    assert cut and statuses() == {"f-20261001-0000": "expired", LATE: "active"}


def test_a_branch_that_git_cannot_answer_does_not_hold_up_the_others(
    repo, mem, capsys, monkeypatch
):
    open_list(repo, mem, 0)
    write_facts(mem, [note("f-20261001-0000", "gone")])  # git searches each reflog for its name
    run = subprocess.run

    def slow_reflogs(args, *rest, **options):
        if args[:4] == ["git", "log", "-g", "--all"]:
            raise subprocess.TimeoutExpired(args, 3)
        return run(args, *rest, **options)

    monkeypatch.setattr(subprocess, "run", slow_reflogs)
    found = [LATE in start(monkeypatch, capsys).split("# Project memory")[0] for _ in range(3)]
    assert any(found)


def test_a_cut_tidy_settles_no_repeat_of_a_note_that_it_could_not_check(
    repo, mem, capsys, monkeypatch
):
    still_open, done = work(repo, "still-open"), work(repo, "done")
    land(repo, "done")
    older, newer = note(1, "gone", still_open), note(2, "gone", done)
    older["text"] = newer["text"] = "The same words."
    newer["learned_at"] = "2026-10-02T12:00:00+00:00"
    write_facts(mem, [older, newer])
    with monkeypatch.context() as patch:
        git_log(patch, cost=1.0)
        with deadline.within(12):
            assert main(["tidy", "--auto"]) == 0
    assert statuses() == {older["id"]: "active", newer["id"]: "active"}
    assert main(["tidy", "--auto"]) == 0
    assert statuses() == {older["id"]: "active", newer["id"]: "expired"}


def test_a_cut_tidy_settles_nothing_in_a_group_with_a_note_that_it_could_not_check(
    repo, mem, monkeypatch
):
    """The owner said the two older notes. The newest is from an agent, so both older ones stay."""
    rows = []
    for number, basis in enumerate(("told", "told", "seen"), 1):
        row = note(number, "gone", work(repo, f"open{number}"))
        learned = f"2026-10-0{number}T12:00:00+00:00"
        rows.append({**row, "text": "The same words.", "basis": basis, "learned_at": learned})
    write_facts(mem, rows)
    memory = Memory.open(find_project(), None)
    assert find(memory) == []
    git_log(monkeypatch, cost=1.0)
    wrong = {}
    for seconds in range(1, 200):
        for path in (cache_dir() / not_landed.FOLDER).glob("*.json"):
            path.unlink()
        cuts = deadline.git_cuts()
        with deadline.within(seconds):
            wrong[seconds] = [item.id for item in find(memory)]
        if deadline.git_cuts() == cuts:
            break
    assert 10 < seconds < 199, "no run was cut, or none was whole"
    assert not any(wrong.values()), {at: ids for at, ids in wrong.items() if ids}
