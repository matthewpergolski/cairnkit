"""A project in a folder that another project used before: the older notes wait to be asked for."""

from __future__ import annotations

import json
import shutil

import pytest
from conftest import git

from cairnkit import adapters, hookrun, mcp_server
from cairnkit import init as init_module
from cairnkit.cli import main
from cairnkit.memory import MemoryMissing
from cairnkit.paths import find_project, resolve_memory_dir

FACT = "Trap: billing webhook retries forever"
OWN = "Trap: the new project rounds each line"


def run(capsys, *args):
    capsys.readouterr()
    code = main(list(args))
    captured = capsys.readouterr()
    return code, captured.out + captured.err


def init(capsys, *args):
    code, out = run(capsys, "init", "--no-default-rules", *args)
    assert code == 0, out
    return out


def new_repo(folder, commit=True):
    folder.mkdir(parents=True)
    git(folder, "init", "-q", "-b", "main")
    git(folder, "config", "user.name", "Test")
    git(folder, "config", "user.email", "test@example.invalid")
    if commit:
        (folder / "a.txt").write_text(str(folder))
        git(folder, "add", "a.txt")
        git(folder, "commit", "-q", "-m", f"first of {folder}")
    return folder


def clone(source, target, *args):
    git(target.parent, "clone", "-q", *args, source.as_uri(), str(target))
    return target


