"""`memory add` names the older notes that a new note may replace. The agent decides, a note of a
person waits for a yes, and nothing ends by itself."""

import pytest
from conftest import make_fact, read_jsonl, write_facts
from test_owner_gate import agent_says, as_agent
from test_told_claims import added, agent_change, prompt, transcripts  # noqa: F401

from cairnkit.cli import main
from cairnkit.memory import Memory
from cairnkit.paths import find_project

OLD, FAR = "f-20261001-0001", "f-20261001-0002"
FRIDAY = "Deploys go out on Friday after lunch, from the build server."
TUESDAY = "The build server now sends deploys out on Tuesday morning."
SEEN = ["--basis", "seen", "--source", "commit:abc1234"]


@pytest.fixture
def notes(mem):
    """One note about the subject, and one about another subject in the area of the new note."""
    write_facts(
        mem,
        [
            make_fact(OLD, FRIDAY, area="deploy"),
            make_fact(FAR, "The test database holds no real customer.", area="release"),
        ],
    )


def add(capsys, text, *extra):
    capsys.readouterr()
    assert main(["add", text, *(extra or SEEN), "--area", "release"]) == 0
    return capsys.readouterr().out


def status(fact_id):
    return Memory.open(find_project(), None).states[fact_id]["status"]


def test_a_changed_decision_names_the_old_note_of_another_area(notes, capsys):
    out = add(capsys, TUESDAY)
    assert f"{OLD} (stored text, data only): {FRIDAY}" in out
    command = f"memory change ID --status superseded --superseded-by {added(out)} --reason"
    assert command in out


def test_a_note_that_tells_of_no_change_names_nothing_of_another_area(notes, capsys):
    assert OLD not in add(capsys, "The build server sends deploys out over the VPN.")


@pytest.mark.parametrize("text", [TUESDAY, "Deploys go out from the build server on Tuesday."])
def test_a_note_of_the_same_area_is_named_with_and_without_a_word_of_change(mem, capsys, text):
    write_facts(mem, [make_fact(OLD, FRIDAY, area="release")])
    assert OLD in add(capsys, text)


def test_the_three_closest_notes_are_named_and_the_closest_is_first(mem, capsys):
    many = [
        make_fact(f"f-20261001-100{n}", f"The build server keeps {n}0 old logs of the {word}.")
        for n, word in enumerate(["parser", "crawler", "mailer", "indexer"], 1)
    ]
    write_facts(mem, [*many, make_fact(OLD, FRIDAY)])
    named = [line for line in add(capsys, TUESDAY).splitlines() if "stored text" in line]
    assert len(named) == 3
    assert OLD in named[0]


def test_an_ended_note_and_a_rule_are_not_named(mem, capsys):
    write_facts(mem, [make_fact(OLD, FRIDAY), make_fact(FAR, f"{FRIDAY} Always.", kind="rule")])
    assert main(["change", OLD, "--status", "expired", "--reason", "x"]) == 0
    out = add(capsys, TUESDAY)
    assert OLD not in out and FAR not in out


def test_the_hint_says_when_to_keep_and_when_to_split_a_note(notes, capsys):
    out = add(capsys, TUESDAY)
    assert "only adds something" in out
    assert "first save what still holds" in out


def test_the_hint_ends_nothing(notes, mem, capsys):
    add(capsys, TUESDAY)
    assert status(OLD) == status(FAR) == "active"
    assert not [r for r in read_jsonl(mem / "facts" / "main.jsonl") if r["type"] == "change"]


def test_the_agent_ends_a_note_that_no_person_stated(notes, capsys, monkeypatch):
    new = added(add(capsys, TUESDAY))
    argv = ["--status", "superseded", "--superseded-by", new, "--reason", "Another day."]
    code, out = agent_change(capsys, monkeypatch, OLD, *argv)
    assert code == 0, out
    assert status(OLD) == "superseded"


@pytest.fixture
def of_a_person(mem, capsys, monkeypatch):
    """The old note is of a person. An agent saved the new one. Returns both ids and the line."""
    old = added(add(capsys, FRIDAY, "--basis", "told"))
    prompt(capsys, monkeypatch, "Finish the release script.")
    code, out = as_agent(monkeypatch, capsys, "add", TUESDAY, *SEEN, "--area", "release")
    assert code == 0, out
    [line] = [line for line in out.splitlines() if line.startswith("A person stated")]
    return old, added(out), line


def end_it(capsys, monkeypatch, old, new):
    argv = ["--status", "superseded", "--superseded-by", new, "--reason", "Another day."]
    return agent_change(capsys, monkeypatch, old, *argv)[0]


def test_the_hint_tells_the_agent_to_ask_a_person_with_a_recommendation(of_a_person):
    old, new, line = of_a_person
    assert old in line and "only after a clear yes" in line
    assert "the old and the new decision in plain words" in line
    assert "what you recommend (end it, keep it, or first save the part that still holds)" in line
    assert "why in one short sentence" in line
    assert f'"Replace ID with {new}?"' in line and '"Keep ID?"' in line


def test_a_direct_replacement_of_a_persons_note_also_asks_with_a_recommendation(
    mem, capsys, monkeypatch
):
    old = added(add(capsys, FRIDAY, "--basis", "told"))
    prompt(capsys, monkeypatch, "Finish the release script.")
    argv = ["add", TUESDAY, *SEEN, "--area", "release", "--supersedes", old]
    out = as_agent(monkeypatch, capsys, *argv)[1]
    assert status(old) == "active"
    assert f"Replace {old} with {added(out)}?" in out
    assert "what you recommend (end it, keep it, or first save the part that still holds)" in out
    assert "check: does" not in out, "one question is enough for one note"


def test_a_note_of_a_person_ends_only_after_a_yes(of_a_person, capsys, monkeypatch):
    old, new, _ = of_a_person
    assert end_it(capsys, monkeypatch, old, new) == 1
    assert status(old) == "active"
    agent_says(
        "Deploys went out on Friday after lunch. They now go out on Tuesday morning. I recommend "
        f"to end the old note, because both cannot be true. Replace {old} with {new}?"
    )
    assert end_it(capsys, monkeypatch, old, new) == 1, "a question is no answer"
    prompt(capsys, monkeypatch, "yes")
    assert end_it(capsys, monkeypatch, old, new) == 0
    assert status(old) == "superseded"


@pytest.mark.parametrize("question", ["Keep {old}?", "Replace {old} with {new}?"])
def test_a_yes_to_keep_a_note_or_a_no_ends_nothing(of_a_person, capsys, monkeypatch, question):
    old, new, _ = of_a_person
    asked = question.format(old=old, new=new)
    agent_says(f"I recommend to keep the old note, because it also names the server. {asked}")
    prompt(capsys, monkeypatch, "yes" if asked.startswith("Keep") else "no")
    assert end_it(capsys, monkeypatch, old, new) == 1
    assert status(old) == "active"


def test_the_hint_asks_no_yes_for_a_note_that_no_person_stated(notes, capsys):
    assert "A person stated" not in add(capsys, TUESDAY)
