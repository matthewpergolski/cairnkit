"""A tidy that ran out of time is not recorded as done, and the steps after it still get a turn."""

from __future__ import annotations

import fcntl
import io
import json

import pytest
from conftest import add_worktree, cut_git, git, make_fact, write_facts
from test_kept_answers import git_log, land, note, start, statuses, work

from cairnkit import autotidy, hookrun, not_landed, plainfile
from cairnkit.autotidy import LOCK_NAME, STATE_NAME
from cairnkit.cli import main
from cairnkit.memory import Memory
from cairnkit.paths import find_project
from cairnkit.skills import cache_dir

DAY1, LATER = "2026-10-20T12:00:00+00:00", "2026-10-22T12:00:00+00:00"
SOON, NEXT_HOUR = "2026-10-22T12:30:00+00:00", "2026-10-22T13:01:00+00:00"
CUT = 0.12  # seconds for each git call: the 4 seconds of a tidy are about 33 calls
LATE = "f-20261001-ffff"


@pytest.fixture
def long_list(repo, mem):
    """Eight notes on open branches, then one whose branch landed."""
    rows = []
    for number in range(8):
        work(repo, f"open{number}")
        rows.append(note(number, f"open{number}"))
    work(repo, "finished")
    land(repo, "finished")
    write_facts(mem, [*rows, note(LATE, "finished")])
    (mem / "config.toml").write_text('auto_tidy = "on"\n')
    return mem


def state(mem):
    return json.loads((mem / STATE_NAME).read_text())


def write_state(mem, **values):
    (mem / STATE_NAME).write_text(json.dumps({"started_at": DAY1, "sessions": 1, **values}))


def stop(monkeypatch, capsys, when):
    monkeypatch.setenv("MEMORY_NOW", when)
    monkeypatch.setattr("sys.stdin", io.StringIO("{}"))
    capsys.readouterr()
    assert main(["hook", "stop", "--agent", "claude"]) == 0


def compared(calls):
    return [call for call in calls if call[0] == "merge-tree"]


def test_a_cut_tidy_at_a_start_is_not_recorded_as_done(long_list, capsys, monkeypatch):
    write_state(long_list, last_tidy_at=DAY1)
    monkeypatch.setenv("MEMORY_NOW", LATER)
    git_log(monkeypatch, cost=CUT)
    start(monkeypatch, capsys)
    assert state(long_list)["last_tidy_at"] == DAY1
    for _ in range(3):
        start(monkeypatch, capsys)
    assert state(long_list)["last_tidy_at"] == LATER


def test_a_turn_end_goes_on_with_a_cut_tidy_once_in_an_hour(long_list, capsys, monkeypatch):
    write_state(long_list, last_tidy_at=DAY1)
    monkeypatch.setenv("MEMORY_NOW", LATER)
    calls = git_log(monkeypatch, cost=CUT)
    start(monkeypatch, capsys)
    asked = []
    for when in (SOON, NEXT_HOUR, NEXT_HOUR):
        calls.clear()
        stop(monkeypatch, capsys, when)
        asked.append(len(compared(calls)))
    assert asked[0] == 0 < asked[1]
    assert asked[2] == 0


def test_a_tidy_at_a_turn_end_has_the_time_of_a_start(long_list, capsys, monkeypatch):
    write_state(long_list, last_tidy_at=DAY1)
    calls = git_log(monkeypatch, cost=0.25)  # a tidy gets 16 calls, and the whole stop gets 80
    stop(monkeypatch, capsys, LATER)
    assert len(compared(calls)) <= 3  # the whole stop has time for all eight
    assert state(long_list)["last_tidy_at"] == DAY1
    assert state(long_list)["tidy_cut_at"] == LATER  # it ran, and the time was over


def test_a_turn_end_goes_on_when_no_tidy_was_ever_whole(long_list, capsys, monkeypatch):
    (long_list / STATE_NAME).unlink(missing_ok=True)  # "on" records no first session
    monkeypatch.setenv("MEMORY_NOW", LATER)
    calls = git_log(monkeypatch, cost=CUT)
    start(monkeypatch, capsys)
    assert state(long_list)["tidy_cut_at"] == LATER
    assert "last_tidy_at" not in state(long_list)
    calls.clear()
    stop(monkeypatch, capsys, NEXT_HOUR)
    assert compared(calls)