def files_of(folder):
    return {p.relative_to(folder): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def mcp_search(root):
    try:
        return str(mcp_server._notes(mcp_server._binding(root.resolve()), "query", "billing"))
    except MemoryMissing:
        return "refused"


def used(root):
    return resolve_memory_dir(find_project(root))[0]


def says_how(out, old):
    """The one plain line: where the older notes are, and how to take them."""
    [line] = [line for line in out.splitlines() if "lder notes" in line]
    return str(old) in line and f"`memory init --path {old}`" in line


@pytest.fixture
def old(repo, mem, capsys):
    """A project with one note, whose folder is then deleted. Its memory stays beside it."""
    assert main(["add", FACT, "--kind", "trap", "--pinned", "--files", "a.txt"]) == 0
    assert main(["load"]) == 0
    capsys.readouterr()
    return mem


@pytest.fixture
def remote(repo, tmp_path):
    git(tmp_path, "clone", "-q", "--bare", str(repo), str(tmp_path / "remote.git"))
    return tmp_path / "remote.git"


@pytest.fixture
def unrelated(repo, old, tmp_path, monkeypatch):
    """Another project, cloned into the folder of the deleted one."""
    other = new_repo(tmp_path / "far" / "other")
    shutil.rmtree(repo)
    clone(other, repo)
    monkeypatch.chdir(repo)
    return repo


# --- an unrelated project --------------------------------------------------------


@pytest.mark.parametrize("command", ["load", "check", "status", "search"])
def test_no_command_shows_the_older_notes(unrelated, old, capsys, command):
    words = ["billing"] if command == "search" else []
    before = files_of(old)
    _, out = run(capsys, command, *words)
    assert FACT not in out
    assert says_how(out, old)
    assert "`memory init`" in out
    assert files_of(old) == before
    assert not (unrelated / "memory-bank").exists()


def test_a_note_is_not_added_to_the_older_ones(unrelated, old, capsys):
    before = files_of(old)
    code, out = run(capsys, "add", OWN, "--kind", "trap")
    assert code == 1 and says_how(out, old)
    assert files_of(old) == before


@pytest.mark.parametrize("first", [[], ["load"], ["check"]])
def test_init_starts_empty_and_names_the_older_notes(unrelated, old, capsys, first):
    before = files_of(old)
    for command in first:
        run(capsys, command)
    out = init(capsys)
    assert says_how(out, old)
    assert used(unrelated) != old and (unrelated / "memory-bank").resolve() == used(unrelated)
    assert main(["add", OWN, "--kind", "trap", "--pinned"]) == 0
    _, out = run(capsys, "load")
    assert OWN in out and FACT not in out
    assert "lder notes" not in out  # said at setup, not in each session
    assert files_of(old) == before


def test_the_older_notes_can_be_taken_before_and_after_init(unrelated, old, capsys):
    init(capsys)
    assert main(["add", OWN, "--kind", "trap", "--pinned"]) == 0
    own = used(unrelated)
    before = files_of(own / "facts")
    init(capsys, "--path", str(old))
    assert FACT in run(capsys, "load")[1]
    assert files_of(own / "facts") == before
    init(capsys, "--path", str(own))
    _, out = run(capsys, "load")
    assert OWN in out and FACT not in out


def test_a_dry_run_says_it_and_writes_nothing(unrelated, old, capsys):
    before = files_of(unrelated.parent)
    assert says_how(init(capsys, "--dry-run"), old)
    assert files_of(unrelated.parent) == before


def test_mcp_and_the_lookup_apps_show_nothing(unrelated, old, capsys):
    def seen():
        project = find_project(unrelated)
        return mcp_search(unrelated) + hookrun._lookup_context(project, None, {"query": "billing"})

    assert FACT not in seen()
    init(capsys)
    assert FACT not in seen()
    assert "No matching" in mcp_search(unrelated)


@pytest.mark.parametrize("agent", ["claude", "antigravity"])
def test_a_connected_project_hears_it_at_start_and_no_memory_is_made(unrelated, old, capsys, agent):
    adapters.apply(find_project(), "claude", True, False)
    capsys.readouterr()
    hookrun.session_start(find_project(), None, agent, {"session_id": "s", "source": "startup"})
    out = capsys.readouterr().out
    assert FACT not in out and f"memory init --path {old}" in out
    assert sorted(p.name for p in unrelated.parent.glob("*.memory")) == ["proj.memory"]


def test_a_worktree_of_the_new_project_is_no_way_in(unrelated, old, capsys, monkeypatch, tmp_path):
    git(unrelated, "worktree", "add", "-q", "-b", "topic", str(tmp_path / "wt"))
    monkeypatch.chdir(tmp_path / "wt")
    _, out = run(capsys, "load")
    assert FACT not in out and says_how(out, old)
    init(capsys)
    assert used(tmp_path / "wt") == used(unrelated) != old


def test_the_folder_can_be_used_a_third_time(unrelated, old, capsys, tmp_path, monkeypatch):
    init(capsys)
    assert main(["add", OWN, "--kind", "trap", "--pinned"]) == 0
    second = used(unrelated)
    shutil.rmtree(unrelated)
    new_repo(unrelated)
    monkeypatch.chdir(unrelated)
    out = init(capsys)
    assert f"--path {old}`" in out and f"--path {second}`" in out
    assert used(unrelated) not in (old, second)
    _, out = run(capsys, "load")
    assert OWN not in out and FACT not in out
    shutil.rmtree(unrelated)
    clone(tmp_path / "far" / "other", unrelated)  # the second project comes back
    monkeypatch.chdir(unrelated)
    _, out = run(capsys, "load")
    assert OWN in out and FACT not in out


def test_a_repo_inside_another_work_tree_starts_outside_it(tmp_path, capsys, monkeypatch):
    outer = new_repo(tmp_path / "outer")
    inner = new_repo(outer / "inner")
    monkeypatch.chdir(inner)
    init(capsys)
    assert main(["add", FACT, "--kind", "trap", "--pinned"]) == 0
    old = used(inner)
    shutil.rmtree(inner)
    clone(new_repo(tmp_path / "far"), inner)
    monkeypatch.chdir(inner)
    assert says_how(init(capsys), old)
    assert used(inner).parent == tmp_path and used(inner) != old
    assert FACT not in run(capsys, "load")[1]


# --- the first project was renamed -------------------------------------------------


@pytest.mark.parametrize("seen_before", [False, True])
def test_a_new_project_under_the_old_name_of_a_renamed_one(
    repo, old, capsys, monkeypatch, tmp_path, seen_before
):
    renamed = tmp_path / "renamed"
    repo.rename(renamed)
    if seen_before:  # 0.5.1 linked the new project to these notes at its first load
        new_repo(repo)
        (repo / "memory-bank").symlink_to(old)
        monkeypatch.chdir(renamed)
        init(capsys)
    else:
        monkeypatch.chdir(renamed)
        init(capsys)
        new_repo(repo)
    monkeypatch.chdir(repo)
    out = init(capsys)
    assert used(repo) != old
    assert str(old) in out and str(used(repo)) in out
    assert main(["add", OWN, "--kind", "trap", "--pinned"]) == 0
    _, out = run(capsys, "load")
    assert OWN in out and FACT not in out
    assert FACT not in mcp_search(repo)
    monkeypatch.chdir(renamed)
    _, out = run(capsys, "load")
    assert FACT in out and OWN not in out
    assert FACT in mcp_search(renamed)


# --- it cannot tell ----------------------------------------------------------------


def no_commit(repo, remote):
    new_repo(repo, commit=False)


def plain_folder(repo, remote):
    repo.mkdir()


def shallow(repo, remote):
    shutil.rmtree(repo, ignore_errors=True)
    clone(remote, repo, "--depth", "1")


@pytest.mark.parametrize("remake", [no_commit, plain_folder, shallow])
def test_when_it_cannot_tell_it_asks(repo, old, remote, capsys, monkeypatch, remake):
    (repo / "b.txt").write_text("b")
    git(repo, "add", "b.txt")
    git(repo, "commit", "-q", "-m", "second")
    git(repo, "push", "-q", str(remote), "main")
    shutil.rmtree(repo)
    remake(repo, remote)
    monkeypatch.chdir(repo)
    _, out = run(capsys, "load")
    assert FACT not in out and says_how(out, old) and "`memory init`" in out
    init(capsys, "--path", str(old))
    assert FACT in run(capsys, "load")[1]


def test_a_memory_with_no_id_is_not_guessed(unrelated, old, capsys):
    (old / ".identity").unlink()  # 0.3.1 wrote none
    _, out = run(capsys, "load")
    assert FACT not in out and says_how(out, old)
    init(capsys, "--path", str(old))
    assert FACT in run(capsys, "load")[1]


# --- the same project keeps its notes and hears nothing ------------------------------


def test_the_same_repo_cloned_again_gets_its_notes_back(repo, old, remote, capsys, monkeypatch):
    shutil.rmtree(repo)
    clone(remote, repo)
    monkeypatch.chdir(repo)
    assert FACT in mcp_search(repo)
    _, out = run(capsys, "load")
    assert FACT in out and "lder notes" not in out
    assert "lder notes" not in init(capsys)
    assert used(repo) == old


def test_a_memory_made_before_the_first_commit_learns_the_history(tmp_path, capsys, monkeypatch):
    root = new_repo(tmp_path / "green", commit=False)
    monkeypatch.chdir(root)
    init(capsys)
    assert main(["add", FACT, "--kind", "trap", "--pinned"]) == 0
    (root / "a.txt").write_text("a")
    git(root, "add", "a.txt")
    git(root, "commit", "-q", "-m", "first")
    run(capsys, "load")
    git(tmp_path, "clone", "-q", "--bare", str(root), str(tmp_path / "green.git"))
    shutil.rmtree(root)
    clone(tmp_path / "green.git", root)
    monkeypatch.chdir(root)
    assert FACT in run(capsys, "load")[1]


@pytest.mark.parametrize("version", ["0.3.1", "0.5.1"])
@pytest.mark.parametrize("lost", ["link", "link and record"])
def test_an_older_setup_with_a_lost_link_keeps_its_notes(repo, old, capsys, version, lost):
    if version == "0.3.1":  # no id and no record, only the lines in .git/info/exclude
        (old / ".identity").unlink()
    if version == "0.3.1" or "record" in lost:
        (repo / ".git" / "cairnkit-memory").unlink()
    (repo / "memory-bank").unlink()
    _, out = run(capsys, "load")
    assert FACT in out and "lder notes" not in out
    assert (repo / "memory-bank").resolve() == old


def test_setup_after_the_removal_steps_brings_the_notes_back(repo, old, capsys):
    assert main(["hooks", "uninstall"]) == 0
    (repo / "memory-bank").unlink()
    assert "lder notes" not in init(capsys)
    assert FACT in run(capsys, "load")[1]


def test_a_history_made_anew_in_place_keeps_its_notes(repo, old, capsys):
    shutil.rmtree(repo / ".git")
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.name", "Test")
    git(repo, "config", "user.email", "test@example.invalid")
    git(repo, "add", "README.md")
    git(repo, "commit", "-q", "-m", "a new start")
    assert FACT in run(capsys, "load")[1]


def test_a_memory_brought_to_another_computer_is_found(repo, old, remote, capsys, monkeypatch):
    """The folder is copied beside a new clone, and its owner line names a path of the old one."""
    lines = (old / ".identity").read_text().splitlines()
    (old / ".identity").write_text("\n".join([*lines[:2], "/other/home/proj/.git"]) + "\n")
    shutil.rmtree(repo)
    clone(remote, repo)
    monkeypatch.chdir(repo)
    assert FACT in run(capsys, "load")[1]


def test_no_git_answer_loses_no_linked_memory(repo, old, capsys, monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path / "no-git"))
    assert FACT in run(capsys, "load")[1]
    (repo / "memory-bank").unlink()
    (repo / ".git" / "cairnkit-memory").unlink()
    assert FACT in run(capsys, "load")[1]


