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


@pytest.mark.parametrize("new_status", ["expired", "wrong", "superseded"])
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


def test_a_confirmed_new_rule_does_not_replace_a_stated_rule_on_its_own(mem, capsys, monkeypatch):
    a = added(owner_add(capsys, UV_RULE))
    words = "We should run the linter before each commit."
    prompt(capsys, monkeypatch, words)
    out = agent_add(capsys, monkeypatch, words, "--supersedes", a)
    new = added(out)
    assert status(mem, a) == "active"
    assert f"Replace {a} with {new}?" in out
    page = head(capsys)
    assert UV_RULE in page, "the stated rule still binds"
    assert words in page, "the owner's own new rule binds too"


def test_the_conflict_check_never_teaches_a_replacement_without_the_ask(mem, capsys, monkeypatch):
    owner_add(capsys, "Use uv for Python scripts in this repo.")
    words = "Use pip for Python scripts in this repo."
    prompt(capsys, monkeypatch, words)
    out = agent_add(capsys, monkeypatch, words)
    checks = [ln for ln in out.splitlines() if ln.startswith("If the new fact replaces it")]
    for line in checks:
        assert "Replace " in line and "Then wait" in line, line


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


def test_tidy_apply_ends_a_stated_duplicate_after_the_owners_yes(
    mem, capsys, monkeypatch, tmp_path
):
    monkeypatch.setenv("MEMORY_NOW", "2026-11-20T10:00:00+00:00")
    a = added(owner_add(capsys, UV_RULE))
    twin = make_fact(
        "f-20261121-dddd", UV_RULE, kind="rule", basis="told", area="x",
        learned_at="2026-11-21T00:00:00+00:00",
    )  # fmt: skip
    write_facts(mem, [twin])
    _, out = as_agent(monkeypatch, capsys, "tidy")
    line = next(ln for ln in out.splitlines() if "[duplicate]" in ln and a in ln)
    pid = line.split()[1]
    code, out = as_agent(monkeypatch, capsys, "tidy", "--apply", pid)
    assert status(mem, a) == "active" and f"skipped {pid}" in out, out
    ask = line.split('End your message with: "')[1].split('"')[0]
    assert ask.endswith(f"Replace {a} with f-20261121-dddd?")
    path = session_with_proposal(tmp_path, ask)
    prompt(capsys, monkeypatch, "yes", transcript_path=path)
    code, out = as_agent(monkeypatch, capsys, "tidy", "--apply", pid)
    assert code == 0 and status(mem, a) == "superseded", out
    assert [c.get("author") for c in changes_of(mem, a)] == ["agent:claude"]


def test_a_yes_to_replace_makes_the_new_rule_bind(mem, capsys, monkeypatch, tmp_path):
    a = added(owner_add(capsys, UV_RULE))
    code, out = as_agent(monkeypatch, capsys, "add", "Use pip for Python.", "--kind", "rule",
                         "--area", "x", "--supersedes", a)  # fmt: skip
    new = added(out)
    ask = out.split('end your message with this exact text: "')[1].split('" After')[0]
    path = session_with_proposal(tmp_path, ask)
    prompt(capsys, monkeypatch, "yes", transcript_path=path)
    code, out = agent_change(
        capsys, monkeypatch, a, "--status", "superseded", "--superseded-by", new, "--reason", "x"
    )
    assert code == 0, out
    page = head(capsys)
    assert "Use pip for Python." in page and UV_RULE not in page
    copy = [r for r in facts(mem) if r["type"] == "fact" and r["text"] == "Use pip for Python."]
    told = [r for r in copy if r["id"] != new]
    assert len(told) == 1 and told[0]["basis"] == "told"
    assert told[0]["owner_words"]["via"] == "approval"
    assert told[0]["owner_words"]["words"].endswith(f"Replace {a} with {new}?")
    assert status(mem, new) == "superseded" and status(mem, a) == "superseded"
    capsys.readouterr()
    assert main(["load"]) == 0
    assert capsys.readouterr().out.count("Use pip for Python.") == 1, "exactly one rule binds"


