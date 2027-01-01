"""The tool version that last wrote a repo's files, and `memory init --refresh`."""

from __future__ import annotations

import json
import subprocess

import pytest
from conftest import add_worktree, cut_git, git, git_that_lists_nothing

from cairnkit import __version__, adapters, githook, hooks_cmd, instructions, refresh
from cairnkit.cli import main
from cairnkit.paths import find_project

OLD_BLOCK = f"{instructions.START}\n## Project memory\n\nOld text.\n{instructions.END}\n"


def stamp(repo):
    return json.loads((repo.parent / "proj.memory" / refresh.STAMP).read_text())


def test_refresh_migrates_tracked_blocks_and_leaves_hand_written_text(repo, capsys):
    assert main(["init"]) == 0
    agents = repo / "AGENTS.md"
    agents.write_text(f"# Team rules\n\nUse uv.\n\n{OLD_BLOCK}\nMore team text.\n")
    claude = repo / "CLAUDE.md"
    claude.write_text("@AGENTS.md\n")
    local = repo / "CLAUDE.local.md"
    local.write_text(f"# Mine\n\n{OLD_BLOCK}")
    assert main(["init", "--refresh"]) == 0
    first = agents.read_text()
    assert instructions.START not in first
    assert "Old text." not in first
    assert first.startswith("# Team rules\n\nUse uv.\n\n")
    assert first.endswith("\nMore team text.\n")
    assert local.read_text().startswith("# Mine\n\n")
    assert instructions.block() in local.read_text()
    for _ in range(2):
        assert main(["init", "--refresh"]) == 0
        assert agents.read_text() == first
    assert claude.read_text() == "@AGENTS.md\n"  # no markers: never appended
    out = capsys.readouterr().out
    assert "remove the rules block" in out and "update the rules block" in out


def test_refresh_changes_no_rules_file_that_another_worktree_tracks(repo, capsys):
    """Each worktree has its own index, so git gets the question there."""
    assert main(["init"]) == 0
    other = add_worktree(repo, "feat")
    (other / "CLAUDE.md").write_text(f"Team text.\n{OLD_BLOCK}")
    git(other, "add", "CLAUDE.md")
    git(other, "commit", "-qm", "rules")
    capsys.readouterr()
    for _ in range(2):
        assert main(["init", "--refresh"]) == 0
        assert git(other, "status", "--porcelain", "--", "CLAUDE.md") == ""
        out = capsys.readouterr().out
        assert f"note: {other / 'CLAUDE.md'} is tracked by git" in out and "by hand" in out
    assert not (repo / "CLAUDE.local.md").exists()  # this checkout holds no old block


def test_refresh_cleans_an_untracked_rules_file_when_only_this_checkout_tracks_it(repo):
    assert main(["init"]) == 0
    other = add_worktree(repo, "feat")
    (other / "AGENTS.md").write_text(f"Mine.\n{OLD_BLOCK}")
    (repo / "AGENTS.md").write_text("Team text.\n")
    git(repo, "add", "AGENTS.md")
    assert main(["init", "--refresh"]) == 0
    assert (other / "AGENTS.md").read_text() == "Mine.\n"


def test_refresh_changes_no_tracked_file_through_a_link(repo, capsys):
    assert main(["init"]) == 0
    (repo / "AGENTS.md").write_text(f"Team text.\n{OLD_BLOCK}")
    git(repo, "add", "AGENTS.md")
    git(repo, "commit", "-qm", "rules")
    (repo / "CLAUDE.md").symlink_to("AGENTS.md")
    assert main(["init", "--refresh"]) == 0
    assert git(repo, "status", "--porcelain", "--", "AGENTS.md") == ""
    assert "note: tracked CLAUDE.md" in capsys.readouterr().out


@pytest.mark.parametrize("place", ["another repo", "another worktree", "a repo in a folder"])
@pytest.mark.parametrize("linked_in", ["this checkout", "a worktree"])
def test_refresh_changes_no_tracked_file_out_of_the_checkout(repo, capsys, place, linked_in):
    assert main(["init"]) == 0
    here = repo if linked_in == "this checkout" else add_worktree(repo, "linked")
    if place == "another worktree":
        other = add_worktree(repo, "feat")
    else:
        other = (here if place == "a repo in a folder" else repo.parent) / "team"
        git(repo, "init", "-q", str(other))
        git(other, "config", "user.name", "Test")
        git(other, "config", "user.email", "test@example.invalid")
    (other / "RULES.md").write_text(f"Team text.\n{OLD_BLOCK}")
    git(other, "add", "RULES.md")
    git(other, "commit", "-qm", "rules")
    (here / "CLAUDE.md").symlink_to(other / "RULES.md")
    capsys.readouterr()
    for _ in range(2):
        assert main(["init", "--refresh"]) == 0
        assert git(other, "status", "--porcelain", "--", "RULES.md") == ""
        assert "does not change a tracked file" in " ".join(capsys.readouterr().out.split())


def team_repo(repo, text="Team text.\n"):
    other = repo.parent / "team"
    git(repo, "init", "-q", str(other))
    git(other, "config", "user.name", "Test")
    git(other, "config", "user.email", "test@example.invalid")
    (other / "RULES.md").write_text(text)
    git(other, "add", "RULES.md")
    git(other, "commit", "-qm", "rules")
    return other