def test_a_record_line_names_the_memory_in_use(unrelated, old, capsys):
    init(capsys)
    record = (unrelated / ".git" / "cairnkit-memory").read_text().splitlines()
    assert record[1] == str(used(unrelated).resolve())
    assert json.dumps(record[0]) not in json.dumps((old / ".identity").read_text())


# --- a setup that stopped halfway, and an old layout ------------------------------------


def stop_halfway(monkeypatch):
    """The setup writes the first files of the memory, then the disk is full."""
    write = init_module._write_skeleton

    def stops(memdir):
        write(memdir)
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(init_module, "_write_skeleton", stops)
        with pytest.raises(OSError, match="disk full"):
            init_module.run_init(find_project(), None)


def test_a_setup_that_stopped_halfway_goes_on_in_the_same_memory(tmp_path, monkeypatch, capsys):
    root = new_repo(tmp_path / "shop")
    monkeypatch.chdir(root)
    stop_halfway(monkeypatch)
    assert "lder notes" not in init(capsys)
    assert used(root) == tmp_path / "shop.memory"


def test_a_stopped_setup_does_not_open_the_older_notes(unrelated, old, monkeypatch, capsys):
    (old / ".identity").unlink(missing_ok=True)  # as made by 0.3
    stop_halfway(monkeypatch)
    assert used(unrelated) != old
    assert says_how(init(capsys), old)
    assert used(unrelated) != old


