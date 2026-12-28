"""A record that the code cannot use is skipped and counted at the read. Nothing else stops."""

from __future__ import annotations

import io
import json

import pytest
from conftest import make_fact, write_facts

from cairnkit.cli import main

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
    pytest.param(
        '{"type":"fact","id":"f-20260101-aaaa","text":"x","n":' + "9" * 5000 + "}", id="long-number"
    ),
    pytest.param("[" * 200_000, id="deep"),
    r'{"type":"fact","id":"f-20260101-aaaa","text":"A cut emoji \ud83d"}',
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
