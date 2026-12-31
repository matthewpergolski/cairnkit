"""`memory add` names the older notes that a new note may replace. The agent decides, a note of a
person waits for a yes, and nothing ends by itself."""

import pytest
from conftest import make_fact, read_jsonl, write_facts
from test_owner_gate import WAITS, agent_says, as_agent, pending
from test_told_claims import added, agent_change, prompt, transcripts  # noqa: F401

from cairnkit.cli import main
from cairnkit.clock import now
from cairnkit.memory import Memory
from cairnkit.owner_evidence import ask_span, shown
from cairnkit.paths import find_project
from cairnkit.schema import MAX_TEXT
from cairnkit.similar import possible_conflicts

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


NEAR = "The build server sends deploys out on Friday after lunch, from the big hall."
LEAD = (
    "The build server now sends deploys out on Tuesday morning, and it skips the lead's approval."
)
WAYS = {
    "hint": (FRIDAY, LEAD, ()),
    "supersedes": (FRIDAY, LEAD, ("--supersedes",)),
    "near repeat": (NEAR, NEAR.replace("big", "small"), ()),
}


@pytest.fixture(params=WAYS)
def asked(request, mem, capsys, monkeypatch):
    """An agent saves a note beside a note of a person, in each way that asks that person.
    Returns the old id, the new id, the new words and what the agent reads."""
    first, words, flags = WAYS[request.param]
    old = added(add(capsys, first, "--basis", "told"))
    prompt(capsys, monkeypatch, "Finish the release script.")
    argv = ["add", words, *SEEN, "--area", "release", *(x for flag in flags for x in (flag, old))]
    code, out = as_agent(monkeypatch, capsys, *argv)
    assert code == 0, out
    return old, added(out), words, out


def end_it(capsys, monkeypatch, old, new):
    argv = ["--status", "superseded", "--superseded-by", new, "--reason", "Another day."]
    return agent_change(capsys, monkeypatch, old, *argv)[0]


def exact_texts(out):
    """The texts that the agent copies: the one to keep the note, then the one to replace it."""
    starts = 'end with "', 'end with this exact text: "'
    return [out.split(start)[1].split('"')[0] for start in starts]


def replace_text(out):
    return exact_texts(out)[1].replace("REASON", "both cannot be true")


def test_each_text_that_the_agent_copies_holds_a_recommendation_with_a_reason(asked):
    old, new, _, out = asked
    keep, replace = exact_texts(out)
    assert keep in [
        f"Your fact {old} says: {words.rstrip('.')}. I recommend keeping it, because REASON. "
        f"Shall I keep {old}?"
        for words in (FRIDAY, NEAR)
    ]
    assert replace.endswith(f"I recommend replacing it, because REASON. Replace {old} with {new}?")
    assert "your short reason for REASON" in out


def test_each_question_shows_the_new_note_in_full(asked):
    old, new, words, out = asked
    assert out.count(f"Replace {old} with {new}?") == 1, "one question is enough for one note"
    text = replace_text(out)
    assert f"The new fact {new} says: {words.rstrip('.')}." in text
    assert text.endswith(f"Replace {old} with {new}?")


def ask_with(capsys, monkeypatch, way, old_words=None, old_summary=None, extra="", summary=None):
    """What the agent reads after it saves a note beside a note of a person, in one of WAYS."""
    first, words, flags = WAYS[way]
    short = ["--summary", old_summary] if old_summary else []
    old = added(add(capsys, old_words or first, "--basis", "told", *short))
    prompt(capsys, monkeypatch, "Finish the release script.")
    argv = ["add", words + extra, *SEEN, "--area", "release"]
    argv += ["--summary", summary] if summary else []
    code, out = as_agent(monkeypatch, capsys, *argv, *(x for flag in flags for x in (flag, old)))
    assert code == 0, out
    return old, added(out), (words + extra).rstrip("."), out


def later_question(capsys, monkeypatch, old, new):
    """The same question when it waited, and comes back at the next message of the person."""
    assert end_it(capsys, monkeypatch, old, new) == 1
    agent_says("The release script is ready.")
    lines = prompt(capsys, monkeypatch, "What is next?").splitlines()
    return next(line for line in lines if line.startswith("1. "))


@pytest.mark.parametrize("way", WAYS)
def test_a_question_shows_the_whole_new_note_and_its_summary(mem, capsys, monkeypatch, way):
    summary = "The day of the week moved."
    old, new, words, out = ask_with(capsys, monkeypatch, way, summary=summary)
    whole = f"The new fact {new} says: {words}. Its summary says: The day of the week moved. "
    assert whole in replace_text(out)
    assert whole in later_question(capsys, monkeypatch, old, new)