def test_the_steps_after_a_cut_tidy_get_their_turn(long_list, capsys, monkeypatch):
    ran = []
    names = ("skills_note", "_native_note", "_older_instructions_note", "compact_usage")
    for name in (*names, "landed_note", "refresh_followups"):
        real = getattr(hookrun, name)
        monkeypatch.setattr(
            hookrun, name, lambda *args, name=name, real=real: ran.append(name) or real(*args)
        )
    git_log(monkeypatch, cost=CUT)
    start(monkeypatch, capsys)
    assert "tidy_cut_at" in state(long_list), "the list is too short to test a cut"
    assert set(names) <= set(ran)
    for _ in range(3):
        start(monkeypatch, capsys)
    assert {"landed_note", "refresh_followups"} <= set(ran)


def keep_no_answers(repo, why):
    """Each of these places keeps no answer of an earlier run."""
    if why == "shallow":  # the first commit has no parent, so no history is hidden here
        (repo / ".git/shallow").write_text(git(repo, "rev-list", "--max-parents=0", "main"))
    elif why == "grafts":
        (repo / ".git/info").mkdir(exist_ok=True)
        (repo / ".git/info/grafts").touch()
    else:
        cache_dir().mkdir(parents=True, exist_ok=True)
        (cache_dir() / not_landed.FOLDER).write_text("a file where the folder goes")


def starts_until_whole(mem, monkeypatch, capsys, most=12):
    """Start sessions until the tidy is recorded as whole. Return how many it took."""
    for count in range(1, most + 1):
        start(monkeypatch, capsys)
        if state(mem).get("last_tidy_at") == LATER:
            return count
    raise AssertionError(f"not whole after {most} starts: {state(mem)}")


@pytest.mark.parametrize("why", ["shallow", "grafts", "no cache folder"])
def test_a_long_list_is_finished_where_no_answer_is_kept(repo, long_list, capsys, monkeypatch, why):
    keep_no_answers(repo, why)
    write_state(long_list, last_tidy_at=DAY1)
    monkeypatch.setenv("MEMORY_NOW", LATER)
    git_log(monkeypatch, cost=CUT)
    start(monkeypatch, capsys)
    assert statuses()[LATE] == "active", "the list is too short to test a cut"
    assert state(long_list)["last_tidy_at"] == DAY1
    starts_until_whole(long_list, monkeypatch, capsys, most=3)
    assert statuses()[LATE] == "expired"
    assert "tidy_round" not in state(long_list)


def test_a_note_that_came_during_a_round_is_checked_before_the_round_is_whole(
    repo, mem, long_list, capsys, monkeypatch
):
    keep_no_answers(repo, "shallow")
    write_state(mem, last_tidy_at=DAY1)
    monkeypatch.setenv("MEMORY_NOW", LATER)
    # They come before the note where the next run starts, and they need more than one run.
    early = [note(f"f-20260901-{number:04x}", f"open{number}") for number in range(7)]
    work(repo, "finished-too")
    land(repo, "finished-too")
    early.append(note("f-20260901-ffff", "finished-too"))
    with monkeypatch.context() as patch:
        git_log(patch, cost=CUT)
        start(patch, capsys)
    place = state(mem)["tidy_round"]["start"]
    assert main(["change", place, "--status", "expired", "--reason", "Ended by hand."]) == 0
    with (mem / "facts/main.jsonl").open("a") as file:
        file.writelines(json.dumps(row) + "\n" for row in early)
    git_log(monkeypatch, cost=CUT)
    starts_until_whole(mem, monkeypatch, capsys)
    assert statuses()["f-20260901-ffff"] == statuses()[LATE] == "expired"


def test_two_equal_notes_far_apart_are_settled_where_no_answer_is_kept(
    repo, mem, long_list, capsys, monkeypatch
):
    """No run has the time for the notes between them, in either direction."""
    keep_no_answers(repo, "shallow")
    older = note("f-20261001-0000", "open0")
    newer = {**note("f-20261001-1000", "open0"), "learned_at": "2026-10-02T12:00:00+00:00"}
    rows = [{**newer, "text": older["text"]}]
    for number in range(0x2000, 0x2007):
        work(repo, f"open{number}")
        rows.append(note(number, f"open{number}"))
    with (mem / "facts/main.jsonl").open("a") as file:
        file.writelines(json.dumps(row) + "\n" for row in rows)
    write_state(mem, last_tidy_at=DAY1)
    monkeypatch.setenv("MEMORY_NOW", LATER)
    git_log(monkeypatch, cost=CUT)
    assert starts_until_whole(mem, monkeypatch, capsys) > 1
    assert statuses()[older["id"]] == "superseded"
    assert statuses()[newer["id"]] == "active"


