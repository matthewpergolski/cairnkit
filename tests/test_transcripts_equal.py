"""The readers of transcripts.py, through the adapter of owner_evidence, give the turns that the
old readers of owner_evidence gave, on each fixture made with a real agent CLI."""

from __future__ import annotations

from pathlib import Path

import pytest

from cairnkit import owner_evidence, transcripts

FIXTURES = Path(__file__).parent / "fixtures" / "transcripts"
CASES = [
    (agent, path)
    for agent in ("claude", "codex")
    for path in sorted((FIXTURES / agent).rglob("*.jsonl"))
]
WIDTHS = (owner_evidence.TAIL_BYTES, owner_evidence.PROOF_BYTES, 2048, 6000, 9000)


@pytest.mark.parametrize("width", WIDTHS)
@pytest.mark.parametrize(("agent", "path"), CASES, ids=[p.name for _, p in CASES])
def test_the_adapter_gives_the_old_turns(agent, path, width):
    old = list(owner_evidence.READERS[agent](owner_evidence._tail_lines(str(path), width)))
    new = owner_evidence._turns(transcripts.read(agent, str(path), width).events)
    assert old or width < owner_evidence.TAIL_BYTES
    assert new == old
