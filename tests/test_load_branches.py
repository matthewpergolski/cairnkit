"""Git work for one load depends on the branches it can show."""

import subprocess

from conftest import git, make_fact, write_facts

from cairnkit.cli import main
from cairnkit.load import active_states
from cairnkit.memory import Memory
from cairnkit.paths import find_project
from cairnkit.signals import lookup_facts


def git_calls(monkeypatch):
    calls = []
    run = subprocess.run

    def count(args, *rest, **kwargs):
        if args[0] == "git":
            calls.append(args)
        return run(args, *rest, **kwargs)

    monkeypatch.setattr(subprocess, "run", count)
    return calls


def test_load_skips_other_notes_but_keeps_rules_and_renames(repo, mem, monkeypatch, capsys):
    for branch in ("other", "policy"):
        git(repo, "branch", branch)
    git(repo, "switch", "-qc", "before")
    git(repo, "branch", "-m", "after")
    write_facts(
        mem,
        [
            make_fact(
                f"f-20261001-000{i}",
                f"Keep the {branch} text.",
                kind="rule" if branch == "policy" else "fact",
                scope="short",
                until_branch_merged=branch,
            )
            for i, branch in enumerate(("other", "policy", "before"))
        ],
    )
    calls = git_calls(monkeypatch)
    assert main(["load"]) == 0
    out = capsys.readouterr().out
    assert "Keep the policy text." in out and "Keep the before text." in out
    assert "Keep the other text." not in out
    assert not any("refs/heads/other" in call for call in calls)


def test_live_branch_costs_one_check_but_deleted_branch_uses_each_tip(repo, monkeypatch):
    from cairnkit.paths import DONE, OPEN, UNKNOWN, branch_reader

    landed = git(repo, "rev-parse", "HEAD").strip()
    git(repo, "switch", "-qc", "topic")
    git(repo, "commit", "--allow-empty", "-qm", "work")
    open_tip = git(repo, "rev-parse", "HEAD").strip()
    git(repo, "switch", "-q", "main")
    calls = git_calls(monkeypatch)
    read = branch_reader(repo)
    assert read("topic", landed) == OPEN
    first = len(calls)
    assert read("topic", open_tip) == OPEN
    assert len(calls) == first > 0
    git(repo, "branch", "-D", "topic")
    read = branch_reader(repo)
    assert read("topic", landed) == DONE
    assert read("topic", open_tip) == UNKNOWN


def test_health_and_load_share_one_answer_until_the_next_command(repo, mem, monkeypatch, capsys):
    git(repo, "switch", "-qc", "policy")
    git(repo, "commit", "--allow-empty", "-qm", "work")
    git(repo, "switch", "-q", "main")
    rule = make_fact(
        "f-20261001-0001",
        "Use a small patch.",
        kind="rule",
        scope="short",
        until_branch_merged="policy",
    )
    write_facts(mem, [rule])
    calls = git_calls(monkeypatch)
    assert main(["load"]) == 0
    assert rule["text"] in capsys.readouterr().out
    assert len([call for call in calls if call[:2] == ["git", "for-each-ref"]]) == 1
    compared = [call for call in calls if call[1] == "merge-base"]
    assert len(compared) == 1, "the two steps use one answer about the branch"
    git(repo, "merge", "--ff-only", "policy")
    assert main(["load"]) == 0
    assert rule["text"] not in capsys.readouterr().out


def test_load_names_the_time_limit_when_git_had_no_time_to_run(mem, capsys):
    from cairnkit import deadline

    with deadline.within(0):
        assert main(["load"]) == 0
    out = capsys.readouterr().out
    assert "time limit" in out and "which branches merged" in out
    assert "git did not answer" not in out
    assert "Run `memory load` again" not in out


def test_session_start_checks_each_branch_once_for_tidy_and_load(repo, mem, monkeypatch, capsys):
    from cairnkit.hookrun import session_start
    from cairnkit.paths import find_project

    git(repo, "switch", "-qc", "topic")
    git(repo, "commit", "--allow-empty", "-qm", "work")
    git(repo, "switch", "-q", "main")
    git(repo, "merge", "--ff-only", "topic")
    (mem / "config.toml").write_text('auto_tidy = "report"\n')
    short = {"scope": "short", "until_branch_merged": "topic"}
    note = make_fact("f-20261001-0001", "The work is ready.", **short)
    rule = make_fact("f-20261001-0002", "Keep this temporary rule.", kind="rule", **short)
    write_facts(mem, [note, rule, make_fact("f-20261001-0003", "A lasting fact.")])
    calls = git_calls(monkeypatch)
    assert session_start(find_project(repo), None, "claude", {}) == 0
    out = capsys.readouterr().out
    assert f"auto-tidy would retire 1: {note['id']}" in out
    assert "A lasting fact." in out and rule["text"] not in out
    assert len([call for call in calls if call[:2] == ["git", "for-each-ref"]]) == 1
    compared = [call for call in calls if call[1] == "merge-base"]
    assert len(compared) == 1, "the two steps use one answer about the branch"


def test_next_step_rechecks_a_branch_after_a_cut(repo):
    from cairnkit import deadline
    from cairnkit.paths import DONE, UNSURE, branch_reader, shared_branches

    git(repo, "switch", "-qc", "topic")
    git(repo, "commit", "--allow-empty", "-qm", "work")
    git(repo, "switch", "-q", "main")
    git(repo, "merge", "--ff-only", "topic")
    with shared_branches():
        with deadline.within(0):
            assert branch_reader(repo)("topic") == UNSURE
        assert branch_reader(repo)("topic") == DONE


def test_a_lookup_client_asks_nothing_about_the_notes_of_other_branches(repo, mem, monkeypatch):
    for branch in ("topic", "other"):
        git(repo, "switch", "-qc", branch, "main")
        git(repo, "commit", "--allow-empty", "-qm", f"work on {branch}")
    git(repo, "switch", "-q", "topic")
    short = {"scope": "short", "kind": "fact"}
    write_facts(
        mem,
        [
            make_fact("f-20261001-0001", "A lasting fact."),
            make_fact("f-20261001-0002", "Work here.", until_branch_merged="topic", **short),
            make_fact("f-20261001-0003", "Work there.", until_branch_merged="other", **short),
        ],
    )
    memory = Memory.open(find_project(repo), None)
    tip = git(repo, "rev-parse", "other").strip()
    calls = git_calls(monkeypatch)
    assert [s["id"] for s in lookup_facts(memory)] == ["f-20261001-0001", "f-20261001-0002"]
    assert not [call for call in calls if tip in " ".join(call)]


def test_a_filter_and_a_lookup_get_only_active_notes(repo, mem):
    """A purged note has no text, so a filter that reads the text cannot take it."""
    kept, ended, purged = (f"f-20261001-000{number}" for number in (1, 2, 3))
    ids = kept, ended, purged
    write_facts(mem, [make_fact(fact_id, f"Note {fact_id}.") for fact_id in ids])
    assert main(["change", ended, "--status", "expired", "--reason", "over"]) == 0
    assert main(["purge", purged, "--reason", "secret", "--yes"]) == 0
    memory = Memory.open(find_project(repo), None)
    assert memory.states[purged]["status"] == "purged" and "text" not in memory.states[purged]
    seen = []
    active_states(memory, lambda state: seen.append(state["id"]))
    assert seen == [kept]
    assert [state["id"] for state in lookup_facts(memory)] == [kept]
