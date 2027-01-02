"""A search ranks only live notes, and asks git once about work that is still open."""

from __future__ import annotations

import subprocess

from conftest import make_fact, write_facts
from test_kept_answers import land, note, work
from test_search_rank import fact_ids

from cairnkit.cli import main


def search(capsys, *args):
    capsys.readouterr()
    assert main(["search", *args]) == 0
    return capsys.readouterr().out


def asked(monkeypatch, step, *tips):
    """What `step` returns, and the git calls in it that name one of these commits."""
    run, calls = subprocess.run, []

    def log(argv, *args, **options):
        line = " ".join(map(str, argv))
        calls.extend([line] if any(tip in line for tip in tips) else [])
        return run(argv, *args, **options)

    with monkeypatch.context() as patch:
        patch.setattr(subprocess, "run", log)
        return step(), calls


def test_the_next_search_asks_nothing_about_open_work(repo, mem, capsys, monkeypatch):
    tip = work(repo, "open")
    write_facts(mem, [note(1, "open")])
    first, calls = asked(monkeypatch, lambda: search(capsys, "note"), tip)
    assert calls and fact_ids(first) == ["f-20261001-0001"]
    assert asked(monkeypatch, lambda: search(capsys, "note"), tip) == (first, [])


def test_a_search_uses_the_answers_of_a_tidy(repo, mem, capsys, monkeypatch):
    tip = work(repo, "open")
    write_facts(mem, [note(1, "open")])
    assert main(["tidy", "--auto"]) == 0
    assert asked(monkeypatch, lambda: search(capsys, "note"), tip)[1] == []


def test_a_kept_answer_hides_no_end(repo, mem, capsys):
    work(repo, "open")
    write_facts(mem, [note(1, "open")])
    assert fact_ids(search(capsys, "note"))
    land(repo, "open")
    assert "no match" in search(capsys, "note")


def test_the_weight_of_a_word_comes_from_live_notes_only(repo, mem, capsys):
    """Else the many notes that are over make `login` a common word, and the one live note on it
    falls below 20 others."""
    work(repo, "over")
    land(repo, "over")
    rows = [make_fact("f-20261001-0001", "The login page has one field.")]
    rows += [make_fact(f"f-20261001-1{n:03x}", f"The timeout of job {n}.") for n in range(30)]
    rows += [{**note(0x200 + n, "over"), "text": f"Work on login {n}."} for n in range(30)]
    write_facts(mem, rows)
    assert fact_ids(search(capsys, "login timeout"))[0] == "f-20261001-0001"