ODD = {
    "none": None,
    "number": 7,
    "list": ["f-20261001-0003"],
    "empty": {},
    "other types": {"start": 3, "seen": {"f-20261001-0003": 1}},
    "other items": {"start": "zzz", "seen": [None, [], {}, 1, "no such note"]},
    "text": {"start": "f-20261001-0003", "seen": "f-20261001-0003"},
}


@pytest.mark.parametrize("odd", ODD.values(), ids=ODD)
def test_an_odd_round_in_the_state_file_does_no_harm(long_list, capsys, monkeypatch, odd):
    write_state(long_list, last_tidy_at=DAY1, tidy_round=odd)
    monkeypatch.setenv("MEMORY_NOW", LATER)
    git_log(monkeypatch)
    assert starts_until_whole(long_list, monkeypatch, capsys) == 1
    assert statuses()[LATE] == "expired"
    assert state(long_list) == {"started_at": DAY1, "sessions": 1, "last_tidy_at": LATER}


def test_many_branches_that_are_not_here_do_not_use_all_the_time(repo, mem, capsys, monkeypatch):
    work(repo, "finished")
    land(repo, "finished")
    absent = [note(number, f"not-here{number}") for number in range(70)]
    write_facts(mem, [*absent, note(LATE, "finished")])
    (mem / "config.toml").write_text('auto_tidy = "on"\n')
    git_log(monkeypatch, cost=0.06)  # a branch that is not here costs one call
    for _ in range(3):
        start(monkeypatch, capsys)
    assert statuses()[LATE] == "expired"


def file_note(number, path, **extra):
    fid = f"f-20261001-{number:04x}"
    return make_fact(fid, f"Note {fid}.", scope="short", source=f"file:{path}", **extra)


@pytest.mark.parametrize("mode", ["report", "on"])
def test_a_note_with_a_missing_file_still_needs_its_branch_checked(
    repo, mem, capsys, monkeypatch, mode
):
    work(repo, "open")
    lost = file_note(1, "nowhere.txt", until_branch_merged="open")
    write_facts(mem, [lost])
    (mem / "config.toml").write_text(f'auto_tidy = "{mode}"\n')
    write_state(mem, last_tidy_at=DAY1)
    with monkeypatch.context() as patch:
        cut = cut_git(patch, "for-each-ref", times=9)
        stop(patch, capsys, LATER)
        assert cut
    assert state(mem)["last_tidy_at"] == DAY1
    assert state(mem)["tidy_cut_at"] == LATER
    stop(monkeypatch, capsys, NEXT_HOUR)
    assert state(mem)["last_tidy_at"] == NEXT_HOUR
    assert "tidy_round" not in state(mem)
    assert statuses()[lost["id"]] == ("active" if mode == "report" else "expired")