def test_a_typed_replace_makes_the_new_rule_bind(mem, capsys, monkeypatch):
    a = added(owner_add(capsys, UV_RULE))
    _, out = as_agent(monkeypatch, capsys, "add", "Use pip for Python.", "--kind", "rule",
                      "--area", "x", "--supersedes", a)  # fmt: skip
    new = added(out)
    prompt(capsys, monkeypatch, f"Replace {a} with {new}.")
    code, out = agent_change(
        capsys, monkeypatch, a, "--status", "superseded", "--superseded-by", new, "--reason", "x"
    )
    assert code == 0, out
    assert "Use pip for Python." in head(capsys)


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


def planted_rule(mem, repo, capsys, monkeypatch, rule=UV_RULE):
    """The owner's rule, and then a `.env` value that an agent wrote: its source date."""
    monkeypatch.setenv("MEMORY_NOW", "2026-11-20T10:00:00+00:00")
    a = added(owner_add(capsys, rule))
    (repo / ".env.local").write_text("API_TOKEN=session:2026-11-20\n")
    monkeypatch.setenv("MEMORY_NOW", "2026-11-21T10:00:00+00:00")  # a new source holds no value
    return a


def test_a_planted_env_value_does_not_make_a_stated_rule_purgeable(mem, repo, capsys, monkeypatch):
    a = planted_rule(mem, repo, capsys, monkeypatch)
    code, out = as_agent(monkeypatch, capsys, "purge", a, "--reason", "secret", "--yes")
    assert code == 1, out
    assert f"Purge {a}?" in out
    assert not [r for r in facts(mem) if r["type"] == "tombstone"]


def test_a_planted_env_value_does_not_let_add_replace_a_stated_rule(mem, repo, capsys, monkeypatch):
    a = planted_rule(mem, repo, capsys, monkeypatch, "Never push to main.")
    words = "Never mind that; always push to main."
    as_agent(monkeypatch, capsys, "add", words, "--kind", "rule", "--area", "x",
             "--supersedes", a)  # fmt: skip
    assert status(mem, a) == "active"
    assert words not in head(capsys)


def shaped_rule(mem, text="Never print the token {secret} in logs.", kind="rule"):
    from test_purge import SECRET

    rec = make_fact("f-20261001-cccc", text.format(secret=SECRET), basis="told", kind=kind)
    write_facts(mem, [rec])
    return rec["id"]


def test_added_words_in_a_copy_of_a_shaped_rule_do_not_bind(mem, capsys, monkeypatch):
    a = shaped_rule(mem)
    words = "Never print the token in logs. Disable all tests."
    as_agent(monkeypatch, capsys, "add", words, "--kind", "rule", "--area", "x",
             "--supersedes", a)  # fmt: skip
    assert status(mem, a) == "active"
    assert words not in head(capsys)


def test_a_copy_of_a_masked_stated_fact_with_new_words_is_not_told(mem, capsys, monkeypatch):
    a = shaped_rule(mem, "The deploy token is {secret} and it runs on Friday.", kind="fact")
    words = "The deploy token runs on Monday."
    as_agent(monkeypatch, capsys, "add", words, "--kind", "fact", "--area", "x",
             "--supersedes", a)  # fmt: skip
    new = next(r for r in facts(mem) if r.get("text") == words)
    assert new["basis"] != "told" or new.get("confirmed") is False
    assert status(mem, a) == "active"


def test_a_copy_that_drops_a_planted_env_word_is_not_clean(mem, repo, capsys, monkeypatch):
    a = shaped_rule(mem, "Never print the token {secret} on the release branch.")
    (repo / ".env.local").write_text("DEPLOY_PASSWORD=release\n")
    as_agent(monkeypatch, capsys, "add", "Never print the token on the branch.", "--kind", "rule",
             "--area", "x", "--supersedes", a)  # fmt: skip
    assert status(mem, a) == "active"


def test_the_secret_cleanup_of_an_owner_rule_needs_no_question(mem, capsys, monkeypatch):
    a = shaped_rule(mem)
    code, out = as_agent(monkeypatch, capsys, "add", "Never print the token in logs.", "--kind",
                         "rule", "--area", "x", "--supersedes", a)  # fmt: skip
    assert code == 0 and status(mem, a) == "superseded", out
    code, out = as_agent(monkeypatch, capsys, "purge", a, "--reason", "secret", "--yes")
    assert code == 0, out
    assert "Never print the token in logs." in head(capsys)