@pytest.mark.parametrize(
    "name", ["CLAUDE.local.md", ".cursor/rules/cairnkit.mdc", ".pi/APPEND_SYSTEM.md"]
)
def test_no_rules_block_goes_through_a_link_into_a_file_of_another_repo(repo, capsys, name):
    assert main(["init"]) == 0
    other = team_repo(repo)
    (repo / name).parent.mkdir(parents=True, exist_ok=True)
    (repo / name).symlink_to(other / "RULES.md")
    for command in (["instructions", "--write-instructions"], ["init", "--refresh"]):
        capsys.readouterr()
        main(command)
        assert git(other, "status", "--porcelain") == ""
        if command[0] == "instructions":
            out = capsys.readouterr().out
            assert str(other / "RULES.md") in out and "tracked" in out


def test_refresh_leaves_a_local_rules_file_that_a_team_tracks_through_a_link(repo, capsys):
    assert main(["init"]) == 0
    other = team_repo(repo, f"Team text.\n{OLD_BLOCK}")  # an older version wrote it
    (repo / "CLAUDE.local.md").symlink_to(other / "RULES.md")
    for _ in range(2):
        capsys.readouterr()
        assert main(["init", "--refresh"]) == 0
        assert git(other, "status", "--porcelain") == ""
        assert "CLAUDE.local.md is tracked by git" in capsys.readouterr().out
    capsys.readouterr()
    assert main(["hooks", "uninstall"]) == 0
    assert git(other, "status", "--porcelain") == ""
    [line] = [x for x in capsys.readouterr().out.splitlines() if x.startswith("note")]
    assert str(repo / "CLAUDE.local.md") in line and str(other / "RULES.md") in line


def test_a_link_in_other_capital_letters_is_still_the_tracked_file(repo):
    if not (repo / "readme.MD").exists():
        pytest.skip("this disk tells capital letters apart")
    assert main(["init"]) == 0
    (repo / "AGENTS.md").write_text(f"Team text.\n{OLD_BLOCK}")
    git(repo, "add", "AGENTS.md")
    git(repo, "commit", "-qm", "rules")
    (repo / "CLAUDE.md").symlink_to("agents.md")
    assert main(["init", "--refresh"]) == 0
    assert git(repo, "status", "--porcelain", "--", "AGENTS.md") == ""


def test_refresh_still_cleans_a_linked_file_that_no_repo_tracks(repo):
    assert main(["init"]) == 0
    rules = repo.parent / "RULES.md"
    rules.write_text(f"Mine.\n{OLD_BLOCK}")
    (repo / "CLAUDE.md").symlink_to(rules)
    assert main(["init", "--refresh"]) == 0
    assert rules.read_text() == "Mine.\n"


def test_refresh_leaves_a_broken_block_alone_and_says_so(repo, capsys):
    assert main(["init"]) == 0
    agents = repo / "AGENTS.md"
    text = f"{instructions.START}\nOld text, the end marker is lost.\n"
    agents.write_text(text)
    assert main(["init", "--refresh"]) == 1
    assert agents.read_text() == text
    out = capsys.readouterr().out
    assert "AGENTS.md" in out and "by hand" in out


def test_refresh_rewrites_hooks_that_exist_and_adds_no_new_ones(repo, capsys):
    assert main(["init"]) == 0
    settings = repo / ".claude" / "settings.local.json"
    settings.parent.mkdir()
    old = "/old/python -m cairnkit hook session-start --agent claude"
    settings.write_text(
        json.dumps({"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": old}]}]}})
    )
    pre_commit = repo / ".git" / "hooks" / "pre-commit"
    pre_commit.write_text(f"#!/bin/sh\n{githook.START}\nold body\n{githook.END}\necho mine\n")
    assert main(["init", "--refresh"]) == 0
    commands = json.dumps(json.loads(settings.read_text()))
    assert old not in commands
    assert adapters.hook_command("session-start", "claude") in commands
    hook = pre_commit.read_text()
    assert hook.count(githook.START) == 1
    assert "old body" not in hook and hook.endswith("echo mine\n")
    assert not (repo / ".codex").exists()
    assert not (repo / ".git" / "hooks" / "post-checkout").exists()


def test_refresh_dry_run_changes_nothing(repo, capsys):
    assert main(["init"]) == 0
    agents = repo / "AGENTS.md"
    agents.write_text(OLD_BLOCK)
    assert main(["init", "--refresh", "--dry-run"]) == 0
    assert agents.read_text() == OLD_BLOCK
    assert "would remove the rules block" in capsys.readouterr().out
    assert not (repo.parent / "proj.memory" / refresh.STAMP).exists()


def test_refresh_needs_a_memory(repo, capsys):
    assert main(["init", "--refresh"]) == 1
    assert "memory init" in capsys.readouterr().err


def test_writing_the_block_or_hooks_records_the_tool_version(repo):
    from cairnkit import harness_local

    assert main(["init"]) == 0
    assert main(["instructions", "--write-instructions", "local"]) == 0
    record = stamp(repo)
    assert record["version"] == __version__
    expected = sorted(["CLAUDE.local.md", *harness_local.rels()])
    assert record["blocks"] == expected
    assert main(["hooks", "install", "--agent", "claude"]) == 0
    assert stamp(repo)["blocks"] == expected


def test_repo_line_shows_when_the_files_are_older_than_the_tool(repo, monkeypatch):
    assert main(["init"]) == 0
    project = find_project()
    assert refresh.repo_line(project, None) is None  # nothing written yet
    (repo / "AGENTS.md").write_text(OLD_BLOCK)  # written before versions were recorded
    line = refresh.repo_line(project, None)
    assert line and "memory init --refresh" in line
    assert main(["init", "--refresh"]) == 0
    assert refresh.repo_line(project, None) is None
    monkeypatch.setattr(refresh, "tool_version", lambda: "9.0.0")
    line = refresh.repo_line(project, None)
    assert f"memory {__version__}" in line and "9.0.0" in line


