from conftest import git

from cairnkit.cli import main

START = "<!-- cairnkit:start -->"
END = "<!-- cairnkit:end -->"


def test_instructions_cover_the_rules(capsys):
    assert main(["instructions"]) == 0
    out = capsys.readouterr().out
    for needle in (
        "memory add",
        "--short",
        "superseded",
        "expired",
        "wrong",
        "secret",
        "by hand",
        "memory load",
    ):
        assert needle in out, needle


def test_the_instructions_and_session_rules_name_the_promote_step(capsys):
    """An agent that followed them marked a fact that a skill now holds `expired`."""
    from cairnkit.discover import RULES_SHORT

    promote = "--status promoted --held-by FILE"
    assert main(["instructions"]) == 0
    words = " ".join(capsys.readouterr().out.split())
    assert f"memory change ID {promote} --reason" in words
    assert promote in " ".join(RULES_SHORT.split())


def test_the_instructions_say_a_to_do_is_no_ask_and_how_to_ask_a_decision(capsys):
    assert main(["instructions"]) == 0
    words = " ".join(capsys.readouterr().out.split())
    assert "A to-do for the owner" in words and "is no ask and saves nothing" in words
    assert 'Ask a decision as "Shall I <your recommended default>?"' in words


def test_init_does_not_write_instructions_by_default(repo):
    assert main(["init"]) == 0
    assert not (repo / "AGENTS.md").exists()
    assert not (repo / "CLAUDE.md").exists()


def test_write_instructions_adds_one_marked_block(repo):
    (repo / "AGENTS.md").write_text("# Rules\n\nBe kind.\n")
    assert main(["init", "--write-instructions"]) == 0
    assert main(["init", "--write-instructions"]) == 0
    agents = (repo / "AGENTS.md").read_text()
    assert agents.startswith("# Rules\n\nBe kind.\n")
    assert START not in agents
    text = (repo / "CLAUDE.local.md").read_text()
    assert text.count(START) == 1 and text.count(END) == 1
    assert "memory add" in text


def test_write_instructions_migrates_an_old_block_out_of_tracked(repo):
    (repo / "AGENTS.md").write_text(f"top\n{START}\nold text\n{END}\nbottom\n")
    assert main(["init", "--write-instructions"]) == 0
    text = (repo / "AGENTS.md").read_text()
    assert "old text" not in text and START not in text
    assert text.startswith("top\n") and "bottom\n" in text
    assert START in (repo / "CLAUDE.local.md").read_text()


def test_instructions_file_can_be_chosen(repo):
    assert main(["init", "--write-instructions", "--instructions-file", "docs/RULES.md"]) == 0
    assert START in (repo / "docs" / "RULES.md").read_text()


def test_dry_run_does_not_write_instructions(repo):
    assert main(["init", "--dry-run", "--write-instructions"]) == 0
    assert not (repo / "AGENTS.md").exists()
    assert not (repo / "CLAUDE.local.md").exists()


def test_default_writes_a_local_ignored_file(repo):
    (repo / "AGENTS.md").write_text("# Shared rules\n")
    git(repo, "add", "AGENTS.md")
    git(repo, "commit", "-q", "-m", "rules")
    assert main(["init", "--write-instructions"]) == 0
    agents = (repo / "AGENTS.md").read_text()
    assert agents == "# Shared rules\n"
    local = repo / "CLAUDE.local.md"
    assert START in local.read_text()
    assert not (repo / "AGENTS.local.md").exists()
    assert "CLAUDE.local.md" in (repo / ".git" / "info" / "exclude").read_text().splitlines()
    git(repo, "check-ignore", "-q", "CLAUDE.local.md")
    assert git(repo, "status", "--porcelain").strip() == ""


def test_local_file_can_be_chosen(repo):
    assert main(["init", "--write-instructions", "--instructions-file", "AGENTS.local.md"]) == 0
    assert START in (repo / "AGENTS.local.md").read_text()
    git(repo, "check-ignore", "-q", "AGENTS.local.md")


def test_text_outside_the_block_is_never_changed(repo):
    body = "# Rules\n\nKeep this.\n"
    (repo / "AGENTS.md").write_text(body + START + "\nold\n" + END + "\n\nAfter.\n")
    assert main(["init", "--write-instructions"]) == 0
    text = (repo / "AGENTS.md").read_text()
    assert text.startswith(body) and "\nAfter.\n" in text
    assert START not in text


def test_local_mode_refuses_a_tracked_file(repo):
    (repo / "AGENTS.md").write_text("# Shared rules\n")
    git(repo, "add", "AGENTS.md")
    git(repo, "commit", "-q", "-m", "rules")
    assert main(["init", "--write-instructions", "--instructions-file", "AGENTS.md"]) == 1
    assert (repo / "AGENTS.md").read_text() == "# Shared rules\n"


def test_local_mode_refuses_a_tracked_claude_local_file(repo):
    (repo / "CLAUDE.local.md").write_text("# Mine\n")
    git(repo, "add", "CLAUDE.local.md")
    git(repo, "commit", "-q", "-m", "local")
    assert main(["init", "--write-instructions"]) == 1
    assert (repo / "CLAUDE.local.md").read_text() == "# Mine\n"


def test_kinds_line_lists_every_kind(capsys):
    from cairnkit.schema import BASES, KINDS

    main(["instructions"])
    out = capsys.readouterr().out
    [line] = [x for x in out.splitlines() if "Kinds:" in x]
    assert line.strip() == f"Kinds: {', '.join(KINDS)}. Basis: {', '.join(BASES)}."


def test_the_rules_block_names_no_link_that_may_not_lead_to_the_memory(repo, capsys, monkeypatch):
    memdir = repo.parent / "elsewhere"
    assert main(["init", "--path", str(memdir)]) == 0
    (repo / "memory-bank").unlink()
    monkeypatch.setenv("MEMORY_DIR", str(memdir))
    capsys.readouterr()
    assert main(["instructions"]) == 0
    assert "memory-bank" not in capsys.readouterr().out
