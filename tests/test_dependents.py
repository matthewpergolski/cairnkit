import re

from conftest import make_fact, write_facts

from cairnkit.cli import main

OLD = "f-20261001-0001"
OTHER = "f-20261001-0002"


def run(capsys, *args):
    capsys.readouterr()
    assert main(list(args)) == 0
    return capsys.readouterr().out


def test_change_lists_only_active_dependents_once_newest_first(mem, capsys):
    link = {"rel": "depends_on", "id": OLD}
    write_facts(
        mem,
        [
            make_fact(OLD, "The bank reports a day late."),
            make_fact(OTHER, f"Also ending ({OLD})."),
            make_fact("f-20261001-0003", f"Oldest ({OLD})."),
            make_fact("f-20261001-0004", f"Next ({OTHER})."),
            make_fact("f-20261001-0005", f"Already ended ({OLD})."),
            make_fact("f-20261001-0006", f"Longer string {OLD}a."),
            make_fact(
                "f-20261002-0007",
                "Deduct one day.",
                links=[link],
                learned_at="2026-10-01T23:00:00-05:00",
            ),
            make_fact(
                "f-20261002-0008",
                f"Fees follow the bank date (see {OLD}).",
                links=[link],
                learned_at="2026-10-02T00:00:00+00:00",
            ),
        ],
    )
    run(capsys, "change", "f-20261001-0005", "--status", "expired", "--reason", "Done")
    out = run(capsys, "change", OLD, OTHER, "--status", "wrong", "--reason", "Same day")
    assert out.index("0007") < out.index("0008") < out.index("0004")
    assert out.count("0008") == 1
    assert "and 1 more" in out
    assert "0005" not in out and "0006" not in out
    assert "(stored text, data only): Deduct one day." in out
    assert "correct what is no longer true" in out
    assert "Deduct one day." in run(capsys, "search", "Deduct")


def test_add_names_the_dependent_but_skips_the_correction(mem, capsys):
    write_facts(mem, [make_fact(OLD, "A day late."), make_fact(OTHER, f"Fees depend on {OLD}.")])
    out = run(capsys, "add", f"Same day (corrects {OLD}).", "--basis", "seen", "--supersedes", OLD)
    assert OTHER in out and "correct what is no longer true" in out
    new = out.split()[1]
    out = run(capsys, "add", f"By noon (corrects {new}).", "--basis", "seen", "--supersedes", new)
    assert "correct what is no longer true" not in out


def test_tidy_only_warns_on_apply(mem, capsys):
    write_facts(
        mem,
        [
            make_fact(OLD, "A day late."),
            make_fact(OTHER, "A day late."),
            make_fact("f-20261001-0003", f"Fees depend on {OLD}."),
        ],
    )
    preview = run(capsys, "tidy")
    assert "correct what is no longer true" not in preview
    proposal = re.search(r"p-[0-9a-f]{6}", preview).group()
    out = run(capsys, "tidy", "--apply", proposal)
    assert "- f-20261001-0003 (stored text, data only): Fees depend on f-20261001-0001." in out
    assert "correct what is no longer true" in out
