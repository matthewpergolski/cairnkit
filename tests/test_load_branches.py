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