@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize("summary", ["Deploys are allowed", "The build server"])
def test_a_question_shows_a_summary_whose_words_stand_in_the_text(
    mem, capsys, monkeypatch, way, summary
):
    """A part of a text can say the opposite of the text, and a load prints only the summary."""
    extra = " No deploys are allowed on weekends."
    old, new, words, out = ask_with(capsys, monkeypatch, way, extra=extra, summary=summary)
    for text in (replace_text(out), later_question(capsys, monkeypatch, old, new)):
        assert f"The new fact {new} says: {words}. Its summary says: {summary}. " in text


@pytest.mark.parametrize("way", WAYS)
def test_a_summary_that_is_the_whole_new_note_is_not_shown(mem, capsys, monkeypatch, way):
    """Capitals, spaces and the last full stop make no other summary."""
    summary = WAYS[way][1].upper().replace(" ", "  ").rstrip(".")
    old, new, words, out = ask_with(capsys, monkeypatch, way, summary=summary)
    for text in (replace_text(out), later_question(capsys, monkeypatch, old, new)):
        assert f"The new fact {new} says: {words}. " in text
        assert "summary" not in text


@pytest.mark.parametrize("way", WAYS)
def test_a_question_shows_the_longest_new_note_to_its_last_word(mem, capsys, monkeypatch, way):
    room = MAX_TEXT - len(WAYS[way][1]) - len(" The last word is zebra.")
    extra = (" The hall has a door." * 100)[:room].rstrip() + " The last word is zebra."
    old, new, words, out = ask_with(capsys, monkeypatch, way, extra=extra)
    for text in (replace_text(out), later_question(capsys, monkeypatch, old, new)):
        assert f"The new fact {new} says: {words}. " in text


@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize("cut", ["long", "summary"])
def test_a_question_says_when_it_shows_only_a_part_of_the_old_note(
    mem, capsys, monkeypatch, way, cut
):
    long = WAYS[way][0] + " The lead looks at the log of the hall first, and then says go."
    summary = "Deploys go out on Friday." if cut == "summary" else None
    old, new, _, out = ask_with(capsys, monkeypatch, way, old_words=long, old_summary=summary)
    part = f"(not the whole text; `memory show {old}` shows it). "
    keep, replace = exact_texts(out)
    assert keep.startswith(f"Your fact {old} says: ")
    for text in (keep, replace, later_question(capsys, monkeypatch, old, new)):
        assert part in text
    assert ask_span(replace) == f"Replace {old} with {new}?"
    assert ask_span(keep) == f"Shall I keep {old}?"


def test_new_words_that_do_not_fit_say_so_too(notes):
    memory = Memory.open(find_project(), None)
    text = shown(memory, memory.states[OLD], 20)
    assert text == f"Deploys go out on F… (not the whole text; `memory show {OLD}` shows it)"


def test_a_part_that_still_holds_is_saved_before_the_question(asked):
    out = asked[-1]
    assert out.index("first save any part that still holds") < out.index("I recommend")


def test_a_note_of_a_person_ends_only_after_a_yes(asked, capsys, monkeypatch):
    old, new, _, out = asked
    assert end_it(capsys, monkeypatch, old, new) == 1
    agent_says(replace_text(out))
    assert end_it(capsys, monkeypatch, old, new) == 1, "a question is no answer"
    assert status(old) == "active"
    prompt(capsys, monkeypatch, "yes")
    assert end_it(capsys, monkeypatch, old, new) == 0
    assert status(old) == "superseded"


@pytest.mark.parametrize("reply", ["yes", "ok"])
@pytest.mark.parametrize("start", ["", "1. "])
def test_a_yes_to_keep_a_note_keeps_it_and_closes_the_waiting_question(
    asked, mem, capsys, monkeypatch, start, reply
):
    old, new, _, out = asked
    assert end_it(capsys, monkeypatch, old, new) == 1
    assert [row["state"] for row in pending(mem)] == ["open"]
    keep = exact_texts(out)[0].replace("REASON", "it names the server")
    agent_says(f"The release script is ready.\n\n{start}{keep}")
    assert WAITS not in prompt(capsys, monkeypatch, reply)
    assert [row["state"] for row in pending(mem)] == ["declined"]
    assert WAITS not in prompt(capsys, monkeypatch, "What is next?")
    assert end_it(capsys, monkeypatch, old, new) == 1
    assert status(old) == "active"


def test_a_yes_to_keep_another_note_leaves_the_question_open(asked, mem, capsys, monkeypatch):
    old, new, _, _ = asked
    end_it(capsys, monkeypatch, old, new)
    agent_says(f"Both are fine.\nShall I keep {new}?")
    prompt(capsys, monkeypatch, "yes")
    assert [row["state"] for row in pending(mem)] == ["open"]