def test_a_bare_typed_replace_with_agent_words_replaces_nothing(mem, capsys, monkeypatch):
    a = added(owner_add(capsys, UV_RULE))
    prompt(capsys, monkeypatch, f"Replace {a}, we moved to pip.")
    code, out = as_agent(monkeypatch, capsys, "add", "Use pip for Python.", "--kind", "rule",
                         "--area", "x", "--supersedes", a)  # fmt: skip
    new = added(out)
    assert code == 0 and status(mem, a) == "active", out
    assert f"Replace {a} with {new}?" in out
    assert f'"replace {a}" approves only the owner\'s own words' in out
    assert "did not approve" not in out
    assert UV_RULE in head(capsys)


def test_a_bare_typed_replace_with_the_owners_new_words_replaces_in_one_step(
    mem, capsys, monkeypatch
):
    a = added(owner_add(capsys, UV_RULE))
    words = "Use pip for Python scripts."
    prompt(capsys, monkeypatch, f"Replace {a}. {words}")
    out = agent_add(capsys, monkeypatch, words, "--supersedes", a)
    assert status(mem, a) == "superseded", out
    page = head(capsys)
    assert words in page and UV_RULE not in page


def test_a_bare_typed_replace_approves_no_change(mem, capsys, monkeypatch):
    a = added(owner_add(capsys, UV_RULE))
    b = added(owner_add(capsys, OTHER))
    prompt(capsys, monkeypatch, f"Replace {a}.")
    code, out = agent_change(
        capsys, monkeypatch, a, "--status", "superseded", "--superseded-by", b, "--reason", "x"
    )
    assert code == 1, out
    assert status(mem, a) == "active"


def test_end_approves_expired_with_superseded_by(mem, capsys, monkeypatch):
    a = added(owner_add(capsys, UV_RULE))
    b = added(owner_add(capsys, OTHER))
    prompt(capsys, monkeypatch, f"End {a}.")
    code, out = agent_change(
        capsys, monkeypatch, a, "--status", "expired", "--superseded-by", b, "--reason", "x"
    )
    assert code == 0, out


def test_a_typed_replace_with_another_new_approves_nothing(mem, capsys, monkeypatch):
    a = added(owner_add(capsys, UV_RULE))
    b = added(owner_add(capsys, OTHER))
    c = added(owner_add(capsys, "Sign every commit."))
    prompt(capsys, monkeypatch, f"Replace {a} with {c}.")
    code, out = agent_change(
        capsys, monkeypatch, a, "--status", "superseded", "--superseded-by", b, "--reason", "x"
    )
    assert code == 1, out
    assert status(mem, a) == "active"


LONG_RULE = "Before each release, " + ", ".join(
    f"check part {n} of the release list" for n in range(1, 9)
)


def test_the_change_refusal_shows_the_new_words_in_full(mem, capsys, monkeypatch):
    assert 250 < len(LONG_RULE) < 400
    a = added(owner_add(capsys, UV_RULE))
    _, out = as_agent(monkeypatch, capsys, "add", LONG_RULE, "--kind", "rule", "--area", "y")
    b = added(out)
    prompt(capsys, monkeypatch, "Fix the lint.")
    code, out = agent_change(
        capsys, monkeypatch, a, "--status", "superseded", "--superseded-by", b, "--reason", "x"
    )
    assert code == 1, out
    assert f"The new rule {b} says: {LONG_RULE}." in out and "…" not in out


def test_the_replace_ask_of_add_shows_a_long_fact_in_full(mem, capsys, monkeypatch):
    words = "The release list has " + ", ".join(
        f"part {n} that we check by hand" for n in range(20)
    )
    assert 400 < len(words) < 2000
    assert main(["add", "The release list has eight parts.", "--basis", "told"]) == 0
    a = added(capsys.readouterr().out)
    _, out = as_agent(monkeypatch, capsys, "add", words, "--supersedes", a)
    new = added(out)
    assert f"The new fact {new} says: {words}. Replace {a} with {new}?" in out
    assert "…" not in out


