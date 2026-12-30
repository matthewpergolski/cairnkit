"""A record that the code cannot use is skipped and counted at the read. Nothing else stops."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys

import pytest
from conftest import make_fact, write_facts

from cairnkit import store, writing
from cairnkit.cli import main
from cairnkit.state import fold
from cairnkit.store import drop_id, scan

GOOD = "f-20261001-0001"
BAD_RECORDS = [
    '{"type":"fact"}',
    '{"type":"tombstone"}',
    '{"type":"change"}',
    '{"type":"fact","id":"f-20260101-aaaa"}',
    '{"type":"fact","id":5,"text":"x"}',
    '{"type":"fact","id":["f"],"text":"x"}',
    '{"type":"fact","id":"f-20260101-aaaa","text":7}',
    '{"type":"fact","id":"f-20260101-aaaa","text":"x","links":5}',
    '{"type":"fact","id":"f-20260101-aaaa","text":"x","links":[5]}',
    '{"type":"fact","id":"f-20260101-aaaa","text":"x","links":[{"rel":"related"}]}',
    '{"type":"fact","id":"f-20260101-aaaa","text":"x","tags":5}',
    '{"type":"fact","id":"f-20260101-aaaa","text":"x","expires_at":5,"scope":"short"}',
    '{"type":"fact","id":"f-20260101-aaaa","text":"x","until_branch_merged":5,"scope":"short"}',
    '{"type":"fact","id":"f-20260101-aaaa","text":"x","scope":[]}',
    '{"type":"fact","id":"f-20260101-aaaa","text":"x","status":5}',
    '{"type":"fact","id":"f-20260101-aaaa","text":"x","kind":{}}',
    '{"type":"fact","id":"f-20260101-aaaa","text":"x","area":5}',
    '{"type":"fact","id":"f-20260101-aaaa","text":"x","learned_at":5}',
    '{"type":"fact","id":"f-20260101-aaaa","text":"x","happened_at":5}',
    '{"type":"change","id":5}',
    '{"type":"change","id":"f-20261001-0001","add_links":5}',
    '{"type":"change","id":"f-20261001-0001","at":5,"status":[]}',
    '{"type":"nonsense"}',
    "{}",
    "[1,2]",
    "5",
    "null",
    pytest.param("[" * 200_000, id="deep"),
]
COMMANDS = [
    ["load"],
    ["check"],
    ["check", "--strict"],
    ["search", "billing"],
    ["tidy"],
    ["tidy", "--auto", "--dry-run"],
    ["show", GOOD],
    ["status"],
]


def _load(capsys):
    capsys.readouterr()
    assert main(["load"]) == 0
    return capsys.readouterr().out


def _append(mem, line):
    with (mem / "facts" / "main.jsonl").open("a") as fh:
        fh.write(line + "\n")


@pytest.mark.parametrize("line", BAD_RECORDS)
def test_one_bad_record_is_skipped_and_counted(mem, capsys, line):
    write_facts(mem, [make_fact(GOOD, "A true fact about billing.", pinned=True)])
    _append(mem, line)
    for command in COMMANDS:
        assert main(command) in (0, 1), command
    out = _load(capsys)
    assert "not loaded" not in out
    assert "A true fact about billing." in out
    assert "1 bad line(s) skipped" in out
    capsys.readouterr()
    assert main(["check"]) == 1
    assert "main.jsonl:2" in capsys.readouterr().out


def test_a_hook_runs_with_a_bad_record(mem, capsys, monkeypatch):
    write_facts(mem, [make_fact(GOOD, "A true fact about billing.", pinned=True)])
    _append(mem, '{"type":"fact"}')
    monkeypatch.setattr("sys.stdin", io.StringIO("{}"))
    capsys.readouterr()
    assert main(["hook", "session-start", "--agent", "claude"]) == 0
    assert "A true fact about billing." in capsys.readouterr().out


def test_a_fact_with_a_text_and_no_other_field_still_loads(mem, capsys):
    _append(mem, json.dumps({"type": "fact", "id": GOOD, "text": "A true old fact."}))
    for command in COMMANDS:
        assert main(command) in (0, 1), command
    assert "A true old fact." in _load(capsys)


@pytest.mark.parametrize("name", ["learned_at", "happened_at", "area", "tags"])
def test_a_null_field_reads_as_an_absent_one(mem, capsys, name):
    """The other facts still load, and so does this one."""
    text = "A true fact about billing."
    null = {**make_fact("f-20261001-0002", text), name: None}
    other = make_fact("f-20261001-0003", text + " It is newer.")
    write_facts(mem, [make_fact(GOOD, text), null, other])
    for command in (["check"], ["tidy"]):
        assert main(command) in (0, 1), command
    out = _load(capsys)
    assert "not loaded" not in out and "bad line(s)" not in out
    assert "It is newer." in out and "f-20261001-0002" in out


@pytest.mark.parametrize("name", ["status", "scope"])
def test_a_null_in_a_change_changes_nothing(mem, capsys, name):
    """`memory check` takes such a change as good, so the fact must not leave the load."""
    write_facts(mem, [make_fact(GOOD, "A true fact about billing.")])
    change = {"type": "change", "id": GOOD, "at": "2026-10-02T00:00:00+00:00", "writer": "main"}
    _append(mem, json.dumps({**change, name: None}))
    assert "A true fact about billing." in _load(capsys)


@pytest.mark.parametrize("odd", [r'"tags":["\ud83d"]', '"n":' + "9" * 5000], ids=["half", "number"])
def test_a_fact_with_an_odd_part_loads_and_the_check_names_it(mem, capsys, odd):
    _append(mem, json.dumps(make_fact(GOOD, "A fact with an odd part."))[:-1] + f",{odd}}}")
    assert "A fact with an odd part." in _load(capsys)
    assert main(["check"]) == 1
    assert "main.jsonl:1: " in capsys.readouterr().out
    assert main(["repair"]) == 0
    assert main(["check", "--strict"]) == 0
    assert "A fact with an odd part." in _load(capsys)


def test_a_whole_emoji_in_escapes_still_loads(mem, capsys):
    write_facts(mem, [make_fact(GOOD, "A fact with \U0001f600 in it.")])
    raw = (mem / "facts" / "main.jsonl").read_text()
    assert "\\ud83d\\ude00" in raw
    assert "A fact with \U0001f600 in it." in _load(capsys)


def test_purge_works_beside_a_line_that_json_cannot_read(mem, capsys):
    write_facts(mem, [make_fact(GOOD, "A true fact about billing.")])
    _append(mem, "[" * 200_000)
    assert main(["purge", GOOD, "--reason", "wrong", "--yes"]) == 0
    raw = (mem / "facts" / "main.jsonl").read_text()
    assert "A true fact about billing." not in raw and "[" * 200_000 in raw


NOTE, OTHER = "f-20261001-0001", "f-20261001-0002"
AT = "2026-10-02T00:00:00+00:00"
HALF = r"\ud83d"


def _end(status="wrong", more='"reason":"It is not true."', kind="change"):
    said = f'"status":"{status}",' if kind == "change" else ""
    return f'{{"type":"{kind}","id":"{NOTE}","at":"{AT}",{said}{more},"writer":"main"}}'


ENDS = {
    "refused, half a character": _end(more=f'"reason":"No {HALF} more"'),
    "expired, half a character": _end("expired", more=f'"reason":"No {HALF} more"'),
    "replaced, half a character": _end("superseded", f'"superseded_by":"{OTHER}","n":"{HALF}"'),
    "purged, half a character": _end(more=f'"reason":"No {HALF} more"', kind="tombstone"),
    "refused, a long number": _end(more='"n":' + "9" * 5000),
    "purged, a long number": _end(more='"n":' + "9" * 5000, kind="tombstone"),
    "refused, a time that is a number": _end().replace(f'"{AT}"', "5"),
    "refused, too deep": _end(more='"n":' + "[" * 200_000 + "]" * 200_000),
    "refused, cut in the reason": _end().partition(" not true")[0],
    "purged, cut after the id": _end(kind="tombstone").partition("at")[0],
    "refused, an old letter": _end(more='"reason":"caf\udce9"'),
    "refused, after a cut line": '{"type":"fact","id":"f-20261001-0009","te' + _end(),
}


def _damage(mem, line):
    write_facts(
        mem,
        [
            make_fact(NOTE, "The old note about billing.", pinned=True),
            make_fact(OTHER, "The new note about billing.", pinned=True),
        ],
    )
    path = mem / "facts" / "main.jsonl"
    path.write_bytes(path.read_bytes() + line.encode("utf-8", "surrogateescape") + b"\n")
    return path


@pytest.mark.parametrize("line", ENDS.values(), ids=ENDS)
def test_a_damaged_line_that_ends_a_note_still_ends_it(mem, capsys, line):
    path = _damage(mem, line)
    raw = path.read_bytes()
    for command in (["repair"], ["show", NOTE], ["search", "billing"]):
        out = _load(capsys)
        assert "The old note" not in out and "The new note" in out
        assert main(command) in (0, 1), command
        if command == ["repair"]:
            assert "main.jsonl:3" in capsys.readouterr().out
    assert path.read_bytes() == raw
    assert main(["check", "--strict"]) == 0


OLD_END = ENDS["refused, an old letter"]


def _settled_by_the_older_tool(mem, line):
    """The older tool skipped the end, so the note loaded there. Its row names no note."""
    path = _damage(mem, line)
    sha = scan([path])[1][0].sha
    row = {"file": path.name, "sha": sha, "line": 3, "at": AT, "writer": "main"}
    (mem / "repairs.jsonl").write_text(json.dumps(row) + "\n")


@pytest.mark.parametrize(
    ("line", "said"),
    [
        (OLD_END, f"It still ends {NOTE}. If that note is true, run `memory change {NOTE}"),
        (ENDS["purged, cut after the id"], f"It still purges {NOTE}. If that note is true, write"),
    ],
    ids=["ended", "purged"],
)
def test_an_end_that_an_older_tool_skipped_is_named_after_the_update(mem, capsys, line, said):
    _settled_by_the_older_tool(mem, line)
    for _ in range(2):
        out = _load(capsys)
        assert "The old note" not in out and "1 bad line(s) skipped; run `memory repair`" in out
    main(["check"])
    assert f"it still ends {NOTE};" in capsys.readouterr().out
    assert main(["repair"]) == 0
    assert said in capsys.readouterr().out
    assert "bad line" not in _load(capsys)
    assert main(["repair"]) == 0
    assert capsys.readouterr().out == "Nothing to repair.\n"


@pytest.mark.parametrize("status", ["active", "expired"])
def test_an_old_end_is_not_named_when_a_later_command_decided(mem, capsys, status):
    _settled_by_the_older_tool(mem, OLD_END)
    assert main(["change", NOTE, "--status", "active", "--reason", "It is true."]) == 0
    if status != "active":
        assert main(["change", NOTE, "--status", status, "--reason", "It ended."]) == 0
    out = _load(capsys)
    assert "bad line" not in out and ("The old note" in out) == (status == "active")


def test_a_damaged_end_is_named_once_and_a_later_command_can_undo_it(mem, capsys):
    _damage(mem, ENDS["refused, half a character"])
    assert main(["check"]) == 1
    assert "main.jsonl:3: it holds half of a character" in capsys.readouterr().out
    assert main(["change", NOTE, "--status", "active", "--reason", "It is true."]) == 0
    assert "The old note" in _load(capsys)


def test_the_check_says_that_a_line_ends_a_note_only_while_it_does(mem, capsys):
    _damage(mem, ENDS["refused, an old letter"])
    main(["check"])
    assert f"main.jsonl:3: not valid UTF-8; it still ends {NOTE};" in capsys.readouterr().out
    assert main(["change", NOTE, "--status", "active", "--reason", "It is true."]) == 0
    assert "The old note" in _load(capsys)
    main(["check"])
    out = capsys.readouterr().out
    assert "main.jsonl:3: not valid UTF-8;" in out and "still ends" not in out


def test_a_take_back_in_the_same_second_as_a_damaged_end_counts(mem, capsys, monkeypatch):
    _damage(mem, ENDS["refused, an old letter"])
    monkeypatch.setenv("MEMORY_NOW", AT)
    assert main(["change", NOTE, "--status", "active", "--reason", "It is true."]) == 0
    assert "The old note" in _load(capsys)
    assert main(["change", NOTE, "--status", "wrong", "--reason", "It is not."]) == 0
    assert "The old note" not in _load(capsys)


UNREADABLE = {
    "the status is a number": _end().replace('"wrong"', "9" * 5000),
    "the status is cut": _end().partition("wrong")[0],
    "the line is cut after the id": _end().partition("at")[0],
    "the type is damaged": _end().replace('"change"', f'"ch{HALF}nge"'),
    "the type has a wrong letter": _end().replace('"change"', '"chamge"'),
    "the type lost a letter": _end().replace('"change"', '"chnge"'),
    "a wrong letter, and cut": _end().replace('"change"', '"chamge"').partition(" not true")[0],
    "a replaced note, a wrong letter": _end("superseded", f'"superseded_by":"{OTHER}"').replace(
        '"change"', '"changd"'
    ),
    "a purge with a wrong letter": _end(kind="tombstone").replace("tombstone", "tombstine"),
}


@pytest.mark.parametrize("line", UNREADABLE.values(), ids=UNREADABLE)
def test_a_note_that_may_have_ended_is_named_until_it_is_settled(mem, capsys, line):
    _damage(mem, line)
    for _ in range(2):
        out = _load(capsys)
        assert "may have ended a note" in out and f"main.jsonl:3 ({NOTE})" in out
        assert main(["check"]) == 1
        assert f"memory change {NOTE} --status wrong" in capsys.readouterr().out
        assert main(["repair"]) == 1
        assert "not settled" in capsys.readouterr().out
    assert main(["change", NOTE, "--status", "wrong", "--reason", "It was ended."]) == 0
    main(["repair"])
    assert "may have ended" not in _load(capsys)
    assert main(["check", "--strict"]) == 0


def test_the_advice_for_two_notes_on_one_line_settles_both(mem, capsys):
    cut = _end().partition("at")[0]
    _damage(mem, cut + cut.replace(NOTE, OTHER))
    main(["check"])
    command = capsys.readouterr().out.split("run `memory ")[1].split("`")[0]
    assert NOTE in command and OTHER in command
    assert main(command.split()) == 0
    out = _load(capsys)
    assert "may have ended" not in out and "about billing" not in out


def _quoting(kind, quoted):
    said = "text" if kind == "fact" else "reason"
    line = {"type": kind, "id": NOTE, said: f"see {quoted} there"}
    return json.dumps(line | ({"status": "wrong"} if kind == "change" else {})).encode()


@pytest.mark.parametrize("kind", ["fact", "change", "tombstone"])
@pytest.mark.parametrize("quoted", ["change", "tombstone"])
def test_a_text_that_quotes_the_end_of_a_note_never_ends_it(tmp_path, kind, quoted):
    """JSON escapes the quotes in a text. No damage to the line makes them a record."""
    line = _quoting(kind, _end(kind=quoted).replace(NOTE, OTHER))
    places = range(1, len(line))
    long = line[:-1] + b',"n":' + b"9" * 5000 + b"}"
    forms = [
        line,
        long,
        *(line[:at] for at in places),
        *(line[at:] for at in places),
        *(line[:at] + line[at + 1 :] for at in places),
        *(line[:at] + odd + line[at:] for at in places for odd in (b"\xe9", HALF.encode())),
        *(long[:at] + b"\xe9" for at in places),
        *(line[:at] + line for at in places),
    ]
    path = tmp_path / "main.jsonl"
    path.write_bytes(b"\n".join(forms))
    found, bad = scan([path])
    assert len(found) + len(bad) == len(forms)
    assert OTHER not in [item.record["id"] for item in found]
    assert OTHER not in [effect["id"] for item in bad for effect in item.effects]
    assert OTHER not in [note for item in bad for note in item.ended]


def test_a_whole_end_after_a_cut_line_is_real(mem, capsys):
    """Only a write that stopped in the middle of a text leaves quotes with no escape."""
    _damage(mem, '{"type":"fact","id":"f-20261001-0009","text":"see ' + _end())
    assert "The old note" not in _load(capsys)


@pytest.mark.parametrize(
    "line",
    ['{"type":"tombstone"}', *(_end()[:at] for at in (30, 21, 15, 10)), '{"type":"tombst'],
)
def test_an_end_with_no_readable_id_is_named_until_the_line_goes(mem, capsys, line):
    path = _damage(mem, line)
    assert main(["repair"]) == 1
    assert "main.jsonl:3 (id not readable)" in _load(capsys)
    main(["check"])
    ref = next(w for w in capsys.readouterr().out.split() if w.startswith("line-")).strip("`.")
    assert main(["show", ref]) == 0
    assert "main.jsonl:3" in capsys.readouterr().out
    assert main(["purge", ref, "--reason", "Settled."]) == 1
    assert line in path.read_text()
    assert main(["purge", ref, "--reason", "Settled.", "--yes"]) == 0
    out = _load(capsys)
    assert "may have ended" not in out and "The old note" in out and "The new note" in out


@pytest.mark.parametrize(
    "line",
    [
        f'{{"type":"change","id":"{NOTE}","at":"{AT}","scope":"long","reason":"cu',
        f'{{"type":"chamge","id":"{NOTE}","at":"{AT}","scope":"long"}}',
        _end("active").replace("change", "chamge"),
        '{"type":"fac',
        '{"type":"repa',
        '{"type":"',
    ],
)
def test_a_damaged_line_that_ended_nothing_gives_no_such_warning(mem, capsys, line):
    _damage(mem, line)
    out = _load(capsys)
    assert "1 bad line(s) skipped; run `memory repair`" in out and "may have ended" not in out


@pytest.mark.parametrize(
    "line",
    [
        json.dumps(make_fact(OTHER, "Keep XX", links=[{"rel": "related", "id": NOTE}])).replace(
            "XX", HALF
        ),
        json.dumps(make_fact(OTHER, "Keep", links=[{"rel": "related", "id": NOTE}]))[:-9],
        json.dumps(make_fact(NOTE, "Cut"))[:60] + json.dumps(make_fact(OTHER, "Keep")),
    ],
    ids=["half a character", "cut", "two in one line"],
)
def test_a_purge_leaves_a_damaged_line_of_another_note(mem, line):
    path = mem / "facts" / "main.jsonl"
    own = json.dumps(make_fact(NOTE, "Text to purge."))
    path.write_text(f"{own}\n{line}\n{own.replace('purge', HALF)}\n")
    assert drop_id(mem, NOTE) == 2
    assert path.read_text() == line + "\n"


def test_a_damaged_line_that_a_purge_names_can_be_read_and_removed(mem, capsys):
    """A cut line that runs into another note: a purge of either note leaves it."""
    path = mem / "facts" / "main.jsonl"
    good = json.dumps(make_fact(NOTE, "Text to purge."))
    torn = json.dumps(make_fact(NOTE, "Cut text"))[:60] + json.dumps(make_fact(OTHER, "Keep"))
    path.write_text(f"{good}\n{torn}\n")
    assert main(["purge", NOTE, "--reason", "Private.", "--yes"]) == 0
    out = capsys.readouterr().out
    show, purge = (out.split(f"`memory {word} ")[1].split("`")[0] for word in ("show", "purge"))
    assert main(["show", show]) == 0
    assert f"The whole line is line 1 of {path}" in capsys.readouterr().out
    ref = purge.split()[0]
    assert main(["purge", ref, "--reason", "Settled."]) == 1
    assert f"memory show {ref}" in capsys.readouterr().err and torn in path.read_text()
    assert main(["purge", ref, "--reason", "Settled.", "--yes"]) == 0
    assert torn not in path.read_text()
    assert main(["purge", ref, "--reason", "Settled.", "--yes"]) == 1
    assert f"no damaged line is {ref}" in capsys.readouterr().err
    assert main(["check", "--strict"]) == 0


BAD_ENDS = {name: line for name, line in ENDS.items() if "old letter" in name or "cut" in name}
BAD_ENDS["replaced, the new id is lost"] = _end("superseded", '"superseded_by":5')
BAD_ENDS["replaced, an old letter"] = _end("superseded", f'"superseded_by":"{OTHER}","n":"\udce9"')


@pytest.mark.parametrize("line", BAD_ENDS.values(), ids=BAD_ENDS)
def test_a_purge_of_a_damaged_line_does_not_bring_its_note_back(mem, capsys, line):
    path = _damage(mem, line)
    ref = scan([path])[1][0].ref
    assert "The old note" not in _load(capsys)
    assert main(["purge", ref, "--reason", "Settled.", "--yes"]) == 0
    assert not scan([path])[1]
    assert "The old note" not in _load(capsys)
    assert main(["check", "--strict"]) == 0


def test_a_purge_of_a_line_says_first_what_to_do_with_its_note(mem, capsys):
    path = _damage(mem, UNREADABLE["the line is cut after the id"])
    ref = scan([path])[1][0].ref
    raw = path.read_bytes()
    assert main(["purge", ref, "--reason", "Settled.", "--yes"]) == 1
    assert f"memory change {NOTE} --status wrong" in capsys.readouterr().err
    assert path.read_bytes() == raw
    assert main(["change", NOTE, "--status", "wrong", "--reason", "It was ended."]) == 0
    assert main(["purge", ref, "--reason", "Settled.", "--yes"]) == 0
    assert not scan([path])[1] and "The old note" not in _load(capsys)


def _status(mem):
    facts = sorted((mem / "facts").glob("*.jsonl"))
    records = [json.loads(raw) for path in facts for raw in path.read_bytes().split(b"\n") if raw]
    return fold(records)[NOTE]["status"]


# A branch whose file sorts before main.jsonl, main itself, and one whose file sorts after it.
WRITERS = ["feat", "main", "zeta"]


@pytest.mark.parametrize("purger", WRITERS)
@pytest.mark.parametrize("at", [AT, "5"], ids=["the same second", "no readable time"])
def test_an_end_wins_over_an_earlier_take_back_on_each_branch(mem, monkeypatch, purger, at):
    path = _damage(mem, _end("active").replace("It is not", "It is"))
    torn = _end(more='"reason":"caf\udce9"').replace(f'"{AT}"', at if at == "5" else f'"{at}"')
    path.write_bytes(path.read_bytes() + torn.encode("utf-8", "surrogateescape") + b"\n")
    ref = scan([path])[1][0].ref
    monkeypatch.setenv("MEMORY_WRITER", purger)
    monkeypatch.setenv("MEMORY_NOW", AT)
    assert main(["purge", ref, "--reason", "Settled.", "--yes"]) == 0
    assert _status(mem) == "wrong"
    assert main(["check", "--strict"]) == 0


@pytest.mark.parametrize("purger", WRITERS)
@pytest.mark.parametrize("second", ["the same second", "a second later"])
def test_a_take_back_from_another_program_wins_over_a_purge(mem, monkeypatch, purger, second):
    """The purge read the files before the other program wrote."""
    path = _damage(mem, ENDS["refused, an old letter"])
    ref = scan([path])[1][0].ref
    monkeypatch.setenv("MEMORY_WRITER", purger)
    monkeypatch.setenv("MEMORY_NOW", AT)
    later = AT if second == "the same second" else AT.replace(":00+", ":01+")
    back = _end("active").replace(f'"{AT}"', f'"{later}"') + "\n"
    drop = writing.drop_line

    def slow(*args):
        with path.open("a") as other:
            other.write(back)
        return drop(*args)

    monkeypatch.setattr(writing, "drop_line", slow)
    assert main(["purge", ref, "--reason", "Settled.", "--yes"]) == 0
    assert _status(mem) == "active"


def test_a_purge_takes_only_the_lines_that_it_names(mem, capsys):
    """Two copies go. A line with other bytes stays, and the end is written once."""
    path = _damage(mem, OLD_END)
    copy = path.read_bytes().splitlines(keepends=True)[-1]
    path.write_bytes(path.read_bytes() + copy)
    (mem / "facts" / "zeta.jsonl").write_bytes(copy + copy.replace(b"caf", b"kaf"))
    ref = scan([path])[1][0].ref
    assert main(["purge", ref, "--reason", "Settled.", "--yes"]) == 0
    stored = b"".join(item.read_bytes() for item in sorted((mem / "facts").glob("*.jsonl")))
    assert copy not in stored and copy.replace(b"caf", b"kaf") in stored
    assert "The old note" not in _load(capsys) and "The new note" in _load(capsys)
    assert main(["purge", ref, "--reason", "Settled.", "--yes"]) == 1


def _stopped(*args):
    raise KeyboardInterrupt


def test_a_purge_that_stops_before_its_write_changes_nothing(mem, monkeypatch):
    path = _damage(mem, OLD_END)
    ref, raw = scan([path])[1][0].ref, path.read_bytes()
    purge = ["purge", ref, "--reason", "Settled.", "--yes"]
    with monkeypatch.context() as patch:
        patch.setattr(store.os, "replace", _stopped)
        with pytest.raises(KeyboardInterrupt):
            main(purge)
    assert path.read_bytes() == raw
    assert main(purge) == 0
    assert _status(mem) == "wrong" and not scan([path])[1]


@pytest.mark.parametrize("left", [".purge-ab_12xyz", ".cairnkit-0123456789abcdef.tmp"])
def test_a_purge_removes_the_copy_that_a_stopped_one_left(mem, left):
    assert main(["add", "Text to forget.", "--basis", "seen", "--source", "session:x"]) == 0
    [path] = store.fact_files(mem)
    (mem / "facts" / left).write_bytes(path.read_bytes())  # as a kill just before the swap does
    fact_id = json.loads(path.read_text())["id"]
    assert main(["purge", fact_id, "--reason", "Settled.", "--yes"]) == 0
    assert not [p for p in mem.rglob("*") if p.is_file() and b"Text to forget" in p.read_bytes()]


OWN_FILES = [
    ".purge-list.txt",
    ".purge-me",
    ".cairnkit-notes.tmp",
    ".cairnkit-0123456789abcdeg.tmp",
]


@pytest.mark.parametrize("own", OWN_FILES)
def test_a_purge_leaves_a_file_that_only_looks_like_its_copy(mem, own):
    assert main(["add", "Text to forget.", "--basis", "seen", "--source", "session:x"]) == 0
    (mem / "facts" / own).write_text("My list.\n")
    [path] = store.fact_files(mem)
    fact_id = json.loads(path.read_text())["id"]
    assert main(["purge", fact_id, "--reason", "Settled.", "--yes"]) == 0
    assert (mem / "facts" / own).read_text() == "My list.\n"


@pytest.mark.skipif(os.name == "nt", reason="Windows has no such rights")
def test_a_purge_keeps_the_rights_of_the_fact_file(mem):
    assert main(["add", "Text to forget.", "--basis", "seen", "--source", "session:x"]) == 0
    [path] = store.fact_files(mem)
    path.chmod(0o664)
    fact_id = json.loads(path.read_text())["id"]
    assert main(["purge", fact_id, "--reason", "Settled.", "--yes"]) == 0
    assert path.stat().st_mode & 0o777 == 0o664


def test_a_purge_that_stops_after_its_write_keeps_the_note_ended(mem, monkeypatch):
    path = _damage(mem, OLD_END)
    ref = scan([path])[1][0].ref
    with monkeypatch.context() as patch:
        patch.setattr(writing, "_write_tombstone", _stopped)
        with pytest.raises(KeyboardInterrupt):
            main(["purge", ref, "--reason", "Settled.", "--yes"])
    assert _status(mem) == "wrong" and not scan([path])[1]


@pytest.mark.alone
@pytest.mark.parametrize("turn", range(3))
def test_two_purges_a_new_note_and_a_take_back_at_once(mem, repo, turn):
    path = _damage(mem, OLD_END)
    ref, good = scan([path])[1][0].ref, path.read_bytes().splitlines()[:2]
    purge = ["purge", ref, "--reason", "Settled.", "--yes"]
    commands = [
        purge,
        purge,
        ["add", "A note from another program.", "--basis", "seen", "--source", "session:x"],
        ["change", NOTE, "--status", "active", "--reason", "It is true."],
    ]
    programs = [
        subprocess.Popen(
            [sys.executable, "-m", "cairnkit", *command],
            cwd=repo,
            env={**os.environ, "MEMORY_NOW": AT.replace(":00+", ":01+")},
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        for command in commands[turn:] + commands[:turn]
    ]
    said = [program.communicate(timeout=60)[0] for program in programs]
    # The second purge finds no line when the first one ended before it looked.
    failed = [text for program, text in zip(programs, said, strict=True) if program.returncode]
    assert all("no damaged line is" in text for text in failed) and len(failed) < 2, said
    assert not scan([path])[1] and _status(mem) == "active"
    lines = path.read_bytes().splitlines()
    assert lines[:2] == good and any(b"A note from another program." in line for line in lines)


@pytest.mark.parametrize("field", ["held_by", "superseded_by"])
def test_a_purge_of_a_damaged_end_copies_no_value_to_the_new_line(mem, capsys, field):
    token = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
    status = "promoted" if field == "held_by" else "superseded"
    path = _damage(mem, _end(status, f'"{field}":"{token}","n":"\udce9"'))
    ref = scan([path])[1][0].ref
    assert main(["purge", ref, "--reason", "secret", "--yes"]) == 0
    assert token not in path.read_text()
    assert "The old note" not in _load(capsys)