def test_migrate_of_an_old_layout_leaves_the_older_notes_alone(unrelated, old, capsys):
    (unrelated / "memory-bank").mkdir()
    (unrelated / "memory-bank" / "log.md").write_text("# Log\n- An own old note.\n")
    before = files_of(old)
    code, out = run(capsys, "migrate", "--yes")
    assert code == 0, out
    assert says_how(out, old)
    assert files_of(old) == before
    assert used(unrelated) != old
    assert "An own old note" in "".join(p.read_text() for p in used(unrelated).rglob("log.md"))


# --- a plain folder that became a git repository ----------------------------------------


@pytest.fixture
def plain(tmp_path, monkeypatch, capsys):
    """A project without git, with one note."""
    root = tmp_path / "shop"
    root.mkdir()
    (root / "a.txt").write_text("a")
    monkeypatch.chdir(root)
    init(capsys)
    assert main(["add", FACT, "--kind", "trap", "--pinned"]) == 0
    assert main(["load"]) == 0
    capsys.readouterr()
    return root


def git_init(root, add="a.txt"):
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.name", "Test")
    git(root, "config", "user.email", "test@example.invalid")
    if add:
        git(root, "add", add)
        git(root, "commit", "-q", "-m", "first")


def keeps(capsys, root, *args):
    """The command, then a load, use the first memory and call nobody else its owner."""
    out = init(capsys) if args == ("init",) else run(capsys, *args)[1]
    _, load = run(capsys, "load")
    assert FACT in load
    for text in (out, load):
        assert "another project" not in text and "lder notes" not in text
    assert used(root) == root.parent / "shop.memory"
    assert FACT in mcp_search(root)


@pytest.mark.parametrize("command", ["init", "load"])
@pytest.mark.parametrize("add", [None, "a.txt", "-A"])  # -A also adds the link to git
def test_a_plain_folder_that_became_a_repo_keeps_its_notes(plain, capsys, command, add):
    git_init(plain, add)
    assert FACT in mcp_search(plain)  # MCP comes first, so no load has helped it
    keeps(capsys, plain, command)


@pytest.mark.parametrize("lines", [0, 1, 2])
def test_so_does_one_with_a_memory_of_an_older_version(plain, capsys, lines):
    identity = plain.parent / "shop.memory" / ".identity"
    kept = identity.read_text().splitlines()[:lines]
    identity.unlink()
    if kept:
        identity.write_text("\n".join(kept) + "\n")
    git_init(plain)
    keeps(capsys, plain, "init")


def test_an_older_memory_without_an_owner_is_kept_when_git_has_the_link(plain, capsys):
    (plain.parent / "shop.memory" / ".identity").unlink()
    git_init(plain, "-A")
    keeps(capsys, plain, "load")


def test_a_repo_that_lost_its_git_folder_keeps_its_notes(plain, capsys):
    git_init(plain)
    keeps(capsys, plain, "load")
    shutil.rmtree(plain / ".git")
    assert FACT in mcp_search(plain)
    keeps(capsys, plain, "init")
    git_init(plain)
    keeps(capsys, plain, "init")