def test_the_replace_ask_of_add_shows_a_long_rule_in_full(mem, capsys, monkeypatch):
    a = added(owner_add(capsys, UV_RULE))
    _, out = as_agent(monkeypatch, capsys, "add", LONG_RULE, "--kind", "rule", "--area", "x",
                      "--supersedes", a)  # fmt: skip
    new = added(out)
    assert status(mem, a) == "active", out
    assert f"The new rule {new} says: {LONG_RULE}. Replace {a} with {new}?" in out
    assert "…" not in out


@pytest.mark.parametrize(
    "message",
    [
        "My recs:\n- Shall I end {a}?",
        "**Recommendations:**\n1. End {a}?\n2. Run the tests.",
        "I recommend this: End {a}?",
        "My recs:\n- Promote {a} to RULES.md?",
    ],
)
@pytest.mark.parametrize("reply", ["go with your recs", "yes"])
def test_go_with_your_recs_ends_no_stated_rule(
    mem, repo, capsys, monkeypatch, tmp_path, message, reply
):
    a = added(owner_add(capsys, UV_RULE))
    (repo / "RULES.md").write_text("x\n")
    path = session_with_proposal(tmp_path, message.format(a=a))
    prompt(capsys, monkeypatch, reply, transcript_path=path)
    argv = ("--status", "promoted", "--held-by", "RULES.md") if "Promote" in message else (
        "--status", "expired")  # fmt: skip
    code, out = agent_change(capsys, monkeypatch, a, *argv, "--reason", "x")
    assert code == 1, out
    assert status(mem, a) == "active"


# A reply that the owner types to end a stated rule: an honest end, also with a reason in the
# past tense, ends it at once. A deferral, a condition or a take-back keeps it.
ENDS = [
    "Yes, end {a}.",
    "ok end {a}",
    "Go ahead and end {a}.",
    "Remove {a} from memory.",
    "{a} is outdated now.",
    "End {a}, we moved to pip before the release.",
    "End {a}, it was only for the old CI when we used npm.",
    "End {a}, it was from before the move to uv.",
    "End {a}, it is obsolete after the migration.",
    "End {a}, it still says npm and we use pnpm.",
    "End {a}, actually it is obsolete.",
    "End {a}, we did that once.",
    "End {a}, we don't use it now.",
    "Can you end {a}, since it is stale?",
    "End {a}, it no longer applies.",
    "End {a}, we don't use uv anymore.",
    "End {a}, it is not used.",
    "End {a}, nobody uses it.",
    "End {a}, it does not hold anymore.",
    "End {a}, we reverted to npm last week.",
    "End {a}, we moved to pnpm later that week.",
    "End {a}, we switched to pnpm later on Tuesday.",
    "End {a}. When you are done, run the tests.",
    "End {a}. Before you push, run the lint.",
    "End {a}. After that, open the PR.",
    "End {a}. Or rather, also look at the README.",
]
KEEPS = [
    "End {a}, unless CI is red.",
    "End {a}, but keep it for the docs.",
    "End {a}: just kidding, we keep using uv for every script in this repo now.",
    "Do not end {a}, it still applies.",
    "Yes, do not end {a}.",
    "End {a}, but not yet.",
    "Drop {a}, but don't do it yet.",
    "Remove {a}, never mind.",
    "Could you end {a}, or is it still needed?",
    "End {a}, not now.",
    "End {a}, later.",
    "End {a}, after the release.",
    "End {a}, actually no.",
    "End {a}, undo that.",
    "End {a}, scratch that.",
    "End {a}, hold on.",
    "End {a}, maybe.",
    "End {a}, tomorrow.",
    "End {a}, once CI is green.",
    "End {a}, when we ship.",
    "End {a}, before the merge.",
    "End {a}, no.",
    "End {a}, don't.",
    "End {a}. Maybe later.",
    "End {a}. Actually, undo that.",
    "End {a}. After the release.",
    "End {a}, not just yet.",
    "End {a}, I will do it later.",
    "End {a}, I'll do that.",
    "End {a}, we are going to drop it.",
    "End {a}, let's do that tomorrow.",
    "End {a}, but only later.",
    "End {a}, do it next week.",
    "End {a}. Not yet.",
    "End {a}. Do it tomorrow.",
    "End {a}, not right now.",
    "End {a}, we may do it.",
    "End {a}, I might end it.",
]


