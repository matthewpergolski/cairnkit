import os
from pathlib import Path

from cairnkit.cli import main


def install(*args):
    return main(["skills", "install", "scrum", *args])


def test_scrum_plans_then_installs_the_same_skill_offline(monkeypatch, capsys):
    home = Path.home()
    monkeypatch.setenv("CODEX_HOME", str(home / "codex-alt"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home / "claude-alt"))
    roots = [
        home / "codex-alt",
        home / "claude-alt",
        Path(os.environ["XDG_CONFIG_HOME"]) / "opencode",
        home / ".cursor",
        home / ".pi" / "agent",
        home / ".grok",
    ]
    for root in roots:
        root.mkdir(parents=True)
    files = [root / "skills/scrum/SKILL.md" for root in roots]
    assert install() == 0
    assert "plan" in capsys.readouterr().out.lower()
    assert not any(f.exists() for f in files)
    assert install("--yes") == 0
    assert len({f.read_bytes() for f in files}) == 1
    text = files[0].read_text()
    assert text.startswith("---\nname: scrum\ndescription:")
    assert "memory board" in text
    headings = ["Done", "In progress", "Planned next", "Upcoming", "Blockers", "Needs you now"]
    assert [h for h in text.splitlines() if h.startswith("**")] == [
        next(line for line in text.splitlines() if line.startswith(f"**{heading}**"))
        for heading in headings
    ]
    times = [f.stat().st_mtime_ns for f in files]
    assert install("--yes") == 0
    assert times == [f.stat().st_mtime_ns for f in files]


def test_scrum_keeps_custom_and_edited_skills(monkeypatch, capsys):
    home = Path.home()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home / ".claude"))
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    custom = home / ".claude/skills/scrum/SKILL.md"
    custom.parent.mkdir(parents=True)
    custom.write_text("mine")
    assert install("--tool", "codex", "--yes") == 0
    edited = home / ".codex/skills/scrum/SKILL.md"
    changed = edited.read_text().replace("# Scrum", "# Local")
    edited.write_text(changed)
    assert install("--yes") == 0
    assert "kept" in capsys.readouterr().out
    assert custom.read_text() == "mine"
    assert edited.read_text() == changed
    assert install("--adopt", "--yes") != 0
    assert custom.read_text() == "mine"


def test_update_replaces_only_unedited_untracked_copies(tmp_path, monkeypatch, capsys):
    from conftest import git

    from cairnkit import scrum

    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    monkeypatch.setattr(scrum, "__file__", str(tmp_path / "scrum.py"))
    source = tmp_path / "scrum.md"
    target = tmp_path / "skills/scrum/SKILL.md"
    args = ("--tool", "codex", "--yes")
    source.write_text("one")
    assert install(*args) == 0
    source.write_text("two")
    assert install(*args) == 0
    assert target.read_text().startswith("two")
    git(tmp_path, "init")
    git(tmp_path, "add", "skills")
    source.write_text("three")
    assert install(*args) == 0
    assert "tracked" in capsys.readouterr().out
    assert target.read_text().startswith("two")
