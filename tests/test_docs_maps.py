"""cairnkit's own atlas pages, built from the code: lifecycles, hook flow, commands, areas."""

from __future__ import annotations

import re
from pathlib import Path

from conftest import HOOKRUN, SCHEMA, plant_cairnkit, write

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
    assert 'state "Any state but purged" as g_schema_STATUSES' in text
    assert "g_schema_STATUSES --> s_purged: memory purge" in text
    assert "Any -->" not in text, "no move starts at purged"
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
    open_note = (
        "Any open state is each value of `cards.OPEN`: `doing`, `blocked`, `next`, `backlog`."
    )
    assert open_note in text
    assert 'state "Any open state" as g_cards_OPEN' in text
    assert "g_cards_OPEN --> s_doing: a helper call names an open card" in text
    assert "Any --> s_doing: memory card start" in text
    assert "s_doing --> s_done" in text


def test_hook_page_routes_each_event_to_its_handler(mem: Path, repo: Path):
    plant_cairnkit(repo)
    assert main(["docs", "--force"]) == 0
    text = page(repo, "agent-session.md")
    assert "id: agent-session" in text and "kind: flow" in text
    table = {row[0]: row[1] for row in rows(text, "Event")}
    assert table == {
        "`pre-push`": "`hookrun.git_event`",
        "`post-merge`": "`hookrun.git_event`",
        "`session-start`": "`hookrun.session_start`",
        "`after-shell`": "`hookrun.after_shell`",
        "`post-tool`": "`hookrun.after_shell`",
        "`legacy` (not a `memory hook` choice)": "`hookrun.legacy`",
        "`stop`": "`hookrun.stop`",
        "`prompt`": "`hookrun.stop`",
    }
    git = text.split('subgraph Git["Git hooks (no payload)"]')[1].split("end")[0]
    agent = text.split('subgraph Agent["Agent hooks"]')[1].split("end")[0]
    assert '"pre-push"' in git and '"post-merge"' in git and '"session-start"' not in git
    assert '"session-start"' in agent and '"prompt"' in agent and '"pre-push"' not in agent


def test_a_new_hook_branch_fails_the_check(mem: Path, repo: Path, capsys):
    plant_cairnkit(repo)
    assert main(["docs", "--force"]) == 0
    capsys.readouterr()
    branch = '    if event == "prompt":\n        return prompt(project, payload)\n'
    plant_cairnkit(repo, hookrun=HOOKRUN.replace("    return stop(", branch + "    return stop("))
    assert main(["docs", "--check"]) == 1
    assert capsys.readouterr().out == "docs/state/agent-session.md\n"


def test_architecture_lists_the_commands_that_argparse_shows(mem: Path, repo: Path):
    plant_cairnkit(repo)
    assert main(["docs", "--force"]) == 0
    table = {row[0]: row[1] for row in rows(page(repo, "architecture.md"), "Command")}
    assert table == {
        "`memory add`": "write a new fact",
        "`memory keep`": "make a short-term fact long-term",
        "`memory card`": "add a card to the board, or move one",
        "`memory card add`": "write a new card",
        "`memory card start`": "doing now",
        "`memory card show`": "print one card",
    }


def test_a_gone_source_drops_its_page_and_its_root_box(mem: Path, repo: Path, capsys):
    plant_cairnkit(repo)
    assert main(["docs", "--force"]) == 0
    gone = "def other():\n    return None\n"
    plant_cairnkit(repo, hookrun=gone, schema="STATUSES = []\n", cli="def (\n")
    capsys.readouterr()
    assert main(["docs", "--force"]) == 0
    out = capsys.readouterr().out
    assert "removed docs/state/agent-session.md" in out
    assert "removed docs/state/fact-lifecycle.md" in out
    root = page(repo, "README.md")
    assert "agent-session" not in root and "fact-lifecycle" not in root
    assert "card-lifecycle" in root
    assert "## Commands" not in page(repo, "architecture.md")


def test_root_has_one_box_per_child_page(mem: Path, repo: Path):
    plant_cairnkit(repo)
    assert main(["docs", "--force"]) == 0
    root = page(repo, "README.md")
    links = re.findall(r"^  (\w+): (\S+)$", root, re.MULTILINE)
    assert sorted(target for _, target in links) == [
        "agent-session",
        "architecture",
        "card-lifecycle",
        "fact-lifecycle",
    ]
    for node, _ in links:
        assert f"    {node}[" in root


AREAS = (("store", ("store", "memory")), ("tools", ("cli", "hook*")), ("all", ("*",)))


def test_area_map_links_areas_by_any_import_and_the_first_area_wins(repo: Path):
    from cairnkit.docs_inventory import inventory
    from cairnkit.docs_maps import area_map

    plant_cairnkit(repo, extra="x = 1\n")
    found = area_map(inventory(repo), (*AREAS[:2], ("schema", ("schema", "store"))))
    assert found.areas == (
        ("store", ("memory", "store")),
        ("tools", ("cli", "hookrun")),
        ("schema", ("schema",)),
    )
    assert found.unsorted == ("cards", "extra", "state")
    assert ("store", "store") not in found.links
    assert ("Unsorted", "schema") in found.links, "state imports schema at the top"
    assert dict(found.imports_from)["memory"] == (), "an import in one area is no link"
    assert dict(found.imports_from)["state"] == ("schema",)