def test_refresh_refuses_a_git_hook_with_a_lost_end_marker(repo, capsys):
    assert main(["init"]) == 0
    pre_commit = repo / ".git" / "hooks" / "pre-commit"
    text = f"#!/bin/sh\n{githook.START}\nold body, the end marker is lost\necho mine\n"
    pre_commit.write_text(text)
    for _ in range(2):
        assert main(["init", "--refresh"]) == 1
        assert pre_commit.read_text() == text
    out = capsys.readouterr().out
    assert "pre-commit" in out and "by hand" in out


def test_refresh_refuses_a_git_hook_with_two_blocks(repo, capsys):
    assert main(["init"]) == 0
    hook = repo / ".git" / "hooks" / "post-checkout"
    block = f"{githook.START}\nold\n{githook.END}\n"
    hook.write_text("#!/bin/sh\n" + block + block)
    assert main(["init", "--refresh"]) == 1
    assert hook.read_text() == "#!/bin/sh\n" + block + block


def test_hooks_install_refuses_a_git_hook_with_a_lost_marker(repo, capsys):
    pre_commit = repo / ".git" / "hooks" / "pre-commit"
    text = f"#!/bin/sh\necho mine\n{githook.END}\n"  # the start marker is lost
    pre_commit.write_text(text)
    assert main(["hooks", "install", "--agent", "generic"]) == 1
    assert pre_commit.read_text() == text
    out = capsys.readouterr().out
    assert "by hand" in out


def test_write_instructions_refuses_a_lost_end_marker(repo, capsys):
    agents = repo / "AGENTS.md"
    text = f"# Team\n\n{instructions.START}\nOld text, the end marker is lost.\n"
    agents.write_text(text)
    for _ in range(2):
        assert main(["instructions", "--write-instructions"]) == 1
        assert agents.read_text() == text
    assert "by hand" in capsys.readouterr().out
    agents.write_text("# Team\n")  # clear the broken block so a custom file can write
    assert main(["instructions", "--write-instructions", "--instructions-file", "X.md"]) == 0
    assert (repo / "X.md").read_text().count(instructions.START) == 1


def test_refresh_leaves_checkouts_without_memory_hooks_alone(repo, capsys):
    from conftest import add_worktree

    assert main(["init"]) == 0
    other = add_worktree(repo, "feature")
    assert main(["init"]) == 0  # link the new worktree
    settings = repo / ".claude" / "settings.local.json"
    settings.parent.mkdir()
    old = "/old/python -m cairnkit hook session-start --agent claude"
    settings.write_text(
        json.dumps({"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": old}]}]}})
    )
    assert main(["init", "--refresh"]) == 0
    assert adapters.hook_command("session-start", "claude") in settings.read_text()
    assert not (other / ".claude").exists()


def test_a_second_write_of_the_same_version_leaves_the_record_alone(repo, monkeypatch):
    assert main(["init"]) == 0
    monkeypatch.setenv("MEMORY_NOW", "2026-10-25T09:00:00+00:00")
    assert main(["hooks", "install", "--agent", "generic"]) == 0
    path = repo.parent / "proj.memory" / refresh.STAMP
    first = path.read_text()
    monkeypatch.setenv("MEMORY_NOW", "2026-10-25T10:00:00+00:00")
    assert main(["hooks", "install", "--agent", "generic"]) == 0
    assert main(["init", "--refresh"]) == 0
    assert path.read_text() == first


OLD_BUILD = "6b4bdf0" + "1" * 33
NEW_BUILD = "81f8499" + "2" * 33


def _stale_post_merge(repo):
    """A post-merge block that an older build of the same version wrote."""
    hook = repo / ".git" / "hooks" / "post-merge"
    body = f"# cairnkit:docs-check\necho old\n{githook.quiet_body('post-merge')}"
    hook.write_text(f"#!/bin/sh\n{githook.START}\n{body}{githook.END}\n")


def test_a_notice_for_one_version_names_the_build_that_wrote_the_files(repo, monkeypatch):
    monkeypatch.setattr(refresh, "build_commit", lambda: OLD_BUILD)
    assert main(["init"]) == 0
    assert main(["hooks", "install", "--agent", "generic"]) == 0
    assert stamp(repo)["commit"] == OLD_BUILD
    _stale_post_merge(repo)
    monkeypatch.setattr(refresh, "build_commit", lambda: NEW_BUILD)
    line = refresh.repo_line(find_project(), None)
    assert f"come from memory {__version__} @6b4bdf0; this is {__version__} @81f8499" in line
    assert "memory init --refresh" in line


def test_a_record_with_no_build_names_an_older_build(repo, monkeypatch):
    monkeypatch.setattr(refresh, "build_commit", lambda: NEW_BUILD)
    assert main(["init"]) == 0
    assert main(["hooks", "install", "--agent", "generic"]) == 0
    path = repo.parent / "proj.memory" / refresh.STAMP
    path.write_text(json.dumps({"version": __version__, "at": "2026-10-30T00:00:00+00:00"}))
    _stale_post_merge(repo)
    line = refresh.repo_line(find_project(), None)
    assert (
        f"come from an older build of memory {__version__}; this is {__version__} @81f8499" in line
    )


