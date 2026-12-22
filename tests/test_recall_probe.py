import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "evals" / "agents"))
from recall_probe import START, TARGET, classify


def test_probe_requires_connection_and_checks_actual_turn():
    assert classify([], False) == "no-request"
    assert classify(["hello"], False) == "not-connected"
    assert classify([START], False) == "quiet"
    assert classify([START], True) == "miss"
    assert classify([START + TARGET], True) == "first"
    assert classify([START, TARGET], True) == "later"
    assert classify([START + TARGET], False) == "noise"
    assert classify([START + "Possible context for this prompt"], False) == "noise"