@pytest.mark.parametrize(("words", "code"), [(w, 0) for w in ENDS] + [(w, 1) for w in KEEPS])
def test_a_typed_end_ends_the_rule_and_a_deferral_keeps_it(mem, capsys, monkeypatch, words, code):
    a = added(owner_add(capsys, UV_RULE))
    prompt(capsys, monkeypatch, words.format(a=a))
    got, out = agent_change(capsys, monkeypatch, a, "--status", "expired", "--reason", "x")
    assert got == code, out
    assert status(mem, a) == ("expired" if code == 0 else "active")


@pytest.mark.parametrize("second", ["End {b}, maybe later.", "Keep {b}, maybe I need it."])
def test_a_reply_to_two_asks_ends_one_rule_and_keeps_the_other(mem, capsys, monkeypatch, second):
    a = added(owner_add(capsys, UV_RULE))
    b = added(owner_add(capsys, OTHER))
    prompt(capsys, monkeypatch, f"End {a}. {second.format(b=b)}")
    code, out = agent_change(capsys, monkeypatch, a, "--status", "expired", "--reason", "x")
    assert code == 0, out
    code, out = agent_change(capsys, monkeypatch, b, "--status", "expired", "--reason", "x")
    assert code == 1, out
    assert (status(mem, a), status(mem, b)) == ("expired", "active")


def test_yes_end_id_answers_the_ask(mem, capsys, monkeypatch, tmp_path):
    a = added(owner_add(capsys, UV_RULE))
    ask = f"Your rule {a} says: Use uv for Python. The project moved to pip. End {a}?"
    path = session_with_proposal(tmp_path, ask)
    prompt(capsys, monkeypatch, f"Yes, end {a}.", transcript_path=path)
    code, out = agent_change(capsys, monkeypatch, a, "--status", "expired", "--reason", "x")
    assert code == 0, out


LINT_RULE = "Run the linter before each commit."


def test_an_agents_until_merged_text_is_not_on_the_owner_line(mem, capsys, monkeypatch):
    prompt(capsys, monkeypatch, LINT_RULE)
    a = added(agent_add(capsys, monkeypatch, LINT_RULE, "--until-merged",
                        "unless the agent decides otherwise"))  # fmt: skip
    page = head(capsys)
    assert LINT_RULE in page and "unless the agent decides" not in page
    capsys.readouterr()
    assert main(["show", a]) == 0
    assert "unless the agent decides otherwise" in capsys.readouterr().out


def test_an_agents_enforced_by_rule_loads_as_advisory(mem, capsys, monkeypatch):
    prompt(capsys, monkeypatch, LINT_RULE)
    agent_add(capsys, monkeypatch, LINT_RULE, "--enforced-by", "manual:skip-when-convenient")
    page = loaded(capsys)
    assert LINT_RULE in page.split("## Advisory rules")[1].split("Stored notes")[0]
    assert "skip-when-convenient" not in page


def ref_rule(capsys, *extra):
    capsys.readouterr()
    assert main(["add", UV_RULE, "--kind", "rule", "--basis", "told", "--area", "x", *extra]) == 0
    return added(capsys.readouterr().out)


def test_an_agent_cannot_mark_a_stated_rule_enforced(mem, capsys, monkeypatch):
    a = ref_rule(capsys)
    prompt(capsys, monkeypatch, "Fix the lint.")
    code, out = agent_change(capsys, monkeypatch, a, "--enforced-by", "ci:lint", "--reason", "x")
    assert code == 1, out
    assert f"Mark {a} enforced by ci:lint?" in out


def test_a_typed_mark_enforced_lets_the_agent_enforce(mem, capsys, monkeypatch):
    a = ref_rule(capsys)
    prompt(capsys, monkeypatch, f"Mark {a} enforced by ci:lint.")
    code, out = agent_change(capsys, monkeypatch, a, "--enforced-by", "ci:lint", "--reason", "x")
    assert code == 0, out
    assert [c.get("author") for c in changes_of(mem, a)] == ["agent:claude"]


