"""The tables of cairnkit's own atlas against the real `src/cairnkit`: a row the code does not hold,
or code that no row holds, fails here, so the pages cannot drift from the code."""

from __future__ import annotations

import argparse
import importlib
import inspect
from functools import cache
from pathlib import Path

import pytest

from cairnkit import hookrun
from cairnkit.cli import build_parser
from cairnkit.docs_inventory import ProjectInventory, inventory
from cairnkit.docs_maps import (
    ANY,
    CREATED,
    Group,
    area_map,
    claims,
    hook_routes,
    literal_writes,
    module_files,
    parser,
    set_values,
    state_values,
)
from cairnkit.docs_pages_cairnkit import AREAS, LIFECYCLES

REPO = Path(__file__).resolve().parents[1]


@cache
def real() -> ProjectInventory:
    return inventory(REPO)


@pytest.mark.parametrize("lifecycle", LIFECYCLES, ids=lambda lc: lc.page)
def test_each_state_has_a_way_in(lifecycle):
    values = state_values(real(), lifecycle)
    assert values, f"{lifecycle.module}.{lifecycle.name} is not a literal tuple of str"
    targets = {move.target for move in lifecycle.transitions}
    assert set(values) - targets == set(), "a state that no row moves to"
    assert set(lifecycle.extra) - targets == set(), "an extra value that no row moves to"


@pytest.mark.parametrize("lifecycle", LIFECYCLES, ids=lambda lc: lc.page)
def test_each_row_names_a_known_state(lifecycle):
    states = set(state_values(real(), lifecycle) or ()) | set(lifecycle.extra)
    for move in lifecycle.transitions:
        if isinstance(move.source, Group):
            group = set_values(real(), move.source.module, move.source.name)
            assert group, f"{move.source} is not a literal tuple of str"
            assert set(group) <= states, move
        else:
            assert move.source in states | {CREATED, ANY}, move
        assert move.target in states, move


@pytest.mark.parametrize("lifecycle", LIFECYCLES, ids=lambda lc: lc.page)
def test_each_writer_is_in_the_code(lifecycle):
    for move in lifecycle.transitions:
        module, *names = move.writer.split(".")
        found = importlib.import_module(f"cairnkit.{module}")
        for name in names:
            found = getattr(found, name, None)
        assert callable(found), f"{move.writer} is gone"


@pytest.mark.parametrize("lifecycle", LIFECYCLES, ids=lambda lc: lc.page)
def test_each_literal_write_has_a_row(lifecycle):
    rows = {(move.writer, move.target) for move in lifecycle.transitions}
    writes = literal_writes(real(), lifecycle)
    assert writes, "the write rule finds nothing, so it no longer sees the code"
    missing = sorted((w.writer, w.value) for w in writes if (w.writer, w.value) not in rows)
    assert missing == [], "a write that no row of the table holds"


@pytest.mark.parametrize("lifecycle", LIFECYCLES, ids=lambda lc: lc.page)
def test_each_label_draws_in_mermaid(lifecycle):
    for move in lifecycle.transitions:
        assert move.label and not set(move.label) & set(";#\n\"'"), move


def _shown(found: argparse.ArgumentParser, path: tuple[str, ...] = ()):
    """Each command that argparse lists in its help, as (path, help), in its own order."""
    for action in found._actions:
        if isinstance(action, argparse._SubParsersAction):
            for choice in action._choices_actions:
                yield (*path, choice.dest), choice.help
                yield from _shown(action.choices[choice.dest], (*path, choice.dest))


def test_the_command_table_is_what_argparse_shows():
    found = parser(real())
    assert found is not None
    drawn = [(command.path, command.help) for command in found.commands]
    assert drawn == list(_shown(build_parser()))


def test_the_hook_flow_routes_each_choice_once():
    found = parser(real())
    assert found is not None
    choices = found.choices[(("hook",), "event")]
    routes = hook_routes(real(), choices)
    assert routes
    routed = [event for route in routes for event in route.events]
    assert sorted(routed) == sorted(choices), "an event with no route, or with two"
    assert all(route.handler != "inline" for route in routes)


class _Ran(Exception):
    pass


def test_the_hook_flow_is_what_run_hook_does(monkeypatch):
    """Each handler of `hookrun` is a stub, so a call of `run_hook` names the handler it ran."""
    found = parser(real())
    assert found is not None
    choices = found.choices[(("hook",), "event")]
    drawn = {event: route for route in hook_routes(real(), choices) or () for event in route.events}
    read = []

    def stub(name):
        def ran(*_args, **_kwargs):
            raise _Ran(f"hookrun.{name}")

        return ran

    handlers = [
        name
        for name, value in vars(hookrun).items()
        if inspect.isfunction(value) and value.__module__ == hookrun.__name__
    ]
    for name in set(handlers) - {"run_hook"}:
        monkeypatch.setattr(hookrun, name, stub(name))
    monkeypatch.setattr(hookrun, "read_payload", lambda: read.append(True) or {})
    monkeypatch.delenv("GROK_HOOK_EVENT", raising=False)
    for event in choices:
        read.clear()
        with pytest.raises(_Ran) as ran:
            hookrun.run_hook(None, None, event, "claude")
        route = drawn.get(event)
        assert route, f"{event} has no route on the page"
        assert (str(ran.value), bool(read)) == (route.handler, route.payload), event


def test_each_area_pattern_claims_a_module_and_each_module_has_an_area():
    stems = list(module_files(real()))
    for area, patterns in AREAS:
        for pattern in patterns:
            assert any(claims(pattern, s) for s in stems), f"{area}: {pattern} claims no module"
    assert len({area for area, _ in AREAS}) == len(AREAS), "an area named twice"
    assert area_map(real(), AREAS).unsorted == (), "a module that no area claims"
