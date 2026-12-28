"""A record that the code cannot use is skipped and counted at the read. Nothing else stops."""

from __future__ import annotations

import io
import json

import pytest
from conftest import make_fact, write_facts

from cairnkit.cli import main
from cairnkit.store import drop_id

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


def test_a_damaged_end_is_named_once_and_a_later_command_can_undo_it(mem, capsys):
    _damage(mem, ENDS["refused, half a character"])
    assert main(["check"]) == 1
    assert "main.jsonl:3: it holds half of a character" in capsys.readouterr().out
    assert main(["change", NOTE, "--status", "active", "--reason", "It is true."]) == 0
    assert "The old note" in _load(capsys)


UNREADABLE = {
    "the status is a number": _end().replace('"wrong"', "9" * 5000),
    "the status is cut": _end().partition("wrong")[0],
    "the line is cut after the id": _end().partition("at")[0],
    "the type is damaged": _end().replace('"change"', f'"ch{HALF}nge"'),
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


@pytest.mark.parametrize("line", ['{"type":"tombstone"}', _end()[:30], _end()[:21]])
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


def test_a_damaged_line_that_ended_nothing_gives_no_such_warning(mem, capsys):
    _damage(mem, f'{{"type":"change","id":"{NOTE}","at":"{AT}","scope":"long","reason":"cu')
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
