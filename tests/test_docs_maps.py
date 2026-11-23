"""cairnkit's own atlas pages, built from the code: lifecycles, hook flow, commands, areas."""

from __future__ import annotations

from pathlib import Path

from conftest import SCHEMA, plant_cairnkit, write

from cairnkit.cli import main


def state_dir(repo: Path) -> Path:
    return repo / "docs" / "state"


def page(repo: Path, name: str) -> str:
    return (state_dir(repo) / name).read_text(encoding="utf-8")


def rows(text: str, first: str) -> list[list[str]]:
    """The body rows of the Markdown table whose header starts with `first`."""
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(f"| {first} |"))
    found = []
    for line in lines[start + 2 :]:
        if not line.startswith("|"):
            break
        found.append([cell.strip() for cell in line.strip("|").split(" | ")])
    return found


def test_fact_page_draws_each_status_and_the_purge(mem: Path, repo: Path):
    plant_cairnkit(repo)
    assert main(["docs", "--force"]) == 0
    text = page(repo, "fact-lifecycle.md")
    for value in ("active", "superseded", "expired", "wrong", "promoted", "purged"):
        assert f'state "{value}" as s_{value}' in text
    assert 'state "Any state" as Any' in text
    assert "Any --> s_purged: memory purge" in text
    writers = {row[3] for row in rows(text, "From")}
    assert {"`writing.purge_fact`", "`writing.keep_fact`", "`writing._one_change`"} <= writers
    assert "read time: end date or merged branch" in text


def test_a_new_status_fails_the_check(mem: Path, repo: Path, capsys):
    plant_cairnkit(repo)
    assert main(["docs", "--force"]) == 0
    capsys.readouterr()
    write(repo / "src" / "cairnkit" / "schema.py", SCHEMA.replace('"promoted"', '"promoted", "x"'))
    assert main(["docs", "--check"]) == 1
    assert capsys.readouterr().out == "docs/state/fact-lifecycle.md\n"


def test_card_page_draws_each_state_from_the_table(mem: Path, repo: Path):
    plant_cairnkit(repo)
    assert main(["docs", "--force"]) == 0
    text = page(repo, "card-lifecycle.md")
    assert "id: card-lifecycle" in text and "kind: statechart" in text
    for value in ("backlog", "next", "doing", "blocked", "done", "dropped"):
        assert f'state "{value}" as s_{value}' in text
    assert "An arrow from Any state starts at each state that its writer accepts." in text
    assert "s_doing --> s_done" in text


WRITES = """\
STATES = ("open", "shut", "lost")


def moved(card, state, by):
    card["state"] = state
    return card


def since(card, state):
    return [line for line in card["history"] if line["state"] == state]


def by_key(card):
    card["state"] = "open"


def by_attr(card):
    card.state = "shut"


def by_dict():
    return {"state": "open", "other": "lost"}


def by_call(card):
    moved(card, "shut", "me")


def by_keyword(card):
    moved(card, by="me", state="lost")


def outer(card):
    def inner(card):
        return moved(card, "lost", "me")

    return inner(card)


class Board:
    def close(self, card):
        card["state"] = "shut"


def not_writes(card, response, name):
    since(card, "lost")
    response(status=503)
    card["state"] = name
    card["state"] = "unknown"
    card["note"] = "open"
"""


def writes_of(repo: Path, text: str, *, elsewhere: str = "") -> set[tuple[str, str]]:
    from cairnkit.docs_inventory import inventory
    from cairnkit.docs_maps import Lifecycle, literal_writes

    plant_cairnkit(repo, cards=text)
    if elsewhere:
        write(repo / "scripts" / "seed.py", elsewhere)
    lifecycle = Lifecycle("x", "X", "cards", "STATES", "state", (), ())
    return {(w.writer, w.value) for w in literal_writes(inventory(repo), lifecycle)}


def test_literal_writes_finds_each_form_by_its_outer_function(repo: Path):
    assert writes_of(repo, WRITES, elsewhere='def seed():\n    return {"state": "open"}\n') == {
        ("cards.by_key", "open"),
        ("cards.by_attr", "shut"),
        ("cards.by_dict", "open"),
        ("cards.by_call", "shut"),
        ("cards.by_keyword", "lost"),
        ("cards.outer", "lost"),
        ("cards.Board.close", "shut"),
    }


def test_literal_writes_needs_the_set_as_a_literal(repo: Path):
    assert writes_of(repo, WRITES.replace('("open", "shut", "lost")', "tuple(NAMES)")) == set()
