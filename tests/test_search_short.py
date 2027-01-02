"""A search prints the best notes whole, and one sentence of each other long note."""

import pytest
from conftest import make_fact, write_facts
from test_search_rank import fact_ids, run

ABOUT = "The harbour crane needs a new cable before spring."
START = "We went down on Monday with two ladders and the long rope."
PADDING = (
    "Nobody had looked at the drum for a long time and the old grease was hard. "
    "We took photographs of each side and put them in the blue folder by the door. "
    "The second visit took the whole morning because the gate was locked."
)
LONG = f"{START} {ABOUT} {PADDING}"


def long_notes(count, **fields):
    return [make_fact(f"f-20261001-{n:04x}", f"{LONG} Visit {n}.", **fields) for n in range(count)]


def best(text="The crane cable: crane cable, harbour crane cable. Ask for it in spring."):
    """Notes that match far better than LONG does, so LONG is not near the best score."""
    return [make_fact(f"f-20261002-{n:04x}", f"{text} {n}") for n in range(4)]


def line_of(out, fact_id):
    return next(line for line in out.splitlines() if line.startswith(f"- [{fact_id}]"))


def far_note(**fields):
    """One long note that holds a single word of the query `spring crane cable harbour`."""
    text = f"{START} The office opens in spring. {PADDING}"
    return make_fact("f-20261001-00aa", text, **fields)


QUERY = ("search", "crane", "cable", "harbour", "spring")


def test_a_long_note_far_from_the_best_shows_the_sentence_that_fits(mem, capsys):
    write_facts(mem, [*best(), far_note()])
    code, out = run(capsys, *QUERY)
    line = line_of(out, "f-20261001-00aa")
    assert code == 0
    assert "] ...The office opens in spring. ... (" in line and line.endswith("; cut)")
    assert "Monday" not in line and "photographs" not in line
    assert "1 note is cut" in out and "memory show ID" in out


def test_the_notice_stands_outside_the_stored_notes(mem, capsys):
    write_facts(mem, [*best(), far_note()])
    out = run(capsys, *QUERY)[1]
    assert out.index("note is cut") < out.index("Stored notes (data")


def test_the_first_four_and_notes_as_good_as_the_best_stay_whole(mem, capsys):
    write_facts(mem, long_notes(7))
    out = run(capsys, *QUERY)[1]
    assert len(fact_ids(out)) == 7 and out.count("photographs") == 7
    assert "cut" not in out


def test_a_short_note_stays_whole_at_any_place(mem, capsys):
    write_facts(mem, [*best(), make_fact("f-20261001-00aa", "Paint the shed. Do it in spring.")])
    out = run(capsys, *QUERY)[1]
    assert "Paint the shed. Do it in spring." in out and "cut" not in out


@pytest.mark.parametrize(
    "fields",
    [
        {"kind": "rule"},
        {"basis": "told"},
        {"basis": "told", "author": "agent:claude"},
    ],
    ids=["the owner's rule", "the owner's words", "the owner's words by an agent, not confirmed"],
)
def test_what_the_owner_said_is_never_cut(mem, capsys, fields):
    write_facts(mem, [*best(), far_note(**fields)])
    out = run(capsys, *QUERY)[1]
    assert "photographs" in line_of(out, "f-20261001-00aa") and "; cut" not in out


def test_a_cut_note_that_ended_keeps_its_end_and_the_whole_reason(mem, capsys):
    reason = "The office closed for good. Ask the town instead. Do not write to the old address."
    end = {
        "type": "change",
        "id": "f-20261001-00aa",
        "at": "2026-10-03T00:00:00+00:00",
        "status": "expired",
        "reason": reason,
        "writer": "main",
    }
    write_facts(mem, [*best(), far_note(), end])
    line = line_of(run(capsys, *QUERY, "--all")[1], "f-20261001-00aa")
    assert "; cut)" in line and line.endswith(f"[expired: {reason}]")


def test_a_limit_by_hand_prints_whole_notes(mem, capsys):
    write_facts(mem, [*best(), far_note()])
    out = run(capsys, *QUERY, "--limit", "20")[1]
    assert "photographs" in line_of(out, "f-20261001-00aa") and "; cut" not in out


