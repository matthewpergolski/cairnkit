"""A branch in no ref ends a note only when a record says that the branch existed."""

from __future__ import annotations

import pytest
from conftest import add_worktree, git

from cairnkit import autotidy
from cairnkit.cli import main
from cairnkit.memory import Memory
from cairnkit.paths import find_project, merged_checker

ADD = ["--area", "x", "--basis", "seen", "--source", "session:1"]


def _memory():
    return Memory.open(find_project(), None)


def _commit(path, name):
    (path / name).write_text(f"{name}\n")
    git(path, "add", name)
    git(path, "commit", "-qm", f"add {name}")


def _add(capsys, *args):
    capsys.readouterr()
    assert main(["add", "Note on a branch.", *ADD, *args]) == 0
    out = capsys.readouterr().out
    return out.split("added ")[1].split()[0], out


def _retired():
    return [item.id for item in autotidy.find(_memory())]


def _merge_and_delete(repo, branch, how="--no-ff"):
    git(repo, "switch", "-q", "main")
    if how == "--squash":
        git(repo, "merge", "-q", "--squash", branch)
        git(repo, "commit", "-qm", f"{branch} (#1)")
    else:
        git(repo, "merge", "-q", how, "--no-edit", branch)
    git(repo, "branch", "-qD", branch)


@pytest.fixture
def remote(repo, tmp_path):
    bare = tmp_path / "bare.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(bare))
    git(repo, "remote", "add", "origin", str(bare))
    git(repo, "push", "-q", "-u", "origin", "main")
    return bare


def test_add_records_the_tip_of_the_branch_and_the_record_passes_the_check(mem, repo, capsys):
    git(repo, "switch", "-qc", "work")
    fact, _ = _add(capsys, "--short")
    assert _memory().fact(fact)["branch_tip"] == git(repo, "rev-parse", "work").strip()
    assert main(["check", "--strict"]) == 0


def test_add_records_the_tip_of_a_remote_copy_with_no_commit_of_its_own(mem, repo, capsys):
    git(repo, "update-ref", "refs/remotes/origin/far", "HEAD")
    fact, _ = _add(capsys, "--until-merged", "far")
    assert _memory().fact(fact)["branch_tip"] == git(repo, "rev-parse", "HEAD").strip()