def test_a_new_build_of_the_same_version_records_its_commit(repo, monkeypatch):
    monkeypatch.setattr(refresh, "build_commit", lambda: OLD_BUILD)
    assert main(["init"]) == 0
    assert main(["hooks", "install", "--agent", "generic"]) == 0
    monkeypatch.setattr(refresh, "build_commit", lambda: NEW_BUILD)
    assert main(["init", "--refresh"]) == 0
    assert stamp(repo)["commit"] == NEW_BUILD
    assert refresh.repo_line(find_project(), None) is None


def load_text(capsys) -> str:
    capsys.readouterr()
    assert main(["load"]) == 0
    return capsys.readouterr().out


def repo_files(repo) -> dict[str, bytes]:
    git = repo / ".git"
    paths = [p for p in repo.rglob("*") if git not in p.parents] + [git / "config"]
    paths += [*(git / "hooks").rglob("*"), *(git / "info").rglob("*")]
    return {str(p): p.read_bytes() for p in paths if p.is_file()}


def memory_changes(repo) -> list[str]:
    folder = repo.parent / "proj.memory" / "facts"
    return sorted(line for path in folder.rglob("*.jsonl") for line in path.open())


def files_from_another_build(monkeypatch) -> None:
    monkeypatch.setattr(refresh, "build_commit", lambda: OLD_BUILD)
    assert main(["init"]) == 0
    assert main(["hooks", "install", "--agent", "claude"]) == 0
    assert main(["instructions", "--write-instructions"]) == 0
    monkeypatch.setattr(refresh, "build_commit", lambda: NEW_BUILD)


def test_another_build_that_writes_the_same_files_says_nothing(repo, monkeypatch, capsys):
    files_from_another_build(monkeypatch)
    assert "memory init --refresh" not in load_text(capsys)
    capsys.readouterr()
    assert main(["status"]) == 0
    assert "memory init --refresh" not in capsys.readouterr().out


def counted_plans(monkeypatch) -> list[bool]:
    calls = []
    plan = refresh._plan

    def counted(*args, **kwargs):
        calls.append(True)
        return plan(*args, **kwargs)

    monkeypatch.setattr(refresh, "_plan", counted)
    return calls


def new_process(monkeypatch) -> None:
    monkeypatch.setattr(refresh, "_compared", {})


def test_a_second_session_start_does_not_compare_the_same_builds_again(repo, monkeypatch, capsys):
    files_from_another_build(monkeypatch)
    plans = counted_plans(monkeypatch)
    assert "memory init --refresh" not in load_text(capsys)
    new_process(monkeypatch)
    assert "memory init --refresh" not in load_text(capsys)
    assert len(plans) == 1
    monkeypatch.setattr(refresh, "build_commit", lambda: "0c0ffee" + "3" * 33)
    new_process(monkeypatch)
    assert "memory init --refresh" not in load_text(capsys)
    assert len(plans) == 2


def test_a_cache_that_cannot_be_written_compares_once_in_one_load(
    repo, tmp_path, monkeypatch, capsys
):
    from cairnkit import hookrun

    files_from_another_build(monkeypatch)
    blocked = tmp_path / "not-a-folder"
    blocked.write_text("")
    monkeypatch.setenv("XDG_CACHE_HOME", str(blocked))
    plans = counted_plans(monkeypatch)
    passes = []
    run_load = hookrun.run_load
    monkeypatch.setattr(hookrun, "run_load", lambda *a, **k: passes.append(1) or run_load(*a, **k))
    assert hookrun.fitted_load(find_project(), None, 600, room=1)
    assert len(passes) > 1
    assert len(plans) == 1
    new_process(monkeypatch)
    new_rules_text(monkeypatch)
    assert "memory init --refresh" in load_text(capsys)
    assert len(plans) == 2


def new_rules_text(monkeypatch):
    text = instructions.text()
    monkeypatch.setattr(instructions, "text", lambda: text + "A rule of the new build.\n")


def new_hook_text(monkeypatch):
    body = githook.post_merge_body()
    monkeypatch.setattr(githook, "post_merge_body", lambda: body + "# the new build\n")


@pytest.mark.parametrize("change", [new_rules_text, new_hook_text])
def test_another_build_that_writes_other_files_asks_for_a_refresh(
    repo, monkeypatch, capsys, change
):
    files_from_another_build(monkeypatch)
    change(monkeypatch)
    origin = f"come from memory {__version__} @6b4bdf0; this is {__version__} @81f8499"
    before = repo_files(repo)
    assert origin in load_text(capsys)
    assert repo_files(repo) == before
    capsys.readouterr()
    assert main(["status"]) == 0
    assert origin in capsys.readouterr().out
    assert main(["init", "--refresh"]) == 0
    assert "memory init --refresh" not in load_text(capsys)


def test_a_build_with_no_commit_keeps_the_version_compare(repo, monkeypatch, capsys):
    files_from_another_build(monkeypatch)
    new_rules_text(monkeypatch)
    monkeypatch.setattr(refresh, "build_commit", lambda: None)
    assert "memory init --refresh" not in load_text(capsys)


def test_a_compare_that_fails_still_names_the_other_build(repo, monkeypatch, capsys):
    """An error must not hide a new build: the line fails toward telling."""
    files_from_another_build(monkeypatch)

    def bad_plan(*args, **kwargs):
        raise adapters.BadConfig("the hook config is not valid JSON")

    monkeypatch.setattr(refresh, "_plan", bad_plan)
    origin = f"come from memory {__version__} @6b4bdf0; this is {__version__} @81f8499"
    text = load_text(capsys)
    assert origin in text and "could not compare" in text