def test_area_map_counts_an_import_inside_a_function(repo: Path):
    from cairnkit.docs_inventory import inventory
    from cairnkit.docs_maps import area_map

    plant_cairnkit(repo, memory="def load():\n    from cairnkit import cli\n")
    found = area_map(inventory(repo), AREAS)
    assert ("store", "tools") in found.links


def test_architecture_draws_areas_with_pages_and_no_counts(mem: Path, repo: Path, capsys):
    folder = plant_cairnkit(repo, extra="from cairnkit import store\n")
    assert main(["docs", "--force"]) == 0
    first = {p.relative_to(repo): p.read_bytes() for p in state_dir(repo).rglob("*.md")}
    text = page(repo, "architecture.md")
    assert 'a_Unsorted["Unsorted: extra"]' in text
    assert "a_Unsorted --> a_core" in text
    assert "  a_core: area-core" in text
    assert not re.search(r"--> *\|", text), "no label or count on an arrow"
    core = page(repo, "areas/core.md")
    assert "parent: architecture" in core and "id: area-core" in core
    assert {row[0] for row in rows(core, "Module")} == {
        "`memory`",
        "`schema`",
        "`state`",
        "`store`",
    }
    (folder / "extra.py").unlink()
    capsys.readouterr()
    assert main(["docs", "--force"]) == 0
    assert "Unsorted" not in page(repo, "architecture.md")
    write(folder / "extra.py", "from cairnkit import store\n")
    assert main(["docs", "--force"]) == 0
    second = {p.relative_to(repo): p.read_bytes() for p in state_dir(repo).rglob("*.md")}
    assert first.keys() == second.keys()
    assert all(first[k] == second[k] for k in first if k.name != "README.md")


WRITES = """\
from dataclasses import dataclass

STATES = ("open", "shut", "lost")
LOST = "lost"
OTHER = "other"


@dataclass(frozen=True)
class Change:
    id: str
    state: str


def made(card, state):
    return {"id": card, "state": state}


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


def by_dataclass(card):
    return Change(card, "shut")


def by_dict_param(card):
    return made(card, "open")


def by_constant(card):
    card["state"] = LOST


def by_update(card):
    card.update(state="shut")


def not_writes(card, response, name):
    since(card, "lost")
    response(status=503)
    card["state"] = name
    card["state"] = "unknown"
    card["state"] = OTHER
    card["note"] = "open"
    response(state=name)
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
        ("cards.by_dataclass", "shut"),
        ("cards.by_dict_param", "open"),
        ("cards.by_constant", "lost"),
        ("cards.by_update", "shut"),
    }


def test_literal_writes_reads_a_constant_of_another_module(repo: Path):
    from cairnkit.docs_inventory import inventory
    from cairnkit.docs_maps import Lifecycle, literal_writes

    board = "from cairnkit import cards\n\n\ndef park(card):\n    cards.moved(card, cards.LOST)\n"
    plant_cairnkit(repo, cards=WRITES, board=board)
    lifecycle = Lifecycle("x", "X", "cards", "STATES", "state", (), ())
    writes = {(w.writer, w.value) for w in literal_writes(inventory(repo), lifecycle)}
    assert ("board.park", "lost") in writes


def test_literal_writes_needs_the_set_as_a_literal(repo: Path):
    assert writes_of(repo, WRITES.replace('("open", "shut", "lost")', "tuple(NAMES)")) == set()


def routes_of(repo: Path, hookrun: str):
    from cairnkit.docs_inventory import inventory
    from cairnkit.docs_maps import hook_routes

    plant_cairnkit(repo, hookrun=hookrun)
    return hook_routes(inventory(repo), ("pre-push", "post-merge", "session-start", "stop"))


def test_hook_routes_read_the_payload_by_any_call(repo: Path):
    text = HOOKRUN.replace("payload = read_payload()", "payload = hooks_io.read_payload() or {}")
    routes = routes_of(repo, text)
    assert [(r.events[0], r.payload) for r in routes][:2] == [
        ("pre-push", False),
        ("session-start", True),
    ]


def test_hook_routes_fail_loud_on_a_branch_they_cannot_read(repo: Path):
    unread = (
        HOOKRUN.replace('if event in ("pre-push", "post-merge"):', "if event in GIT:"),
        HOOKRUN.replace(
            'if event in ("after-shell", "post-tool"):',
            'if event == "after-shell" or event == "post-tool":',
        ),
        HOOKRUN.replace(
            '    if event == "legacy":\n        return legacy(project)\n',
            '    if event == "legacy":\n        return legacy(project)\n    else:\n        pass\n',
        ),
        HOOKRUN.replace(
            '    if event == "legacy":\n        return legacy(project)\n',
            '    match event:\n        case "legacy":\n            return legacy(project)\n',
        ),
    )
    for text in unread:
        assert text != HOOKRUN
        assert "inline" in {route.handler for route in routes_of(repo, text)}, text
    assert "inline" not in {route.handler for route in routes_of(repo, HOOKRUN)}