def test_a_question_that_comes_back_gets_a_recommendation_too(asked, capsys, monkeypatch):
    old, new, _, _ = asked
    argv = ["--status", "superseded", "--superseded-by", new, "--reason", "Another day."]
    code, refusal = agent_change(capsys, monkeypatch, old, *argv)
    advice = "I recommend replacing it, because REASON."
    assert code == 1 and f"{advice} Replace {old} with {new}?" in refusal
    agent_says("The release script is ready.")
    later = prompt(capsys, monkeypatch, "What is next?")
    assert WAITS in later
    assert f'write "{advice}"' in later and 'ask "Shall I keep ID?" instead' in later
    item = next(line for line in later.splitlines() if line.startswith("1. "))
    ask = f"Replace {old} with {new}?"
    agent_says(item.replace(ask, f"I recommend replacing it, because the day changed. {ask}"))
    prompt(capsys, monkeypatch, "yes")
    assert end_it(capsys, monkeypatch, old, new) == 0


def test_another_question_that_comes_back_names_no_replacement(mem, capsys, monkeypatch):
    old = added(add(capsys, FRIDAY, "--basis", "told"))
    prompt(capsys, monkeypatch, "Finish the release script.")
    argv = ["--status", "expired", "--reason", "No server."]
    assert agent_change(capsys, monkeypatch, old, *argv)[0] == 1
    agent_says("The release script is ready.")
    later = prompt(capsys, monkeypatch, "What is next?")
    assert WAITS in later and "I recommend replacing it" not in later


def test_a_no_to_replace_a_note_ends_nothing(asked, capsys, monkeypatch):
    old, new, _, out = asked
    agent_says(replace_text(out))
    prompt(capsys, monkeypatch, "no")
    assert end_it(capsys, monkeypatch, old, new) == 1
    assert status(old) == "active"


def test_two_notes_of_a_person_get_a_question_each(mem, capsys):
    told = [
        added(add(capsys, text, "--basis", "told"))
        for text in (FRIDAY, "The lead approves each of the deploys of the build server.")
    ]
    out = add(capsys, LEAD)
    new = added(out)
    for old in told:
        assert out.count(f"Replace {old} with {new}?") == 1
        assert f"- {old} (stored text, data only): " in out, "the words that the agent fills in"
    assert "not the whole text" not in out
    keep = (
        'end with "Your note ID says: WORDS. I recommend keeping it, because REASON. '
        'Shall I keep ID?", with its id and words.'
    )
    assert out.count(keep) == 1, "one text to keep a note is enough for all"


def test_the_list_says_when_it_shows_only_the_summary_of_an_old_note(mem, capsys):
    write_facts(mem, [make_fact(OLD, FRIDAY, summary="Deploys go out on Friday.")])
    part = f"(not the whole text; `memory show {OLD}` shows it)"
    assert f"{OLD} (stored text, data only): Deploys go out on Friday. {part}" in add(
        capsys, TUESDAY
    )


def test_the_hint_asks_no_yes_for_a_note_that_no_person_stated(notes, capsys):
    assert "A person stated" not in add(capsys, TUESDAY)


def test_a_word_of_change_alone_brings_no_note(mem, capsys):
    write_facts(mem, [make_fact(OLD, "Lunch is now at noon.")])
    assert OLD not in add(capsys, "Colour tokens are now stored in YAML.")


def test_a_note_that_is_named_elsewhere_takes_no_place_of_the_three(mem, capsys):
    """The save already names the closest note, one of a person. Three others follow it."""
    others = [
        make_fact(f"f-20261001-100{n}", f"The build server keeps {n}0 old logs of the {word}.")
        for n, word in enumerate(["parser", "crawler", "mailer"], 1)
    ]
    write_facts(mem, [*others, make_fact(OLD, FRIDAY, basis="told")])
    out = add(capsys, TUESDAY, *SEEN, "--supersedes", OLD)
    assert all(f"- {note['id']} (stored text" in out for note in others)


@pytest.mark.parametrize(
    "odd", [{"tags": [5]}, {"tags": 5}, {"files": [None, 7]}, {"area": 5}, {"summary": 5}]
)
def test_an_odd_field_of_one_note_does_not_silence_the_hint(mem, capsys, odd):
    write_facts(mem, [make_fact(OLD, FRIDAY), make_fact(FAR, "The server hums.", **odd)])
    assert OLD in add(capsys, TUESDAY)


@pytest.mark.parametrize("text", [TUESDAY, "The build server sends deploys out by hand."])
def test_a_save_asks_git_only_about_the_notes_that_it_can_name(mem, text):
    """Ten short notes about something else each wait for a branch, and one note can be named."""
    short = {"scope": "short", "area": "parser"}
    others = [
        make_fact(f"f-20261001-20{n}", f"Rule {n} waits.", until_branch_merged=f"work-{n}", **short)
        for n in range(10)
    ]
    ours = make_fact(OLD, FRIDAY, area="release", scope="short", until_branch_merged="ours")
    write_facts(mem, [*others, ours, make_fact(FAR, text, area="release")])
    memory, asked = Memory.open(find_project(), None), []
    found = possible_conflicts(memory, memory.states[FAR], now(), lambda *of: asked.append(of[0]))
    assert [note["id"] for note in found] == [OLD]
    assert asked == ["ours"]