def test_new_guard_patterns_compare_the_builds_again(repo, monkeypatch, capsys):
    files_from_another_build(monkeypatch)
    plans = counted_plans(monkeypatch)
    assert "memory init --refresh" not in load_text(capsys)
    config = repo.parent / "proj.memory" / "config.toml"
    config.write_text(config.read_text() + '\n[commit_msg_guard]\npatterns = ["^Robot:"]\n')
    new_process(monkeypatch)
    load_text(capsys)
    assert len(plans) == 2


@pytest.mark.parametrize("name", ["CLAUDE.local.md", "AGENTS.md"])
def test_a_refresh_with_no_answer_from_git_is_not_done(repo, tmp_path, monkeypatch, capsys, name):
    files_from_another_build(monkeypatch)
    (repo / name).write_text(OLD_BLOCK)
    with git_that_lists_nothing(monkeypatch, tmp_path / "bin"):
        assert "memory init --refresh" in load_text(capsys)
        assert main(["init", "--refresh"]) == 1
        out = capsys.readouterr().out
    assert f"skip {repo / name}: git gave no answer" in out
    assert not [line for line in out.splitlines() if name in line and "tracked" in line]
    assert (repo / name).read_text() == OLD_BLOCK
    assert stamp(repo)["commit"] == OLD_BUILD
    new_process(monkeypatch)
    assert "memory init --refresh" in load_text(capsys)
    assert main(["init", "--refresh"]) == 0
    assert stamp(repo)["commit"] == NEW_BUILD
    assert not (repo / name).exists() or (repo / name).read_text() != OLD_BLOCK


def remove_start_hook(checkout):
    path = checkout / adapters.ADAPTERS["claude"].rel
    data = json.loads(path.read_text())
    del data["hooks"]["SessionStart"]
    path.write_text(json.dumps(data))


def test_load_compares_hooks_only_in_its_checkout(repo, monkeypatch, capsys):
    other = add_worktree(repo, "feature")
    files_from_another_build(monkeypatch)
    remove_start_hook(other)
    seen = []
    tracked = adapters.is_tracked

    def count(project, rel, checkout=None):
        seen.append(checkout)
        return tracked(project, rel, checkout)

    monkeypatch.setattr(adapters, "is_tracked", count)
    text = load_text(capsys)
    assert repo in seen and other not in seen
    assert "memory init --refresh" not in text


def test_load_warns_only_in_the_checkout_with_old_hooks(repo, monkeypatch, capsys):
    other = add_worktree(repo, "feature")
    files_from_another_build(monkeypatch)
    remove_start_hook(other)
    main(["check"])
    assert "memory init --refresh" in capsys.readouterr().out
    assert "memory init --refresh" not in load_text(capsys)
    monkeypatch.chdir(other)
    new_process(monkeypatch)
    assert "memory init --refresh" in load_text(capsys)


def test_check_compares_all_hooks_after_a_cached_load(repo, monkeypatch, capsys):
    other = add_worktree(repo, "feature")
    files_from_another_build(monkeypatch)
    assert "memory init --refresh" not in load_text(capsys)
    remove_start_hook(other)
    new_process(monkeypatch)
    main(["check"])
    assert "memory init --refresh" in capsys.readouterr().out


def cut_tracking_check(monkeypatch, rel):
    from cairnkit import deadline, ignore

    run_git = ignore.run_git

    def cut(checkout, *args, **kwargs):
        if args == ("ls-files", "--", rel):
            deadline.note_git_cut()
            return None
        return run_git(checkout, *args, **kwargs)

    monkeypatch.setattr(ignore, "run_git", cut)


@pytest.mark.parametrize("other_change", [False, True])
def test_load_retries_a_cut_hook_comparison(repo, monkeypatch, capsys, other_change):
    files_from_another_build(monkeypatch)
    remove_start_hook(repo)
    if other_change:
        new_hook_text(monkeypatch)
    plans = counted_plans(monkeypatch)
    with monkeypatch.context() as patch:
        cut_tracking_check(patch, adapters.ADAPTERS["claude"].rel)
        assert "memory init --refresh" not in load_text(capsys)
    new_process(monkeypatch)
    assert "memory init --refresh" in load_text(capsys)
    assert len(plans) == 2


@pytest.mark.parametrize("command", ["check", "status"])
@pytest.mark.parametrize("rel", [adapters.ADAPTERS["claude"].rel, "CLAUDE.local.md"])
def test_full_comparison_reports_a_cut(repo, monkeypatch, capsys, command, rel):
    files_from_another_build(monkeypatch)
    if rel == "CLAUDE.local.md":
        (repo / rel).write_text(OLD_BLOCK)
    else:
        remove_start_hook(repo)
    capsys.readouterr()
    with monkeypatch.context() as patch:
        cut_tracking_check(patch, rel)
        main([command])
    out = capsys.readouterr().out
    assert "memory check: ok" not in out
    assert out.count("Git did not answer in time") == 1
    assert "comparison is incomplete" in out and "Run this command again" in out
    new_process(monkeypatch)
    main([command])
    assert "memory init --refresh" in capsys.readouterr().out


