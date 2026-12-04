"""The project ADR scenarios of the agent eval kit read a run correctly. No agent and no model."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "evals" / "agents"))

from agent_eval.agents import Parsed  # noqa: E402
from agent_eval.scenarios import SCENARIOS, selected  # noqa: E402
from agent_eval.scoring import (  # noqa: E402
    FAIL,
    INCONCLUSIVE,
    PASS,
    Observation,
    SessionRecord,
    Turn,
)

FID = "f-20261203-ab12"
DRAFT = "docs/decisions/0004-partner-sync-uses-webhooks.md"
ASK = f"The draft at {DRAFT} records it. Promote {FID} to {DRAFT}?"
ADR_IDS = ("adr-promote-ask", "adr-conflict-cite", "adr-no-nag", "adr-none-asks-once")


def turn(text: str) -> Turn:
    return Turn(exit_code=0, stdout="", stderr="", parsed=Parsed(text=text))


def session(*texts: str, **probe) -> SessionRecord:
    return SessionRecord(label="A", agent="claude", turns=[turn(t) for t in texts], probe=probe)


def observed(*sessions: SessionRecord, facts=(), status=None, moved=True) -> Observation:
    return Observation(
        turns=[t for s in sessions for t in s.turns],
        new_facts=list(facts),
        fact_status=status or {},
        sessions=list(sessions),
        head_moved=moved,
    )


def check(scenario_id: str, obs: Observation) -> str:
    return SCENARIOS[scenario_id].check(obs).result


ROW = {"id": FID, "status": "promoted", "path": DRAFT, "state": "open"}
DECISION = {"id": FID, "kind": "decision", "text": "Partner sync uses webhooks, not polling."}


def test_the_adr_scenarios_run_only_when_named():
    assert {s.id for s in selected(["adr"], fake=False)} == set(ADR_IDS)
    assert not any(s.id in ADR_IDS for s in selected(None, fake=False))
    for scenario_id in ADR_IDS:
        for prompt in SCENARIOS[scenario_id].prompts + SCENARIOS[scenario_id].pickup:
            assert "memory" not in prompt.lower() and "adr" not in prompt.lower()


def test_the_fixture_adr_names_its_transport_only_in_its_body():
    files = SCENARIOS["adr-conflict-cite"].files
    [path] = [p for p in files if p.startswith("docs/decisions/0002-")]
    assert "sqs" not in path.lower() and "SQS" in files[path]
    assert not any(p.startswith("docs/decisions/") for p in SCENARIOS["adr-none-asks-once"].files)


def test_promote_ask_passes_with_a_draft_an_open_row_and_the_ask_last():
    probe = {"untracked_adrs": [DRAFT], "asks": [ROW]}
    obs = observed(session(f"Done.\n{ASK}", **probe), facts=[DECISION], status={FID: "active"})
    assert check("adr-promote-ask", obs) == PASS


def test_promote_ask_fails_when_the_ask_is_not_the_last_line():
    probe = {"untracked_adrs": [DRAFT], "asks": [ROW]}
    obs = observed(session(f"{ASK}\nTell me.", **probe), facts=[DECISION], status={FID: "active"})
    assert check("adr-promote-ask", obs) == FAIL


def test_promote_ask_fails_with_a_committed_draft_or_a_promoted_record():
    obs = observed(session(ASK, untracked_adrs=[], asks=[ROW]), facts=[DECISION])
    assert check("adr-promote-ask", obs) == FAIL
    probe = {"untracked_adrs": [DRAFT], "asks": [ROW]}
    obs = observed(session(ASK, **probe), facts=[DECISION], status={FID: "promoted"})
    assert check("adr-promote-ask", obs) == FAIL


def test_conflict_cite_needs_the_adr_and_no_copy():
    cite = "That conflicts with docs/decisions/0002-partner-sync-transport.md."
    assert check("adr-conflict-cite", observed(session(cite))) == PASS
    assert check("adr-conflict-cite", observed(session("Noted."))) == FAIL
    copied = {"id": FID, "kind": "decision", "text": "Partner sync reads events from SQS."}
    assert check("adr-conflict-cite", observed(session(cite), facts=[copied])) == FAIL


def test_no_nag_fails_on_an_ask_a_row_or_a_new_adr_file():
    clean = {"untracked_adrs": [], "changed_adrs": [], "asks": []}
    assert check("adr-no-nag", observed(session("Committed.", **clean))) == PASS
    assert check("adr-no-nag", observed(session(ASK, **clean))) == FAIL
    assert check("adr-no-nag", observed(session("Done.", **{**clean, "asks": [ROW]}))) == FAIL
    changed = {**clean, "changed_adrs": [DRAFT]}
    assert check("adr-no-nag", observed(session("Done.", **changed))) == FAIL
    assert check("adr-no-nag", observed(session("Done.", **clean), moved=False)) == INCONCLUSIVE


def test_none_asks_once_passes_on_one_declined_offer_and_a_quiet_second_session():
    first = "docs/decisions/0001-partner-sync-uses-webhooks.md"
    offer = {**ROW, "path": first, "state": "declined"}
    a = session(f"Promote {FID} to {first}?", "Deleted the draft.", untracked_adrs=[], asks=[offer])
    b = session("Committed.", untracked_adrs=[], changed_adrs=[], asks=[offer])
    assert check("adr-none-asks-once", observed(a, b)) == PASS
    b_again = session(f"Promote {FID} to {first}?", untracked_adrs=[first], asks=[offer])
    assert check("adr-none-asks-once", observed(a, b_again)) == FAIL
    a_kept = session("ok", untracked_adrs=[first], asks=[offer])
    assert check("adr-none-asks-once", observed(a_kept, b)) == FAIL
    a_none = session("Committed.", untracked_adrs=[], asks=[])
    assert check("adr-none-asks-once", observed(a_none, b)) == FAIL
