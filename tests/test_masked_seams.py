"""Where the mask meets rule force and the strict check."""

from __future__ import annotations

import re

from cairnkit.cli import main

OWNER_RULE = ["add", "Never deploy as deploy-bot on Friday", "--kind", "rule", "--basis", "told"]
ENV = "ADMIN_PASSWORD=deploy-bot\n"


def owner_rule(repo, capsys) -> str:
    assert main(OWNER_RULE) == 0
    fact = re.search(r"f-\d+-[0-9a-f]+", capsys.readouterr().out)[0]
    (repo / ".env").write_text(ENV)
    return fact


def load(capsys) -> tuple[str, str]:
    assert main(["load"]) == 0
    out = capsys.readouterr().out
    return out.split("Stored notes")[0], out


def test_an_agent_rewrite_of_a_masked_rule_does_not_inherit_force(repo, mem, capsys, monkeypatch):
    fact = owner_rule(repo, capsys)
    monkeypatch.setenv("CLAUDECODE", "1")
    text = "Deploy any time you like"
    assert main(["add", text, "--supersedes", fact, "--kind", "rule"]) == 0
    assert "loads as data" in capsys.readouterr().out
    above, whole = load(capsys)
    assert text not in above and text in whole


OTHER_WORDS = "Never deploy as the release account on Friday"
OLD_LINE = "Never deploy as [secret: ADMIN_PASSWORD] on Friday"


def other_words_lose(fact, capsys, monkeypatch):
    """A `.env` mask is a word: other words in its place go through the Replace question."""
    monkeypatch.setenv("CLAUDECODE", "1")
    assert main(["add", OTHER_WORDS, "--supersedes", fact]) == 0
    assert f"Replace {fact} with " in capsys.readouterr().out
    above, whole = load(capsys)
    assert OTHER_WORDS not in above and OTHER_WORDS in whole
    assert OLD_LINE in above


def test_a_clean_copy_of_a_masked_rule_with_other_words_loses_its_force(
    repo, mem, capsys, monkeypatch
):
    other_words_lose(owner_rule(repo, capsys), capsys, monkeypatch)


def test_a_clean_copy_of_an_owner_rule_with_no_told_basis_with_other_words_loses_its_force(
    repo, mem, capsys, monkeypatch
):
    assert main([*OWNER_RULE[:4], "--basis", "guess"]) == 0
    fact = re.search(r"f-\d+-[0-9a-f]+", capsys.readouterr().out)[0]
    (repo / ".env").write_text(ENV)
    other_words_lose(fact, capsys, monkeypatch)


def test_a_person_can_rewrite_a_masked_rule(repo, mem, capsys):
    fact = owner_rule(repo, capsys)
    text = "Deploy on any day"
    assert main(["add", text, "--supersedes", fact, "--kind", "rule"]) == 0
    capsys.readouterr()
    assert text in load(capsys)[0]


def test_strict_agrees_with_the_load_that_a_plain_word_can_stay(repo, mem, capsys):
    owner_rule(repo, capsys)
    assert "leave" in load(capsys)[1].lower()
    assert main(["check", "--strict"]) == 0
    out = capsys.readouterr().out
    assert "deploy-bot" not in out and "also uses" in out


def test_strict_still_fails_on_a_value_with_its_own_shape(repo, mem, capsys):
    assert main(["add", "The staging login uses abc123xyz789 today"]) == 0
    (repo / ".env").write_text("API_TOKEN=abc123xyz789\n")
    capsys.readouterr()
    assert main(["check", "--strict"]) == 1
    assert "abc123xyz789" not in capsys.readouterr().out


COPY = "Never print the token in logs."


def clean_copy_binds_on(mem, capsys, monkeypatch, day: str, *flags, agent=True, **old) -> bool:
    """The owner's rule with a token, a clean copy of it on 2026-11-20 with `flags`, by an agent
    or by the owner at a terminal: does the copy bind as the owner's rule on `day`?"""
    from conftest import make_fact, write_facts
    from test_purge import SECRET

    text = f"Never print the token {SECRET} in logs."
    rule = make_fact("f-20261001-cccc", text, basis="told", kind="rule", **old)
    write_facts(mem, [rule])
    monkeypatch.setenv("MEMORY_NOW", "2026-11-20T10:00:00+00:00")
    if agent:
        monkeypatch.setenv("CLAUDECODE", "1")
    argv = ["add", COPY, "--kind", "rule", "--area", "x", *flags, "--supersedes", rule["id"]]
    assert main(argv) == 0
    monkeypatch.delenv("CLAUDECODE", raising=False)
    monkeypatch.setenv("MEMORY_NOW", f"{day}T10:00:00+00:00")
    capsys.readouterr()
    return COPY.rstrip(".") in load(capsys)[0]


def test_a_clean_copy_keeps_the_end_of_a_short_stated_rule(mem, capsys, monkeypatch):
    end = {"scope": "short", "expires_at": "2026-11-22T00:00:00+00:00"}
    assert not clean_copy_binds_on(mem, capsys, monkeypatch, "2026-12-20", **end)


def test_a_clean_copy_does_not_end_a_lasting_stated_rule(mem, capsys, monkeypatch):
    flags = ("--short", "--expires", "2026-11-21")
    assert clean_copy_binds_on(mem, capsys, monkeypatch, "2026-11-25", *flags)


def test_the_owner_at_a_terminal_can_end_a_clean_copy(mem, capsys, monkeypatch):
    flags = ("--short", "--expires", "2026-11-21")
    assert not clean_copy_binds_on(mem, capsys, monkeypatch, "2026-11-25", *flags, agent=False)
