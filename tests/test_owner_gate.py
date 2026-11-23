"""One owner gate: an agent moves a fact that a person stated out of active only on the owner's
approval in the session, through every writer (change, purge, add --supersedes, tidy --apply).

The cases came from the round 1 review probes of the small guard.
"""

from __future__ import annotations

import pytest
from conftest import make_fact, write_facts
from test_told_claims import (  # noqa: F401
    UV_RULE,
    added,
    agent_add,
    agent_change,
    changes_of,
    facts,
    loaded,
    owner_add,
    prompt,
    session_with_proposal,
    transcripts,
)

from cairnkit.cli import main

OTHER = "Never force push to main."


def status(mem, fid):
    found = None
    for rec in facts(mem):
        if rec["id"] == fid and rec.get("status"):
            found = rec["status"]
    return found


def as_agent(monkeypatch, capsys, *argv, session="s"):
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", session)
    capsys.readouterr()
    code = main(list(argv))
    out = capsys.readouterr()
    monkeypatch.delenv("CLAUDECODE")
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID")
    return code, out.out + out.err


def head(capsys):
    """The part of the load above the frame of stored notes: what binds."""
    return loaded(capsys).split("Stored notes")[0]


@pytest.mark.parametrize("new_status", ["expired", "wrong"])
def test_superseded_by_a_binding_fact_approves_no_change(mem, capsys, monkeypatch, new_status):
    a = added(owner_add(capsys, UV_RULE))
    b = added(owner_add(capsys, OTHER))
    prompt(capsys, monkeypatch, "Fix the lint.")
    code, out = agent_change(
        capsys, monkeypatch, a, "--status", new_status, "--superseded-by", b, "--reason", "x"
    )
    assert code == 1, out
    assert status(mem, a) == "active"
    assert f"Replace {a} with {b}?" in out or "End " in out or "Mark " in out


def test_superseded_by_a_binding_fact_promotes_nothing(mem, repo, capsys, monkeypatch):
    a = added(owner_add(capsys, UV_RULE))
    b = added(owner_add(capsys, OTHER))
    (repo / "OTHER.md").write_text("x\n")
    prompt(capsys, monkeypatch, "Fix the lint.")
    code, out = agent_change(
        capsys, monkeypatch, a, "--status", "promoted", "--held-by", "OTHER.md",
        "--superseded-by", b, "--reason", "x",
    )  # fmt: skip
    assert code == 1, out
    assert status(mem, a) == "active"


@pytest.mark.parametrize("kind_args", [("--kind", "fact"), ("--kind", "fact", "--basis", "seen")])
def test_tidy_apply_does_not_end_an_owner_rule_with_basis_seen(mem, capsys, monkeypatch, kind_args):
    capsys.readouterr()
    assert main(["add", UV_RULE, "--kind", "rule", "--basis", "seen", "--area", "x"]) == 0
    a = added(capsys.readouterr().out)
    as_agent(monkeypatch, capsys, "add", UV_RULE, *kind_args, "--area", "x")
    _, out = as_agent(monkeypatch, capsys, "tidy")
    for pid in [ln.split()[1] for ln in out.splitlines() if ln.startswith("- p-") and a in ln]:
        as_agent(monkeypatch, capsys, "tidy", "--apply", pid)
    assert status(mem, a) == "active"


def test_tidy_apply_does_not_end_an_owner_rule_that_a_newer_fact_names(mem, capsys, monkeypatch):
    capsys.readouterr()
    monkeypatch.setenv("MEMORY_NOW", "2026-11-20T10:00:00+00:00")
    assert main(["add", UV_RULE, "--kind", "rule", "--basis", "seen", "--area", "x"]) == 0
    a = added(capsys.readouterr().out)
    monkeypatch.setenv("MEMORY_NOW", "2026-11-21T10:00:00+00:00")
    as_agent(monkeypatch, capsys, "add", f"Pip is fine now; this replaces {a}.", "--kind", "fact",
             "--area", "x")  # fmt: skip
    _, out = as_agent(monkeypatch, capsys, "tidy")
    for pid in [ln.split()[1] for ln in out.splitlines() if ln.startswith("- p-")]:
        as_agent(monkeypatch, capsys, "tidy", "--apply", pid)
    assert status(mem, a) == "active"


def test_a_masked_owner_rule_is_not_replaced_by_other_words(mem, capsys, monkeypatch):
    from test_purge import SECRET

    rec = make_fact("f-20261001-cccc", f"Never print the token {SECRET} in logs.", kind="rule",
                    basis="told")  # fmt: skip
    write_facts(mem, [rec])
    as_agent(monkeypatch, capsys, "add", "Printing tokens is fine.", "--kind", "rule", "--area",
             "x", "--supersedes", "f-20261001-cccc")  # fmt: skip
    assert status(mem, "f-20261001-cccc") == "active"


def test_a_clean_copy_of_a_masked_owner_rule_replaces_it(mem, capsys, monkeypatch):
    from test_purge import SECRET

    rec = make_fact("f-20261001-cccc", f"Never print the token {SECRET} in logs.", kind="rule",
                    basis="told")  # fmt: skip
    write_facts(mem, [rec])
    code, out = as_agent(monkeypatch, capsys, "add", "Never print the token in logs.", "--kind",
                         "rule", "--area", "x", "--supersedes", "f-20261001-cccc")  # fmt: skip
    assert code == 0, out
    assert status(mem, "f-20261001-cccc") == "superseded"


@pytest.mark.parametrize(
    ("rule", "value"),
    [("Use uv for Python.", "Python"), ("Use uvforpython always.", "uvforpython")],
)
def test_a_dotenv_word_does_not_make_a_stated_rule_purgeable(
    mem, repo, capsys, monkeypatch, rule, value
):
    a = added(owner_add(capsys, rule))
    (repo / ".env").write_text(f"API_TOKEN={value}\n")
    code, out = as_agent(monkeypatch, capsys, "purge", a, "--reason", "secret", "--yes")
    assert code == 1, out
    assert f"Purge {a}?" in out