def test_a_typo_stays_open_and_each_command_says_so(mem, repo, capsys):
    fact, out = _add(capsys, "--short", "--until-merged", "feat/typo")
    state = _memory().fact(fact)
    assert "branch_tip" not in state
    assert "no branch feat/typo" in out and "Check the name" in out
    assert f"memory change {fact}" in out
    assert _retired() == []
    assert merged_checker(repo)("feat/typo", None) is False
    assert main(["tidy", "--auto", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "Nothing to retire." in out
    assert "unknown" in out and fact in out and "feat/typo" in out
    assert main(["tidy"]) == 0
    assert fact in capsys.readouterr().out
    rule, _ = _add(capsys, "--kind", "rule", "--until-merged", "feat/typo")
    assert main(["load", "--budget", "0"]) == 0
    assert rule in capsys.readouterr().out


def test_merged_and_deleted_ends_the_note(mem, repo, capsys):
    ended = []
    for how in ("--ff", "--no-ff", "--squash"):
        branch = f"work{how}"
        git(repo, "switch", "-qc", branch)
        fact, _ = _add(capsys, "--short")
        _commit(repo, branch)
        assert _retired() == ended, how
        _merge_and_delete(repo, branch, how)
        ended = sorted([*ended, fact])
        assert _retired() == ended, how
    assert all("merged or deleted" in item.reason for item in autotidy.find(_memory()))


def test_squash_merged_and_deleted_on_both_sides_ends_the_note(mem, repo, capsys, remote):
    git(repo, "switch", "-qc", "work")
    fact, _ = _add(capsys, "--short")
    _commit(repo, "a")
    git(repo, "push", "-q", "-u", "origin", "work")
    _merge_and_delete(repo, "work", "--squash")
    git(repo, "push", "-q", "origin", "main", ":work")
    git(repo, "fetch", "-q", "--prune")
    assert _retired() == [fact]


def test_an_open_remote_branch_with_no_local_copy_stays(mem, repo, capsys, remote):
    git(repo, "switch", "-qc", "far")
    _commit(repo, "far")
    tip = git(repo, "rev-parse", "far").strip()
    git(repo, "push", "-q", "origin", "far")
    git(repo, "switch", "-q", "main")
    git(repo, "branch", "-qD", "far")
    fact, out = _add(capsys, "--until-merged", "far")
    assert "no branch" not in out
    assert _memory().fact(fact)["branch_tip"] == tip
    assert _retired() == []


def test_a_worktree_holds_the_note_until_it_is_removed_and_the_branch_is_gone(
    mem, repo, capsys, monkeypatch
):
    path = add_worktree(repo, "work")
    monkeypatch.chdir(path)
    fact, _ = _add(capsys, "--short")
    _commit(path, "a")
    monkeypatch.chdir(repo)
    git(repo, "merge", "-q", "--no-ff", "--no-edit", "work")
    assert _retired() == []
    git(repo, "worktree", "remove", str(path))
    git(repo, "branch", "-qD", "work")
    assert _retired() == [fact]


def test_a_renamed_branch_stays_open_and_ends_when_its_new_name_is_gone(mem, repo, capsys):
    git(repo, "switch", "-qc", "old")
    fact, _ = _add(capsys, "--short")
    _commit(repo, "a")
    git(repo, "branch", "-m", "old", "new")
    git(repo, "switch", "-q", "main")
    assert _retired() == []
    _merge_and_delete(repo, "new")
    assert _retired() == [fact]


def test_another_clone_ends_only_the_branch_whose_recorded_tip_is_in_the_base(
    mem, repo, capsys, remote, tmp_path, monkeypatch
):
    git(repo, "switch", "-qc", "work")
    _commit(repo, "a")
    fact, _ = _add(capsys, "--short")
    _merge_and_delete(repo, "work")
    git(repo, "push", "-q", "origin", "main")
    git(repo, "switch", "-qc", "local-only")
    _commit(repo, "b")
    _add(capsys, "--short")
    fresh = tmp_path / "fresh"
    git(tmp_path, "clone", "-q", str(remote), str(fresh))
    monkeypatch.chdir(fresh)
    monkeypatch.setenv("MEMORY_DIR", str(mem))
    assert _retired() == [fact]


def test_tidy_records_a_later_branch_once_and_then_the_note_can_end(mem, repo, capsys):
    fact, _ = _add(capsys, "--until-merged", "later")
    git(repo, "switch", "-qc", "later")
    _commit(repo, "a")
    tip = git(repo, "rev-parse", "later").strip()
    assert main(["tidy", "--auto", "--dry-run"]) == 0
    assert "branch_tip" not in _memory().fact(fact)
    assert main(["tidy", "--auto"]) == 0
    assert main(["tidy", "--auto"]) == 0
    state = _memory().fact(fact)
    assert state["branch_tip"] == tip
    assert state["status"] == "active"
    assert len(state["history"]) == 1
    capsys.readouterr()
    assert main(["show", fact]) == 0
    assert f"branch tip {tip}" in capsys.readouterr().out
    _merge_and_delete(repo, "later")
    assert _retired() == [fact]


def test_the_session_report_mode_also_records_a_branch(mem, repo, capsys):
    fact, _ = _add(capsys, "--until-merged", "later")
    git(repo, "branch", "later")
    autotidy.report(_memory())
    assert "branch_tip" in _memory().fact(fact)


def test_a_rule_until_merged_stops_loading_when_its_branch_ends(mem, repo, capsys):
    git(repo, "switch", "-qc", "work")
    fact, _ = _add(capsys, "--kind", "rule", "--until-merged", "work")
    _commit(repo, "a")
    capsys.readouterr()
    assert main(["load", "--budget", "0"]) == 0
    assert fact in capsys.readouterr().out
    _merge_and_delete(repo, "work", "--squash")
    assert main(["load", "--budget", "0"]) == 0
    assert fact not in capsys.readouterr().out


def test_a_bad_tip_is_refused_by_the_schema():
    from cairnkit.schema import validate_record

    change = {"type": "change", "id": "f-1", "at": "2026-11-01T00:00:00+00:00", "writer": "w"}
    assert validate_record({**change, "branch_tip": "a" * 40}) == []
    assert validate_record({**change, "branch_tip": "not a commit"}) != []