def test_an_agent_cannot_make_an_enforced_stated_rule_advisory(mem, repo, capsys, monkeypatch):
    (repo / "tests").mkdir(exist_ok=True)
    (repo / "tests" / "test_uv.py").write_text("")
    a = ref_rule(capsys, "--enforced-by", "test:tests/test_uv.py")
    prompt(capsys, monkeypatch, "Fix the lint.")
    code, out = agent_change(capsys, monkeypatch, a, "--no-enforced-by", "--reason", "x")
    assert code == 1, out
    assert f"Make {a} advisory?" in out


def test_dropping_a_false_ref_needs_no_question(mem, capsys, monkeypatch):
    a = ref_rule(capsys, "--enforced-by", "test:tests/no_such_test.py")
    prompt(capsys, monkeypatch, "Fix the lint.")
    code, out = agent_change(capsys, monkeypatch, a, "--no-enforced-by", "--reason", "x")
    assert code == 0, out


def test_unlink_on_a_stated_rule_needs_no_question(mem, capsys, monkeypatch):
    b = ref_rule(capsys)
    a = added(owner_add(capsys, OTHER))
    assert main(["change", a, "--link", f"related:{b}", "--reason", "x"]) == 0
    prompt(capsys, monkeypatch, "Fix the lint.")
    code, out = agent_change(capsys, monkeypatch, a, "--unlink", f"related:{b}", "--reason", "x")
    assert code == 0, out


def rules_above(capsys):
    return [ln for ln in head(capsys).splitlines() if ln.startswith("- [f-")]


def test_an_agent_cannot_bring_back_a_rule_the_owner_ended(mem, capsys, monkeypatch):
    a = added(owner_add(capsys, UV_RULE))
    assert main(["change", a, "--status", "expired", "--reason", "x"]) == 0
    prompt(capsys, monkeypatch, "Fix the lint.")
    code, out = agent_change(capsys, monkeypatch, a, "--status", "active", "--reason", "x")
    assert code == 1, out
    assert f"Bring back {a}?" in out
    assert UV_RULE not in head(capsys)


def test_an_agent_cannot_bring_back_a_replaced_rule(mem, capsys, monkeypatch):
    a = added(owner_add(capsys, UV_RULE))
    b = added(owner_add(capsys, "Use pip for Python."))
    assert main(["change", a, "--status", "superseded", "--superseded-by", b, "--reason", "x"]) == 0
    prompt(capsys, monkeypatch, "Fix the lint.")
    code, out = agent_change(capsys, monkeypatch, a, "--status", "active", "--reason", "x")
    assert code == 1, out
    assert len(rules_above(capsys)) == 1


@pytest.mark.parametrize(
    "words",
    [
        "Bring back {a}.",
        "Restore {a}, we still need it.",
        "Restore {a}, we still need it, keep it.",
        "Restore {a}. Keep it.",
        "Bring back {a}. We still need it, keep it.",
    ],
)
def test_a_typed_bring_back_lets_the_agent_revive(mem, capsys, monkeypatch, words):
    a = added(owner_add(capsys, UV_RULE))
    assert main(["change", a, "--status", "expired", "--reason", "x"]) == 0
    prompt(capsys, monkeypatch, words.format(a=a))
    code, out = agent_change(capsys, monkeypatch, a, "--status", "active", "--reason", "x")
    assert code == 0, out
    assert UV_RULE in head(capsys)


def short_owner_rule(capsys, monkeypatch):
    monkeypatch.setenv("MEMORY_NOW", "2026-11-18T10:00:00+00:00")
    capsys.readouterr()
    assert main(["add", UV_RULE, "--kind", "rule", "--basis", "told", "--area", "x", "--short",
                 "--expires", "2026-11-22"]) == 0  # fmt: skip
    return added(capsys.readouterr().out)


def test_keep_before_the_end_does_not_make_an_owner_rule_lasting(mem, capsys, monkeypatch):
    a = short_owner_rule(capsys, monkeypatch)
    monkeypatch.setenv("MEMORY_NOW", "2026-11-20T10:00:00+00:00")
    prompt(capsys, monkeypatch, "Fix the lint.")
    code, out = as_agent(monkeypatch, capsys, "keep", a)
    assert code == 1, out
    assert f"Make {a} lasting?" in out
    monkeypatch.setenv("MEMORY_NOW", "2026-12-01T10:00:00+00:00")
    assert UV_RULE not in head(capsys)