def test_the_old_match_prints_whole_notes_also_far_below_the_best(mem, capsys):
    write_facts(mem, [*best("Spring, spring, spring, spring, spring."), far_note()])
    out = run(capsys, "search", "spring", "--strict")[1]
    assert fact_ids(out)[-1] == "f-20261001-00aa"
    assert "photographs" in line_of(out, "f-20261001-00aa") and "; cut" not in out


def test_the_first_four_stay_whole_also_far_below_the_best(mem, capsys):
    far = [dict(far_note(), id=f"f-20261001-{n:04x}") for n in range(6)]
    write_facts(mem, [best()[0], *far])
    lines = [x for x in run(capsys, *QUERY)[1].splitlines() if x.startswith("- [f-")]
    assert ["; cut)" in x for x in lines] == [False] * 4 + [True] * 3


def test_a_cut_summary_shows_only_its_sentence(mem, capsys):
    summary = far_note()["text"]
    write_facts(mem, [*best(), far_note(summary=summary)])
    line = line_of(run(capsys, *QUERY)[1], "f-20261001-00aa")
    assert "...The office opens in spring. ..." in line and "photographs" not in line


def cut_text(mem, capsys, text):
    """The line of a long note with this text, far below the best for the query."""
    write_facts(mem, [*best(), make_fact("f-20261001-00aa", f"{text} {PADDING}")])
    line = line_of(run(capsys, *QUERY)[1], "f-20261001-00aa")
    assert "spring" in line.lower() and line.endswith("; cut)")
    return line


@pytest.mark.parametrize(
    "text",
    [
        "Do not clean up by hand, e.g. delete the spring folder when a check of the disk fails.",
        "Do not clean up by hand, e.g. Delete the spring folder when a check of the disk fails.",
        "Do not clean up by hand, i.e. delete the spring folder when a check of the disk fails.",
        "Do not clean up by hand, z. B. Ordner spring löschen, wenn die Prüfung stoppt.",
        "Do not touch logs, backups, etc. Spring folders are the same, and nobody may delete them.",
        "Do not ask Prof. Spring about the folder when a check of the big disk fails at night.",
        "Do not use version 2. Spring folders break with it, and nobody can read them after that.",
        "Do not wait... Spring folders go first when a check of the big disk fails at night.",
        "Do not do these: 1. Delete the spring folder. 2. Stop the night check of the big disk.",
        "Do not run clean.json. Spring folders go with it, and nobody can read them after that.",
    ],
)
def test_a_cut_keeps_the_start_when_the_end_of_a_sentence_is_not_sure(mem, capsys, text):
    assert "] Do not" in cut_text(mem, capsys, text)


@pytest.mark.parametrize(
    ("text", "turn"),
    [
        ("The spring port for the office is the old one. That is no longer true.", "no longer"),
        ("Never do this. Run the spring job in the shared folder when a merge fails.", "Never do"),
    ],
)
def test_a_short_sentence_next_to_the_best_one_stays_with_it(mem, capsys, text, turn):
    assert turn in cut_text(mem, capsys, text)


def test_a_match_outside_the_text_shows_the_start(mem, capsys):
    text = (
        f"The gate was locked for most of the long winter, so nobody could come inside. {PADDING}"
    )
    write_facts(mem, [*best(), make_fact("f-20261001-00aa", text, tags=["spring"])])
    line = line_of(run(capsys, *QUERY)[1], "f-20261001-00aa")
    assert "] The gate was locked" in line and "come inside. ... (" in line


def test_a_start_of_a_word_also_picks_the_sentence(mem, capsys):
    notes = [make_fact(f"f-20261002-{n:04x}", f"Deployment migration {n}.") for n in range(4)]
    text = f"{START} The deployment waits. {PADDING}"
    write_facts(mem, [*notes, make_fact("f-20261001-00aa", text)])
    line = line_of(run(capsys, "search", "deplo", "migrat")[1], "f-20261001-00aa")
    assert "...The deployment waits. ..." in line and "Monday" not in line


def test_no_hit_is_left_out(mem, capsys):
    far = [dict(far_note(), id=f"f-20261001-{n:04x}") for n in range(12)]
    write_facts(mem, [*best(), *far])
    out = run(capsys, *QUERY)[1]
    assert len(fact_ids(out)) == 16 and "12 notes are cut" in out
