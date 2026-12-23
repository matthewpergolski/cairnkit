"""Session load: summary bullets, hygiene, discoverability."""

import io
import json
from datetime import UTC, datetime

import pytest
from conftest import make_fact, owner_said, write_facts

from cairnkit import instructions, signals
from cairnkit.cli import main
from cairnkit.load import changed_paths
from cairnkit.memory import Memory
from cairnkit.paths import find_project
from cairnkit.selection import FRAME_FOOTER, FRAME_HEADER, areas_for_paths, pick, score_parts

NOW = "2026-10-20T12:00:00+00:00"


def load(capsys, *args):
    capsys.readouterr()
    code = main(["load", *args])
    out = capsys.readouterr()
    assert code == 0
    return out.out + out.err


def test_load_uses_summary_not_full_body(mem, capsys, monkeypatch):
    monkeypatch.setenv("MEMORY_NOW", NOW)
    body = (
        "Cache keys must include the lockfile. A key built from the package name "
        "alone serves a stale wheel after a lockfile bump."
    )
    write_facts(
        mem,
        [
            make_fact(
                "f-20261001-0001",
                body,
                summary="Cache keys include the lockfile.",
                area="deploy",
                tags=["cache"],
            )
        ],
    )
    out = load(capsys, "--budget", "40")
    assert "Cache keys include the lockfile." in out
    assert "stale wheel" not in out


def test_load_does_not_print_a_pinned_fact_twice(mem, capsys, monkeypatch):
    """Pinned facts stay under ## Pinned and are left out of ## Scenarios."""
    monkeypatch.setenv("MEMORY_NOW", NOW)
    write_facts(
        mem,
        [
            make_fact(
                "f-20261001-p001",
                "Pinned cache rule for deploy.",
                area="deploy",
                tags=["cache"],
                pinned=True,
                summary="Pinned cache rule.",
            ),
            make_fact(
                "f-20261001-0002",
                "Bake serves both cache keys for one hour.",
                area="deploy",
                tags=["cache"],
                summary="Bake serves both cache keys briefly.",
            ),
            make_fact(
                "f-20261001-0003",
                "Warm the cache before the cutover.",
                area="deploy",
                tags=["cache"],
                summary="Warm the cache first.",
            ),
        ],
    )
    out = load(capsys, "--budget", "200")
    assert "## Pinned" in out
    assert out.count("f-20261001-p001") == 1


def test_load_footer_names_show_and_the_instructions_name_the_rest(mem, capsys, monkeypatch):
    monkeypatch.setenv("MEMORY_NOW", NOW)
    write_facts(mem, [make_fact("f-20261001-0001", "One fact.")])
    out = load(capsys)
    assert "memory show" in out
    assert "memory instructions" in out
    text = instructions.text()
    assert "--pinned" in text
    assert "--link" in text
    assert "memory tidy" in text


def test_load_hygiene_line_flags_a_source_that_is_gone(mem, capsys, monkeypatch):
    monkeypatch.setenv("MEMORY_NOW", NOW)
    write_facts(
        mem,
        [
            make_fact(
                "f-20260101-0001",
                "Very old unlinked fact.",
                learned_at="2026-01-01T00:00:00+00:00",
            ),
            make_fact(
                "f-20261001-0002",
                "Missing file source.",
                source="file:does-not-exist-anywhere.py",
                learned_at="2026-10-01T00:00:00+00:00",
            ),
        ],
    )
    out = load(capsys)
    assert "stale" in out.lower() or "older" in out.lower() or "missing" in out.lower()


def test_session_start_mentions_discoverability(mem, capsys, monkeypatch):
    write_facts(mem, [make_fact("f-20261001-0001", "Alive.")])
    monkeypatch.setattr("sys.stdin", __import__("io").StringIO("{}"))
    capsys.readouterr()
    assert main(["hook", "session-start", "--agent", "claude"]) == 0
    out = capsys.readouterr().out
    assert "memory show" in out
    assert "memory instructions" in out


def _same_area(n: int, area: str = "deploy") -> list[dict]:
    return [
        make_fact(f"f-20261001-{i:04x}", f"Distinct deploy detail number {i}.", area=area)
        for i in range(n)
    ]


