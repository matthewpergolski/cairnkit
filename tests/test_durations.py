from types import SimpleNamespace
from unittest.mock import Mock


def test_slowest_files_sum_all_phases_and_limit_output():
    from conftest import pytest_terminal_summary

    reports = [SimpleNamespace(nodeid=f"{i}.py::test", duration=i, when="call") for i in range(26)]
    setup = SimpleNamespace(nodeid="1.py::test", duration=29, when="setup")
    reporter = Mock(stats={"passed": reports, "": [setup]})
    pytest_terminal_summary(reporter)
    note, *lines = [call.args[0].split() for call in reporter.write_line.call_args_list]
    assert "Parallel" in note
    assert lines == [["30.00s", "1.py"], *[[f"{i}.00s", f"{i}.py"] for i in range(25, 1, -1)]]