def test_refresh_keeps_the_old_build_after_a_cut_agent_hook_check(repo, monkeypatch, capsys):
    files_from_another_build(monkeypatch)
    remove_start_hook(repo)
    before = stamp(repo)
    capsys.readouterr()
    with monkeypatch.context() as patch:
        cut_tracking_check(patch, adapters.ADAPTERS["claude"].rel)
        assert main(["init", "--refresh"]) == 1
    assert "This is not done. Run `memory init --refresh` again" in capsys.readouterr().out
    assert stamp(repo) == before
    assert "memory init --refresh" in load_text(capsys)
    assert main(["init", "--refresh"]) == 0
    assert stamp(repo)["commit"] == NEW_BUILD


WORKTREES = ("worktree", "list", "--porcelain")
ROOT = ("rev-parse", "--show-toplevel")
COMMON = ("rev-parse", "--path-format=absolute", "--git-common-dir")
HOOKS = ("rev-parse", "--path-format=absolute", "--git-path", "hooks")


def cut_once(monkeypatch, args):
    from cairnkit import deadline, paths

    module = githook if args == HOOKS else paths
    run = module.run_git

    def cut(cwd, *command, **kwargs):
        if command == args:
            monkeypatch.setattr(module, "run_git", run)
            deadline.note_git_cut()
            return None
        return run(cwd, *command, **kwargs)

    monkeypatch.setattr(module, "run_git", cut)


@pytest.mark.parametrize("args", [WORKTREES, ROOT, COMMON])
def test_refresh_retries_after_incomplete_discovery(repo, monkeypatch, capsys, args):
    other = add_worktree(repo, "feature")
    files_from_another_build(monkeypatch)
    remove_start_hook(other)
    before = stamp(repo)
    cut_once(monkeypatch, args)
    assert main(["init", "--refresh"]) == 1
    assert "This is not done" in capsys.readouterr().out
    assert stamp(repo) == before
    assert main(["init", "--refresh"]) == 0
    assert stamp(repo)["commit"] == NEW_BUILD
    settings = other / adapters.ADAPTERS["claude"].rel
    assert "SessionStart" in json.loads(settings.read_text())["hooks"]


@pytest.mark.parametrize("args", [WORKTREES, ROOT, COMMON])
@pytest.mark.parametrize("command", ["check", "status"])
def test_check_retries_after_incomplete_discovery(repo, monkeypatch, capsys, args, command):
    other = add_worktree(repo, "feature")
    files_from_another_build(monkeypatch)
    remove_start_hook(other)
    capsys.readouterr()
    cut_once(monkeypatch, args)
    main([command])
    out = capsys.readouterr().out
    assert "Git did not answer in time" in out and "memory check: ok" not in out
    new_process(monkeypatch)
    main([command])
    assert "memory init --refresh" in capsys.readouterr().out


@pytest.mark.parametrize("args", [ROOT, COMMON])
def test_load_does_not_cache_after_a_cut_root_lookup(repo, monkeypatch, capsys, args):
    files_from_another_build(monkeypatch)
    cut_once(monkeypatch, args)
    load_text(capsys)
    remove_start_hook(repo)
    new_process(monkeypatch)
    assert "memory init --refresh" in load_text(capsys)


def test_check_reports_a_cut_during_hook_discovery(repo, monkeypatch, capsys):
    files_from_another_build(monkeypatch)
    capsys.readouterr()
    cut_once(monkeypatch, HOOKS)
    main(["check"])
    assert "Git did not answer in time" in capsys.readouterr().out
    remove_start_hook(repo)
    new_process(monkeypatch)
    main(["check"])
    assert "memory init --refresh" in capsys.readouterr().out


@pytest.mark.parametrize("rules", [False, True])
@pytest.mark.parametrize("command", ["load", "check", "refresh"])
def test_plain_folder_without_git_can_refresh(tmp_path, monkeypatch, capsys, command, rules):
    folder = tmp_path / "plain"
    folder.mkdir()
    monkeypatch.chdir(folder)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    files_from_another_build(monkeypatch)
    if rules:
        new_rules_text(monkeypatch)
    else:
        remove_start_hook(folder)
    capsys.readouterr()
    if command == "refresh":
        assert main(["init", "--refresh"]) == 0
        assert refresh.read_stamp(tmp_path / "plain.memory")["commit"] == NEW_BUILD
    else:
        main([command])
        out = capsys.readouterr().out
        assert "comparison is incomplete" not in out
        assert "memory init --refresh" in out


@pytest.mark.parametrize("command", ["check", "status"])
@pytest.mark.parametrize("older", [True, False])
def test_history_timeout_does_not_hide_refresh(repo, monkeypatch, capsys, command, older):
    from cairnkit import check, deadline

    files_from_another_build(monkeypatch)
    if older:
        monkeypatch.setattr(refresh, "tool_version", lambda: "99.0.0")
    else:
        remove_start_hook(repo)
    run = check.run_git

    def slow_history(root, *args, **kwargs):
        if args[:2] == ("log", "--all"):
            deadline.note_git_cut()
            return None
        return run(root, *args, **kwargs)

    monkeypatch.setattr(check, "run_git", slow_history)
    capsys.readouterr()
    main([command])
    out = capsys.readouterr().out
    assert "comparison is incomplete" not in out
    assert "memory init --refresh" in out


@pytest.mark.parametrize("command", ["check", "status"])
def test_hook_lookup_timeout_inside_comparison(repo, monkeypatch, capsys, command):
    files_from_another_build(monkeypatch)
    plan, cuts = refresh._plan, []

    def cut_plan(*args, **kwargs):
        cuts.append(cut_git(monkeypatch, "config", "--local", "--get", "hook.cairnkit-"))
        return plan(*args, **kwargs)

    monkeypatch.setattr(refresh, "_plan", cut_plan)
    capsys.readouterr()
    main([command])
    assert cuts and cuts[0]
    assert "comparison is incomplete" in capsys.readouterr().out