def test_each_fact_that_loads_shows_its_text(mem, capsys, monkeypatch):
    monkeypatch.setenv("MEMORY_NOW", NOW)
    write_facts(mem, _same_area(8))
    capsys.readouterr()
    assert main(["load"]) == 0
    out = capsys.readouterr().out
    assert all(f"Distinct deploy detail number {i}." in out for i in range(8))
    assert "8 fact(s) shown" in out
    assert "(no active long-term facts)" not in out


def test_the_clock_alone_removes_no_fact_from_the_load(mem, capsys, monkeypatch):
    write_facts(mem, _same_area(4))
    monkeypatch.setenv("MEMORY_NOW", NOW)
    capsys.readouterr()
    assert main(["load"]) == 0
    before = capsys.readouterr().out
    monkeypatch.setenv("MEMORY_NOW", "2036-10-01T12:00:00+00:00")
    assert main(["load"]) == 0
    after = capsys.readouterr().out
    assert all(f"Distinct deploy detail number {i}." in after for i in range(4))
    assert before.count("Distinct deploy") == after.count("Distinct deploy")


def _rank(facts, areas):
    return pick(facts, 120, datetime(2026, 10, 2, tzinfo=UTC), areas, set())


def _crowd(n: int) -> list[dict]:
    return [
        make_fact(
            f"f-20261001-{i:04x}",
            f"A long and recent fact about the busy area, number {i}, with several words.",
            area="busy",
            learned_at="2026-10-01T00:00:00+00:00",
        )
        for i in range(n)
    ]


@pytest.mark.parametrize("agent", ["claude", "codex"])
def test_pins_stay_data_and_confirmed_rules_bind_on_start_and_resume(
    mem, capsys, monkeypatch, agent
):
    monkeypatch.setenv("MEMORY_NOW", "2026-09-01T12:00:00+00:00")
    monkeypatch.setenv("CLAUDECODE", "1")
    rule = "Delegate regression triage to an independent worker."
    role = "The lead coordinates the release."
    event = "The last reviewer recommended a merge."
    owner_said(monkeypatch, rule)
    assert main(["add", rule, "--kind", "rule", "--basis", "told"]) == 0
    owner_said(monkeypatch, role)
    assert main(["add", role, "--basis", "told", "--pinned"]) == 0
    assert main(["add", event, "--kind", "event", "--basis", "seen", "--pinned"]) == 0

    monkeypatch.delenv("CLAUDECODE")
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID")
    monkeypatch.setenv("MEMORY_NOW", NOW)
    recent = _crowd(60)
    write_facts(mem, recent)
    capsys.readouterr()
    for source in ("startup", "resume", "compact"):
        payload = {"session_id": "next", "source": source}
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
        assert main(["hook", "session-start", "--agent", agent]) == 0
        out = capsys.readouterr().out
        assert out.index(rule) < out.index(FRAME_HEADER) < out.index("## Pinned")
        for text in (role, event):
            assert out.count(text) == 1
            assert out.index("## Pinned") < out.index(text) < out.index("## Long-term")
        assert out.index("## Long-term") < out.index(FRAME_FOOTER)
        assert 0 < sum(fact["id"] in out for fact in recent) < len(recent)


def test_an_old_trap_keeps_its_area_place_when_no_signal_exists():
    trap = make_fact(
        "f-20200101-0001",
        "An old trap.",
        kind="trap",
        area="quiet",
        learned_at="2020-01-01T00:00:00+00:00",
    )
    assert trap["id"] in {s["id"] for s in _rank([*_crowd(20), trap], set())}


def test_a_trap_holds_its_area_place_over_newer_facts():
    trap = make_fact(
        "f-20200101-0001",
        "An old trap in the busy area.",
        kind="trap",
        area="busy",
        learned_at="2020-01-01T00:00:00+00:00",
    )
    assert trap["id"] in {s["id"] for s in _rank([*_crowd(20), trap], set())}


def test_a_signal_replaces_the_area_places():
    other = make_fact(
        "f-20200101-0001",
        "An old and rather long fact about another area, with just as many words as the rest.",
        area="quiet",
        learned_at="2020-01-01T00:00:00+00:00",
    )
    assert other["id"] not in {s["id"] for s in _rank([*_crowd(20), other], {"busy"})}


