"""Git work for one load depends on the branches it can show."""

import subprocess

from conftest import git, make_fact, write_facts

from cairnkit.cli import main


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
    assert calls.count(["git", "rev-parse", "refs/heads/policy"]) == 1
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