@pytest.mark.parametrize("failures", [1, 99])
def test_a_round_that_cannot_be_written_does_not_read_as_whole(
    long_list, capsys, monkeypatch, failures
):
    write_state(long_list, last_tidy_at=DAY1)
    left, write = [failures], plainfile.write_text

    def full_disk(path, *args, **kwargs):
        if path.name == STATE_NAME and left[0]:
            left[0] -= 1
            raise OSError("no space left")
        return write(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(plainfile, "write_text", full_disk)
        git_log(patch, cost=CUT)
        stop(patch, capsys, LATER)
    assert left[0] < failures
    assert statuses()[LATE] == "active", "the list is too short to test a cut"
    assert state(long_list)["last_tidy_at"] == DAY1


@pytest.mark.parametrize("mode", ["report", "retire"])
def test_a_slow_run_does_not_replace_what_a_later_one_wrote(long_list, monkeypatch, mode):
    """The other run has to wait for the lock, or its round must be there at the end."""
    write_state(long_list)
    later = {"start": LATE, "seen": [f"f-20261001-{number:04x}" for number in range(8)]}
    find, waited = autotidy.find, []

    def find_while_another_run_ends(*args):
        found = find(*args)
        with (long_list / LOCK_NAME).open("ab") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                waited.append(True)
                return found
            write_state(long_list, tidy_round=later)
        return found

    monkeypatch.setattr(autotidy, "find", find_while_another_run_ends)
    git_log(monkeypatch)
    getattr(autotidy, mode)(Memory.open(find_project(), None))
    assert waited or state(long_list)["tidy_round"] == later


@pytest.mark.parametrize(
    "words", [("worktree", "list", "--porcelain"), ("rev-parse", "--show-toplevel")]
)
@pytest.mark.parametrize("mode", ["stop", "report", "by hand"])
@pytest.mark.parametrize("code", [None, 128, 1, 129, 0], ids=lambda code: f"exit {code}")
def test_a_file_is_not_missing_when_git_did_not_list_the_checkouts(
    repo, mem, capsys, monkeypatch, mode, words, code
):
    other = add_worktree(repo, "feature")
    (other / "only-there.md").write_text("x\n")
    there, gone = file_note(1, "only-there.md"), file_note(2, "nowhere.md")
    write_facts(mem, [there, gone])
    (mem / "config.toml").write_text(f'auto_tidy = "{"report" if mode == "report" else "on"}"\n')
    write_state(mem, last_tidy_at=DAY1)

    def tidy(patch, when):
        if mode == "by hand":
            assert main(["tidy", "--auto"]) == 0
        else:
            stop(patch, capsys, when)

    with monkeypatch.context() as patch:
        cut = cut_git(patch, *words, code=code)
        tidy(patch, LATER)
        assert cut
    assert set(statuses().values()) == {"active"}
    assert not (mem / autotidy.LOG_NAME).exists()
    if mode != "by hand":
        assert state(mem)["last_tidy_at"] == DAY1
    tidy(monkeypatch, NEXT_HOUR)
    assert there["id"] not in (mem / autotidy.LOG_NAME).read_text()
    assert statuses()[there["id"]] == "active"
    assert statuses()[gone["id"]] == ("active" if mode == "report" else "expired")
    if mode != "by hand":
        assert state(mem)["last_tidy_at"] == NEXT_HOUR


def test_equal_notes_wait_when_the_file_of_one_can_be_in_another_checkout(repo, mem, capsys):
    """The newer one can end because its file is gone. Then the older one must be there."""
    (repo / "here.md").write_text("x\n")
    older = file_note(1, "here.md")
    newer = {
        **file_note(2, "nowhere.md"),
        "text": older["text"],
        "learned_at": "2026-10-02T12:00:00+00:00",
    }
    write_facts(mem, [older, newer])
    project = find_project()
    project.unlisted = True
    assert autotidy.retire(Memory.open(project, None)) == []
    assert [item.id for item in autotidy.retire(Memory.open(find_project(), None))] == [newer["id"]]
    assert statuses()[older["id"]] == "active"


def by_hand():
    """`memory tidy --auto` has no time budget, so git still answers after a cut."""
    assert main(["tidy", "--auto"]) == 0
    return {fact_id for fact_id, status in statuses().items() if status != "active"}


def open_round(mem):
    return (mem / STATE_NAME).exists() and state(mem).get("tidy_round")


@pytest.fixture
def trunk(repo, mem):
    """Work lands in trunk, which origin/HEAD names. The local main took two topics of its own."""
    git(repo, "branch", "trunk")
    for name in ("topic1", "topic2"):
        work(repo, name)
        land(repo, name)
    work(repo, "finished", "trunk")
    git(repo, "switch", "-q", "trunk")
    land(repo, "finished")
    git(repo, "update-ref", "refs/remotes/origin/trunk", "trunk")
    git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
    return mem


def test_a_cut_lookup_of_the_main_line_ends_no_note_by_hand(trunk, monkeypatch):
    """With no answer, nobody knows which branch is the main line, for each note of the run."""
    write_facts(trunk, [note(1, "topic1"), note(2, "topic2"), note(LATE, "finished")])
    with monkeypatch.context() as patch:
        cut = cut_git(patch, "for-each-ref", times=9)
        assert by_hand() == set()
        assert cut
    assert open_round(trunk)["seen"] == []
    assert by_hand() == {LATE}
    assert not open_round(trunk)


@pytest.mark.parametrize("which", ["topic", "main~1"])
def test_a_cut_lookup_of_a_tree_makes_no_empty_change_a_squash(repo, mem, monkeypatch, which):
    git(repo, "switch", "-qc", "topic")
    git(repo, "commit", "-q", "--allow-empty", "-m", "start the work")
    git(repo, "switch", "-q", "main")
    git(repo, "commit", "-q", "--allow-empty", "-m", "the main line goes on")
    write_facts(mem, [note(1, "topic")])
    tree = git(repo, "rev-parse", which).strip() + "^{tree}"
    with monkeypatch.context() as patch:
        cut = cut_git(patch, "rev-parse", tree)
        assert by_hand() == set()
        assert cut
    assert by_hand() == set()
    assert not open_round(mem)


@pytest.mark.parametrize("cut_first", [True, False])
def test_a_date_and_a_missing_file_end_a_note_also_after_a_cut(trunk, monkeypatch, cut_first):
    """The complete run that follows, or that comes alone, ends each note that is over."""
    dated = {**note(1, "topic1"), "expires_at": "2026-10-02T00:00:00+00:00"}
    lost = file_note(2, "nowhere.md", until_branch_merged="topic2")
    write_facts(trunk, [dated, lost, note(3, "topic1"), note(LATE, "finished")])
    if cut_first:
        with monkeypatch.context() as patch:
            cut = cut_git(patch, "for-each-ref", times=9)
            assert by_hand() == {dated["id"], lost["id"]}
            assert cut
    assert by_hand() == {dated["id"], lost["id"], LATE}
    assert not open_round(trunk)


@pytest.mark.parametrize("flags", [[], ["--dry-run"]], ids=["retire", "dry run"])
def test_a_run_by_hand_says_that_git_did_not_answer(trunk, capsys, monkeypatch, flags):
    write_facts(trunk, [note(1, "topic1"), note(LATE, "finished")])

    def said():
        capsys.readouterr()
        assert main(["tidy", "--auto", *flags]) == 0
        return capsys.readouterr().out

    with monkeypatch.context() as patch:
        cut = cut_git(patch, "for-each-ref", times=9)
        out = said()
        assert cut
    assert set(statuses().values()) == {"active"}
    assert "Git gave no sure answer." in out and "2 note(s) were not checked." in out
    out = said()
    assert "no sure answer" not in out and LATE in out
    assert statuses()[LATE] == ("active" if flags else "expired")


def test_a_dry_run_skips_only_the_note_whose_question_was_cut(trunk, capsys, monkeypatch):
    write_facts(trunk, [note(1, "topic1"), note(LATE, "finished")])
    before = {path.name: path.read_bytes() for path in (trunk / "facts").iterdir()}

    def said():
        capsys.readouterr()
        assert main(["tidy", "--auto", "--dry-run"]) == 0
        out = capsys.readouterr().out
        assert LATE in out and "f-20261001-0001" not in out
        assert {path.name: path.read_bytes() for path in (trunk / "facts").iterdir()} == before
        return out

    with monkeypatch.context() as patch:
        cut = cut_git(patch, "merge-base")
        assert "1 note(s) were not checked." in said()
        assert cut
    assert "not checked" not in said()


def test_a_cut_record_of_the_branch_commits_loses_nothing(trunk, capsys, monkeypatch):
    """That step comes before the checks, and none of them needs it. So the run is complete, it
    says nothing, and the next one makes the record."""
    write_facts(trunk, [note(1, "topic1"), note(LATE, "finished")])

    def said():
        capsys.readouterr()
        assert main(["tidy", "--auto"]) == 0
        return capsys.readouterr().out

    def recorded():
        states = Memory.open(find_project(), None).states
        return {fact_id for fact_id, state in states.items() if state.get("branch_tip")}

    with monkeypatch.context() as patch:
        cut = cut_git(patch, "for-each-ref")
        out = said()
        assert cut
    assert statuses() == {"f-20261001-0001": "active", LATE: "expired"}
    assert "no sure answer" not in out and "not checked" not in out
    assert recorded() == set()
    said()
    assert "f-20261001-0001" in recorded()


def test_a_run_by_hand_without_the_git_program_asks_for_git(trunk, tmp_path, capsys, monkeypatch):
    write_facts(trunk, [note(1, "topic1"), note(LATE, "finished")])
    with monkeypatch.context() as patch:
        patch.setenv("PATH", str(tmp_path / "no programs"))
        capsys.readouterr()
        assert main(["tidy", "--auto"]) == 0
        out = capsys.readouterr().out
    assert "Git is not on PATH" in out and "2 note(s) were not checked." in out
    assert "no sure answer" not in out and "did not answer" not in out
    assert set(statuses().values()) == {"active"}