def editable_build(repo, monkeypatch, *, timeout="first"):
    from cairnkit import install_source

    with monkeypatch.context() as setup:
        files_from_another_build(setup)
    data = {"url": repo.as_uri(), "dir_info": {"editable": True}}
    monkeypatch.setattr(install_source, "_direct_url", lambda: data)
    monkeypatch.setattr(install_source, "tool_env", lambda: repo.parent / "tool")
    monkeypatch.setattr(install_source, "update_line", lambda **kwargs: None)
    run = subprocess.run
    calls = []

    def lookup(args, *rest, **kwargs):
        if args == ["git", "-C", str(repo), "rev-parse", "HEAD"]:
            calls.append(args)
            if not timeout:
                return subprocess.CompletedProcess(args, 1, "")
            if timeout == "always" or len(calls) == 1:
                raise subprocess.TimeoutExpired(args, 3)
        return run(args, *rest, **kwargs)

    monkeypatch.setattr(subprocess, "run", lookup)
    return calls


def test_editable_build_timeout_leaves_the_stamp_for_retry(repo, monkeypatch):
    calls = editable_build(repo, monkeypatch)
    before = stamp(repo)
    assert main(["init", "--refresh"]) == 1
    assert stamp(repo) == before
    assert main(["init", "--refresh"]) == 0
    assert stamp(repo)["commit"] == git(repo, "rev-parse", "HEAD").strip()
    assert len(calls) == 2


@pytest.mark.parametrize("command", ["check", "status"])
def test_a_build_lookup_that_hangs_costs_its_time_once(repo, monkeypatch, capsys, command):
    calls = editable_build(repo, monkeypatch)
    remove_start_hook(repo)
    capsys.readouterr()
    assert main([command]) == 0
    out = capsys.readouterr().out
    assert len(calls) == 1
    assert "comparison is incomplete" in out and "memory check: ok" not in out
    assert main([command]) == 0  # the next command asks again
    out = capsys.readouterr().out
    assert "memory init --refresh" in out
    assert "comparison is incomplete" not in out


def test_a_load_waits_once_for_a_build_lookup_that_hangs(repo, monkeypatch, capsys):
    from cairnkit import install_source

    look_for_update = install_source.update_line  # it asks for the running build too
    calls = editable_build(repo, monkeypatch, timeout="always")
    monkeypatch.setattr(install_source, "update_line", look_for_update)
    text = load_text(capsys)
    assert "# Project memory" in text and "this load is partial" not in text
    assert len(calls) == 1


def test_editable_build_without_a_commit_is_checked_once(repo, monkeypatch):
    calls = editable_build(repo, monkeypatch, timeout=None)
    assert refresh.build_commit() is None
    assert refresh.build_commit() is None
    assert len(calls) == 1


def test_editable_build_timeout_does_not_cut_the_load(repo, monkeypatch, capsys):
    from cairnkit import deadline

    calls = editable_build(repo, monkeypatch)
    cuts = deadline.git_cuts()
    assert "this load is partial" not in load_text(capsys)
    assert calls and deadline.git_cuts() == cuts


CLAUDE = adapters.ADAPTERS["claude"].rel
LOCAL = "CLAUDE.local.md"
PI = ".pi/APPEND_SYSTEM.md"
INSTALL = ["hooks", "install", "--agent", "claude"]
WRITE = ["instructions", "--write-instructions"]


@pytest.mark.parametrize(
    ("command", "words", "skipped"),
    [
        (INSTALL, WORKTREES, None),
        (INSTALL, HOOKS, CLAUDE),
        (INSTALL, ("ls-files", "--", CLAUDE), CLAUDE),
        (WRITE, WORKTREES, None),
        (WRITE, ("ls-files", "--", LOCAL), LOCAL),
        (WRITE, ("ls-files", "--", PI), PI),
    ],
)
def test_a_command_that_writes_files_keeps_the_old_build_after_a_cut(
    repo, monkeypatch, capsys, command, words, skipped
):
    files_from_another_build(monkeypatch)
    remove_start_hook(repo)
    for name in (LOCAL, PI):
        (repo / name).write_text(OLD_BLOCK)
    old = {name: (repo / name).read_text() for name in (CLAUDE, LOCAL, PI)}
    before = stamp(repo)
    capsys.readouterr()
    with monkeypatch.context() as patch:
        cut = cut_git(patch, *words)
        assert main(command) == 1
        assert cut
    out = capsys.readouterr().out
    assert "This is not done. Run this command again" in out and "Nothing to do" not in out
    assert stamp(repo) == before
    if skipped:
        assert (repo / skipped).read_text() == old[skipped]
        assert words == HOOKS or skipped in out  # the output names the file that it left out
    assert main(command) == 0
    assert stamp(repo)["commit"] == NEW_BUILD
    for name in [CLAUDE] if command == INSTALL else [LOCAL, PI]:
        assert (repo / name).read_text() != old[name]


@pytest.mark.parametrize(
    "words",
    [("rev-parse", "--is-inside-git-dir"), ("ls-files", "--", LOCAL), ("ls-files", "--", PI)],
)
def test_init_records_the_build_once_at_its_end(repo, monkeypatch, capsys, words):
    files_from_another_build(monkeypatch)
    monkeypatch.setattr(hooks_cmd, "INSTALL_ON_INIT", True)
    monkeypatch.setattr(adapters, "detect", lambda project: ["claude"])
    before = stamp(repo)
    capsys.readouterr()
    with monkeypatch.context() as patch:
        cut = cut_git(patch, *words)
        assert main(["init", "--write-instructions"]) == 1
        assert cut
    assert "This is not done. Run this command again" in capsys.readouterr().out
    assert stamp(repo) == before
    assert main(["init", "--write-instructions"]) == 0
    assert stamp(repo)["commit"] == NEW_BUILD