def test_a_worktree_of_the_new_repo_uses_the_same_notes(plain, capsys, monkeypatch, tmp_path):
    git_init(plain)
    git(plain, "worktree", "add", "-q", "-b", "topic", str(tmp_path / "wt"))
    monkeypatch.chdir(tmp_path / "wt")
    assert FACT in mcp_search(tmp_path / "wt")
    init(capsys)
    assert FACT in run(capsys, "load")[1]
    assert used(tmp_path / "wt") == used(plain) == tmp_path / "shop.memory"


def test_git_init_in_a_folder_below_changes_nothing(plain, capsys, monkeypatch):
    (plain / "part").mkdir()
    git_init(plain / "part", None)
    keeps(capsys, plain, "init")
    monkeypatch.chdir(plain / "part")
    assert FACT not in init(capsys) + run(capsys, "load")[1]


@pytest.mark.parametrize("became_repo", [False, True])
def test_another_repo_at_the_path_of_a_plain_folder_starts_empty(
    plain, capsys, monkeypatch, tmp_path, became_repo
):
    old = tmp_path / "shop.memory"
    if became_repo:
        git_init(plain)
        run(capsys, "load")
    other = new_repo(tmp_path / "far")
    (other / "memory-bank").symlink_to("../shop.memory")  # a repo can bring such a link along
    git(other, "add", "memory-bank")
    git(other, "commit", "-q", "-m", "a link")
    shutil.rmtree(plain)
    clone(other, plain)
    monkeypatch.chdir(plain)
    before = files_of(old)
    _, out = run(capsys, "load")
    assert FACT not in out + mcp_search(plain) and says_how(out, old)
    assert files_of(old) == before


def clone_with_a_link(place, source, monkeypatch):
    """Another project in the same folder. Its repo brings a link to the older notes along."""
    other = new_repo(source)
    (other / "memory-bank").symlink_to("../shop.memory")
    git(other, "add", "memory-bank")
    git(other, "commit", "-q", "-m", "a link")
    shutil.rmtree(place)
    clone(other, place)
    monkeypatch.chdir(place)


@pytest.mark.parametrize("made_by", ["plain folder", "no commit yet", "0.3"])
def test_the_own_memory_that_init_names_is_the_one_in_use(
    plain, capsys, monkeypatch, tmp_path, made_by
):
    old = tmp_path / "shop.memory"
    if made_by == "no commit yet":
        git_init(plain, None)
        run(capsys, "load")
    if made_by == "0.3":
        (old / ".identity").unlink()
    clone_with_a_link(plain, tmp_path / "far", monkeypatch)
    before = files_of(old)
    out = init(capsys)
    own = tmp_path / "shop-own.memory"
    assert f"Memory folder: {own} " in out and says_how(out, old)
    assert main(["add", OWN, "--kind", "trap", "--pinned"]) == 0
    for _ in range(2):
        _, out = run(capsys, "load")
        assert OWN in out and FACT not in out
        assert FACT not in mcp_search(plain) and "No matching" in mcp_search(plain)
        assert used(plain) == own
        init(capsys)
    assert files_of(old) == before


def test_a_stated_path_is_kept_when_git_has_a_link_to_the_same_name(
    plain, capsys, monkeypatch, tmp_path
):
    clone_with_a_link(plain, tmp_path / "far", monkeypatch)
    init(capsys, "--path", str(tmp_path / "shop.memory"))
    assert FACT in run(capsys, "load")[1]
    (plain / ".memory-path").unlink()
    assert FACT in run(capsys, "load")[1]


# --- a memory that lost its id ------------------------------------------------------------


@pytest.mark.parametrize("place", ["proj.memory", "elsewhere"])
def test_the_place_in_the_record_finds_a_memory_without_an_id(repo, old, capsys, place):
    if place != "proj.memory":
        old = old.rename(old.with_name(place))
        init(capsys, "--path", str(old))
        (repo / ".memory-path").unlink()
    (old / ".identity").unlink()
    (repo / "memory-bank").unlink()
    _, out = run(capsys, "load")
    assert FACT in out and "not there" not in out and "lder notes" not in out
    assert used(repo) == old


def test_a_memory_with_another_id_at_the_place_in_the_record_is_not_used(repo, old, capsys):
    (old / ".identity").write_text("0" * 32 + "\n")
    (repo / "memory-bank").unlink()
    assert FACT not in run(capsys, "load")[1]


def test_the_line_tells_an_agent_to_ask_first(unrelated, capsys):
    for out in (run(capsys, "load")[1], init(capsys)):
        [line] = [line for line in out.splitlines() if "lder notes" in line]
        assert "An agent asks the person first" in line