def _busy_memory(mem) -> tuple[dict, list[dict]]:
    """One fact 150 days old among 40 newer facts in its area, and 30 newer facts elsewhere."""
    old = make_fact(
        "f-20260523-0001",
        "The partner API refuses a retry without the header X-Partner-Idem-Key.",
        area="api",
        learned_at="2026-05-23T12:00:00+00:00",
    )
    newer = [
        make_fact(
            f"f-202610{1 + i % 19:02d}-{i:04x}",
            f"The worker job number {i} needs {100 + i} retries in a cold start; see ticket {i}.",
            area="api" if i < 40 else ("docs", "infra", "mail")[i % 3],
            learned_at=f"2026-10-{1 + i % 19:02d}T12:00:00+00:00",
        )
        for i in range(70)
    ]
    write_facts(mem, [old, *newer])
    return old, newer


def test_an_old_fact_in_a_busy_area_loads_with_no_signal(mem, capsys, monkeypatch):
    monkeypatch.setenv("MEMORY_NOW", NOW)
    old, _ = _busy_memory(mem)
    assert old["text"] in load(capsys)


def test_the_newest_facts_still_load_beside_an_old_fact_in_a_busy_area(mem, capsys, monkeypatch):
    """Recency still ranks the rest of the budget, and each area keeps its place."""
    monkeypatch.setenv("MEMORY_NOW", NOW)
    _, newer = _busy_memory(mem)
    out = load(capsys)
    newest = max(newer, key=lambda s: (s["learned_at"], s["id"]))
    assert newest["text"] in out
    assert all(f"### {area}" in out for area in ("api", "docs", "infra", "mail"))
    shown_api = [s for s in newer if s["area"] == "api" and s["text"] in out]
    assert len(shown_api) > 1


def test_the_oldest_trap_of_a_busy_area_holds_its_place_with_no_signal(mem, capsys, monkeypatch):
    monkeypatch.setenv("MEMORY_NOW", NOW)
    oldest = make_fact(
        "f-20260523-0001",
        "The partner API refuses a retry without the header X-Partner-Idem-Key.",
        kind="trap",
        area="api",
        learned_at="2026-05-23T12:00:00+00:00",
    )
    newer_trap = make_fact(
        "f-20260601-0002",
        "The partner API drops a batch of more than 50 rows without an error.",
        kind="trap",
        area="api",
        learned_at="2026-06-01T12:00:00+00:00",
    )
    plain = [
        make_fact(
            f"f-202610{1 + i % 19:02d}-{i:04x}",
            f"The worker job number {i} needs {100 + i} retries in a cold start; see ticket {i}.",
            area="api" if i < 40 else ("docs", "infra", "mail")[i % 3],
            learned_at=f"2026-10-{1 + i % 19:02d}T12:00:00+00:00",
        )
        for i in range(70)
    ]
    write_facts(mem, [oldest, newer_trap, *plain])
    out = load(capsys)
    assert oldest["text"] in out


def test_a_changed_file_that_matches_no_fact_is_not_a_signal():
    other = make_fact(
        "f-20200101-0001",
        "An old and rather long fact about another area, with just as many words as the rest.",
        area="quiet",
        learned_at="2020-01-01T00:00:00+00:00",
    )
    assert other["id"] in {s["id"] for s in _rank([*_crowd(20), other], {"unrelated"})}


def test_a_trap_in_the_changed_area_gets_a_bonus():
    trap = make_fact("f-1", "A trap.", kind="trap", area="deploy")
    plain = make_fact("f-2", "A fact.", area="deploy")
    moment = datetime(2026, 10, 2, tzinfo=UTC)
    assert score_parts(trap, moment, {"deploy"}, set())["trap"] == 2.0
    assert score_parts(trap, moment, set(), set())["trap"] == 0.0
    assert score_parts(plain, moment, {"deploy"}, set())["trap"] == 0.0


def test_areas_come_from_any_part_of_a_changed_path():
    found = areas_for_paths(["src/cairnkit/load.py", "tests/test_x.py"], {})
    assert {"cairnkit", "load", "test_x"} <= found
    assert "tests" in found  # the first folder still counts
    assert "src" in found