@pytest.mark.parametrize("times", [1, 99])
def test_an_install_stops_when_it_cannot_see_a_damaged_hook(repo, monkeypatch, capsys, times):
    files_from_another_build(monkeypatch)
    hook = repo / ".git" / "hooks" / "pre-commit"
    damaged = f"#!/bin/sh\n{githook.START}\necho mine\n"
    hook.write_text(damaged)
    before = repo_files(repo)
    capsys.readouterr()
    with monkeypatch.context() as patch:
        cut = cut_git(patch, *HOOKS, times=times)
        assert main(INSTALL) == 1
    assert len(cut) == 1  # a lookup that hangs costs its time once
    assert "This is not done. Run this command again" in capsys.readouterr().out
    assert repo_files(repo) == before
    assert main(INSTALL) == 1
    assert str(hook) in capsys.readouterr().out
    assert hook.read_text() == damaged


@pytest.mark.parametrize("times", [1, 99])
def test_an_install_without_git_hooks_stops_when_it_cannot_see_the_guard(
    repo, monkeypatch, capsys, times
):
    command = [*INSTALL, "--no-git-hook"]
    assert main(["init", "--preset", "commits"]) == 0
    assert main(["hooks", "install", "--agent", "claude"]) == 0
    remove_start_hook(repo)
    before, memory = repo_files(repo), memory_changes(repo)
    capsys.readouterr()
    with monkeypatch.context() as patch:
        cut = cut_git(patch, *HOOKS, times=times)
        assert main(command) == 1
    assert len(cut) == 1
    assert "This is not done. Run this command again" in capsys.readouterr().out
    assert repo_files(repo) == before
    assert memory_changes(repo) == memory  # the guard still works, and its rule still says so
    assert main(command) == 0
    assert repo_files(repo) != before


def test_a_rules_file_of_the_person_stays_on_record_after_a_cut(repo, monkeypatch):
    editable_build(repo, monkeypatch)
    before = stamp(repo)
    assert main([*WRITE, "--instructions-file", "MINE.md"]) == 1
    after = stamp(repo)
    assert after == {**before, "blocks": sorted([*before["blocks"], "MINE.md"])}
    (repo / "MINE.md").write_text(OLD_BLOCK)
    assert main(["init", "--refresh"]) == 0
    assert "Old text." not in (repo / "MINE.md").read_text()


@pytest.mark.parametrize("command", [["init"], INSTALL, WRITE, ["init", "--refresh"]])
def test_without_the_git_program_a_command_asks_for_git(
    repo, tmp_path, monkeypatch, capsys, command
):
    files_from_another_build(monkeypatch)
    monkeypatch.setattr(hooks_cmd, "INSTALL_ON_INIT", True)
    monkeypatch.setattr(adapters, "detect", lambda project: ["claude"])
    before = stamp(repo)
    with monkeypatch.context() as patch:
        patch.setenv("PATH", str(tmp_path / "no programs"))
        for _ in range(2):
            capsys.readouterr()
            assert main(command) == 1
            out = capsys.readouterr().out
            assert "Git is not on PATH" in out and "when git answers" not in out
    assert stamp(repo) == before
    assert main(command) == 0
    assert stamp(repo)["commit"] == NEW_BUILD


@pytest.mark.parametrize("command", ["check", "status"])
def test_without_the_git_program_a_health_answer_asks_for_git(
    repo, tmp_path, monkeypatch, capsys, command
):
    """Another run alone changes nothing there, so the line must not ask for one."""
    files_from_another_build(monkeypatch)
    monkeypatch.setenv("PATH", str(tmp_path / "no programs"))
    capsys.readouterr()
    assert main([command]) == 0
    out = capsys.readouterr().out
    assert "Git is not on PATH" in out and "did not answer" not in out


@pytest.mark.parametrize("command", [INSTALL, WRITE])
def test_a_cut_build_lookup_keeps_the_old_build_on_record(repo, monkeypatch, command):
    calls = editable_build(repo, monkeypatch)
    before = stamp(repo)
    assert main(command) == 1
    assert len(calls) == 1
    assert stamp(repo) == before
    assert main(command) == 0
    assert stamp(repo)["commit"] == git(repo, "rev-parse", "HEAD").strip()


@pytest.mark.parametrize("command", [["init", "--refresh"], ["check"], ["status"]])
def test_no_cut_lookup_of_the_hooks_folder_ends_in_a_python_error(
    repo, monkeypatch, capsys, command
):
    files_from_another_build(monkeypatch)
    before = (repo.parent / "proj.memory" / refresh.STAMP).read_bytes()
    for after in range(20):
        new_process(monkeypatch)
        (repo.parent / "proj.memory" / refresh.STAMP).write_bytes(before)
        capsys.readouterr()
        with monkeypatch.context() as patch:
            cut = cut_git(patch, *HOOKS, after=after)
            code = main(command)
        out = capsys.readouterr().out
        assert "unexpected error" not in out
        if not cut:
            break
        if command == ["init", "--refresh"]:
            assert code == 1 and "This is not done" in out
        else:
            assert "comparison is incomplete" in out
    assert after and not cut