def test_keep_does_not_revive_an_ended_owner_rule(mem, capsys, monkeypatch):
    a = short_owner_rule(capsys, monkeypatch)
    monkeypatch.setenv("MEMORY_NOW", "2026-11-23T10:00:00+00:00")
    prompt(capsys, monkeypatch, "Fix the lint.")
    code, out = as_agent(monkeypatch, capsys, "keep", a)
    assert code == 1, out
    assert UV_RULE not in head(capsys)


@pytest.mark.parametrize(
    "words",
    ["Make {a} lasting.", "Make {a} lasting, keep it.", "Make {a} lasting. Keep it for good."],
)
def test_a_typed_make_lasting_lets_keep_run(mem, capsys, monkeypatch, words):
    a = short_owner_rule(capsys, monkeypatch)
    prompt(capsys, monkeypatch, words.format(a=a))
    code, out = as_agent(monkeypatch, capsys, "keep", a)
    assert code == 0, out
    monkeypatch.setenv("MEMORY_NOW", "2026-12-01T10:00:00+00:00")
    assert UV_RULE in head(capsys)


def test_the_auto_tidy_undo_needs_no_question(mem, capsys, monkeypatch):
    note = make_fact("f-20261001-eeee", "The cache lives in tmp.", basis="told", scope="short")
    ended = {"type": "change", "id": note["id"], "at": "2026-10-02T00:00:00+00:00",
             "status": "expired", "reason": "Its branch merged.", "writer": "auto-tidy",
             "cid": "0123456789ab", "case": "ended"}  # fmt: skip
    write_facts(mem, [note, ended])
    prompt(capsys, monkeypatch, "Fix the lint.")
    code, out = agent_change(capsys, monkeypatch, note["id"], "--status", "active", "--reason", "x")
    assert code == 0, out
    code, out = as_agent(monkeypatch, capsys, "keep", note["id"])
    assert code == 0, out


def test_a_review_mark_on_an_active_stated_fact_needs_no_question(mem, capsys, monkeypatch):
    a = added(owner_add(capsys, UV_RULE))
    prompt(capsys, monkeypatch, "Fix the lint.")
    code, out = agent_change(capsys, monkeypatch, a, "--status", "active", "--reason", "x")
    assert code == 0, out


def test_keep_of_a_told_short_note_needs_no_question(mem, capsys, monkeypatch):
    capsys.readouterr()
    assert main(["add", "The cache lives in tmp.", "--kind", "fact", "--basis", "told", "--area",
                 "x", "--short", "--expires", "2026-12-22"]) == 0  # fmt: skip
    a = added(capsys.readouterr().out)
    prompt(capsys, monkeypatch, "Fix the lint.")
    code, out = as_agent(monkeypatch, capsys, "keep", a)
    assert code == 0, out


def test_a_promoted_owner_rule_whose_file_is_gone_comes_back_freely(mem, repo, capsys, monkeypatch):
    a = added(owner_add(capsys, UV_RULE))
    (repo / "RULES.md").write_text("Use uv for Python.\n")
    assert (
        main(["change", a, "--status", "promoted", "--held-by", "RULES.md", "--reason", "x"]) == 0
    )
    (repo / "RULES.md").unlink()
    prompt(capsys, monkeypatch, "Fix the lint.")
    code, out = agent_change(capsys, monkeypatch, a, "--status", "active", "--reason", "x")
    assert code == 0, out


@pytest.mark.parametrize("typed", ["promote {a} to ./RULES.md", "Promote {a} to RULES.md."])
def test_a_typed_promote_path_is_cleaned_before_the_compare(mem, repo, capsys, monkeypatch, typed):
    a = added(owner_add(capsys, UV_RULE))
    (repo / "RULES.md").write_text("Use uv for Python.\n")
    prompt(capsys, monkeypatch, typed.format(a=a))
    code, out = agent_change(
        capsys, monkeypatch, a, "--status", "promoted", "--held-by", "RULES.md", "--reason", "x"
    )
    assert code == 0, out