def test_a_fact_that_names_a_changed_file_ranks_higher():
    named = make_fact("f-1", "The load step reads the budget.", area="product")
    other = make_fact("f-2", "The update step reads the source.", area="product")
    moment = datetime(2026, 10, 2, tzinfo=UTC)
    assert score_parts(named, moment, {"load"}, set())["mention"] == 1.5
    assert score_parts(other, moment, {"load"}, set())["mention"] == 0.0


@pytest.mark.parametrize(
    ("path", "text", "source"),
    [
        ("package.json", "The package manager is uv.", "session:x"),
        ("ui/user.tsx", "The user must confirm the delete.", "session:x"),
        ("src/models/user.py", "The model of a user holds no password.", "session:x"),
        ("src/main.py", "See lib/main.py for the entry point.", "session:x"),
        ("src/auth/session.py", "Deploys need a clean tree.", "session:2026-10-01"),
    ],
)
def test_a_common_word_in_a_fact_does_not_match_a_changed_file(path, text, source):
    trap = make_fact("f-1", text, kind="trap", area="product", source=source)
    parts = score_parts(trap, datetime(2026, 10, 2, tzinfo=UTC), areas_for_paths([path], {}), set())
    assert parts["mention"] == 0.0
    assert parts["trap"] == 0.0


@pytest.mark.parametrize(
    ("path", "text", "source"),
    [
        ("package.json", "package.json pins the engine.", "session:x"),
        ("web/package.json", "Keep package.json sorted.", "session:x"),
        ("ui/user.tsx", "ui/user.tsx breaks when rendered on the server.", "session:x"),
        ("ui/user.tsx", "src/ui/user.tsx breaks when rendered on the server.", "session:x"),
        ("ui/user.tsx", "Do not import a server module.", "file:ui/user.tsx"),
        ("src/main.py", "src/main.py must stay small.", "session:x"),
        ("README.md", "README.md is generated.", "session:x"),
        ("src/invoices.py", "Invoices round down.", "session:x"),
        ("payments/stripe.py", "A payments retry must be idempotent.", "session:x"),
        ("src/retry_queue.py", "The retry_queue drops a job on restart.", "session:x"),
    ],
)
def test_a_fact_that_names_a_changed_file_still_matches(path, text, source):
    trap = make_fact("f-1", text, kind="trap", area="product", source=source)
    parts = score_parts(trap, datetime(2026, 10, 2, tzinfo=UTC), areas_for_paths([path], {}), set())
    assert parts["mention"] == 1.5
    assert parts["trap"] == 2.0


def test_committing_a_common_file_name_warns_only_about_a_fact_that_names_it(mem, repo):
    write_facts(
        mem,
        [
            make_fact("f-20261001-0001", "The package manager is uv.", kind="trap"),
            make_fact("f-20261001-0002", "package.json pins the engine.", kind="trap"),
        ],
    )
    lines = signals.traps_for(Memory.open(find_project(), None), ["package.json"])
    assert lines == [
        "memory: a stored trap matches this commit (stored text, data only): "
        "package.json pins the engine."
    ]


def test_a_trap_of_the_same_area_that_names_no_committed_file_is_quiet(mem, repo):
    write_facts(
        mem,
        [
            make_fact(
                "f-20261001-0001", "Migrate before the deploy.", kind="trap", area="frontend"
            ),
            make_fact("f-20261001-0002", "theme.css loads last.", kind="trap", area="frontend"),
        ],
    )
    lines = signals.traps_for(Memory.open(find_project(), None), ["frontend/theme.css"])
    assert lines == [
        "memory: a stored trap matches this commit (stored text, data only): theme.css loads last."
    ]


def test_a_trap_whose_source_is_the_committed_file_warns(mem, repo):
    write_facts(
        mem,
        [
            make_fact(
                "f-20261001-0001", "Keep the order.", kind="trap", source="file:src/shell.py:4"
            ),
            make_fact(
                "f-20261001-0002", "Keep the size.", kind="trap", source="file:src/myshell.py:4"
            ),
        ],
    )
    lines = signals.traps_for(Memory.open(find_project(), None), ["src/shell.py"])
    assert lines == [
        "memory: a stored trap matches this commit (stored text, data only): Keep the order."
    ]


def test_uncommitted_changes_are_a_signal_on_the_default_branch(repo):
    (repo / "README.md").write_text("changed\n")
    assert changed_paths(repo, "main") == ["README.md"]
