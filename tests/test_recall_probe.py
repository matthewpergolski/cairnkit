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


def test_opencode_title_is_not_an_agent_turn():
    from recall_probe import agent_request

    title = {
        "role": "system",
        "content": "You name conversations so the user can find them later.",
    }
    assert not agent_request("opencode", {"messages": [title]})
    assert agent_request("opencode", {"messages": [title], "tools": [{"name": "read"}]})
    assert agent_request("opencode", {"messages": [{"role": "user", "content": title["content"]}]})


def test_thought_requires_a_successful_read_and_one_decision_in_the_next_request():
    from recall_probe import classify_read

    result = {"type": "tool_result", "tool_use_id": "toolu_probe", "content": "REPORT"}
    first = {"system": START}
    second = {"messages": [{"role": "user", "content": [result]}]}
    assert classify_read([first], False, "REPORT") == "no-read"
    assert classify_read([first, second], False, "REPORT") == "quiet"
    assert classify_read([first, second, {"system": TARGET}], True, "REPORT") == "miss"
    second["system"] = TARGET * 2
    assert classify_read([first, second], True, "REPORT") == "duplicate"
    second["system"] = TARGET
    assert classify_read([first, second], True, "REPORT") == "after-read"
    assert classify_read([first, second], False, "REPORT") == "noise"
    assert classify_read([first, second], True, "OTHER") == "read-failed"
    assert classify_read([{"system": START + TARGET}, second], True, "REPORT") == "already-loaded"
    result["is_error"] = True
    assert classify_read([first, second], True, "REPORT") == "read-failed"
