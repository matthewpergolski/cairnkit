"""A note ends when git shows that its work landed. Absence alone never says that it did."""

from __future__ import annotations

import subprocess

import pytest
from conftest import cut_git, git

from cairnkit.cli import main
from cairnkit.paths import DONE, OPEN, UNSURE, branch_reader, merged_checker


def _commit(path, name, text="one\n"):
    (path / name).write_text(text)
    git(path, "add", name)
    git(path, "commit", "-qm", f"change {name} to {text.strip()}")


def _note(capsys, *args) -> str:
    capsys.readouterr()
    assert main(["add", "A note on this work.", *args]) == 0
    return capsys.readouterr().out.split("added ")[1].split()[0]


def _tidy(capsys) -> str:
    capsys.readouterr()
    assert main(["tidy", "--auto", "--dry-run"]) == 0
    return capsys.readouterr().out


def _squash(repo, branch, into="main"):
    git(repo, "switch", "-q", into)
    git(repo, "merge", "-q", "--squash", branch)
    git(repo, "commit", "-qm", f"{branch} (#1)")


def _work(repo, capsys, branch="work") -> str:
    git(repo, "switch", "-qc", branch)
    _commit(repo, f"{branch}.txt")
    return _note(capsys, "--short")


@pytest.fixture
def remote(repo, tmp_path):
    bare = tmp_path / "bare.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(bare))
    git(repo, "remote", "add", "origin", str(bare))
    git(repo, "push", "-q", "-u", "origin", "main")
    git(repo, "remote", "set-head", "origin", "main")
    return bare


def test_a_squash_ends_the_note_after_the_base_changes_the_same_lines(mem, repo, capsys):
    fact = _work(repo, capsys)
    _squash(repo, "work")
    _commit(repo, "work.txt", "two\n")
    assert fact in _tidy(capsys)


def test_a_squash_of_many_commits_ends_the_note_after_the_base_moves(mem, repo, capsys):
    fact = _work(repo, capsys)
    _commit(repo, "second.txt")
    _squash(repo, "work")
    _commit(repo, "work.txt", "two\n")
    assert fact in _tidy(capsys)


def test_a_branch_with_another_change_to_the_same_file_stays(mem, repo, capsys):
    fact = _work(repo, capsys)
    git(repo, "switch", "-q", "main")
    _commit(repo, "work.txt", "other\n")
    assert fact not in _tidy(capsys)


def test_a_squash_with_the_remote_copy_kept_ends_the_note(mem, repo, capsys, remote):
    fact = _work(repo, capsys)
    git(repo, "push", "-q", "-u", "origin", "work")
    _squash(repo, "work")
    git(repo, "branch", "-qD", "work")
    assert fact in _tidy(capsys)


def test_a_merge_commit_with_the_remote_copy_kept_ends_the_note(mem, repo, capsys, remote):
    fact = _work(repo, capsys)
    git(repo, "push", "-q", "-u", "origin", "work")
    git(repo, "switch", "-q", "main")
    git(repo, "merge", "-q", "--no-ff", "--no-edit", "work")
    git(repo, "branch", "-qD", "work")
    assert fact in _tidy(capsys)


def test_a_remote_copy_with_work_that_did_not_land_stays(mem, repo, capsys, remote):
    fact = _work(repo, capsys)
    git(repo, "push", "-q", "-u", "origin", "work")
    git(repo, "switch", "-q", "main")
    git(repo, "branch", "-qD", "work")
    assert fact not in _tidy(capsys)


def test_a_remote_copy_with_no_commit_of_its_own_stays(mem, repo, capsys, remote):
    git(repo, "switch", "-qc", "work")
    fact = _note(capsys, "--short")
    git(repo, "push", "-q", "-u", "origin", "work")
    git(repo, "switch", "-q", "main")
    git(repo, "branch", "-qD", "work")
    assert fact not in _tidy(capsys)


def test_a_remote_copy_that_gets_new_work_after_a_squash_stays(mem, repo, capsys, remote):
    fact = _work(repo, capsys)
    _commit(repo, "more.txt")
    git(repo, "push", "-q", "-u", "origin", "work")
    git(repo, "reset", "-q", "--hard", "HEAD~1")
    _squash(repo, "work")
    git(repo, "branch", "-qD", "work")
    assert fact not in _tidy(capsys)


def test_a_squash_seen_only_on_the_remote_base_ends_the_note(mem, repo, capsys, remote):
    fact = _work(repo, capsys)
    git(repo, "switch", "-qc", "elsewhere", "main")
    git(repo, "merge", "-q", "--squash", "work")
    git(repo, "commit", "-qm", "work (#1)")
    git(repo, "push", "-q", "origin", "elsewhere:main")
    git(repo, "fetch", "-q")
    assert git(repo, "rev-parse", "main") != git(repo, "rev-parse", "origin/main")
    assert fact in _tidy(capsys)


@pytest.mark.parametrize("integration", ["dev", "develop"])
def test_a_squash_into_an_integration_branch_ends_the_note(mem, repo, capsys, remote, integration):
    git(repo, "branch", integration)
    fact = _work(repo, capsys)
    _squash(repo, "work", into=integration)
    assert fact in _tidy(capsys)


def test_a_merge_into_any_other_branch_ends_nothing(mem, repo, capsys):
    git(repo, "branch", "stack")
    fact = _work(repo, capsys)
    _squash(repo, "work", into="stack")
    assert fact not in _tidy(capsys)


def test_a_note_on_the_integration_branch_ends_when_it_reaches_the_default(mem, repo, capsys):
    git(repo, "switch", "-qc", "dev")
    _commit(repo, "dev.txt")
    fact = _note(capsys, "--short")
    assert fact not in _tidy(capsys)
    git(repo, "switch", "-q", "main")
    git(repo, "merge", "-q", "--no-ff", "--no-edit", "dev")
    git(repo, "switch", "-qc", "next")
    git(repo, "branch", "-qD", "dev")
    assert fact in _tidy(capsys)


def test_a_deleted_branch_with_work_that_did_not_land_stays_and_tidy_names_it(mem, repo, capsys):
    fact = _work(repo, capsys)
    git(repo, "switch", "-q", "main")
    git(repo, "branch", "-qD", "work")
    out = _tidy(capsys)
    assert "Nothing to retire." in out
    assert "unknown" in out and fact in out


def test_a_deleted_branch_whose_recorded_work_was_squashed_ends_the_note(mem, repo, capsys):
    fact = _work(repo, capsys)
    _squash(repo, "work")
    _commit(repo, "work.txt", "two\n")
    git(repo, "branch", "-qD", "work")
    assert "Would retire" in _tidy(capsys)
    assert fact in _tidy(capsys)


def test_a_rule_until_merged_stops_loading_after_a_squash_and_a_later_change(mem, repo, capsys):
    git(repo, "switch", "-qc", "work")
    _commit(repo, "work.txt")
    assert main(["add", "Rebase this work first.", "--kind", "rule", "--until-merged"]) == 0
    capsys.readouterr()
    assert main(["load"]) == 0
    assert "Rebase this work first." in capsys.readouterr().out
    _squash(repo, "work")
    _commit(repo, "work.txt", "two\n")
    capsys.readouterr()
    assert main(["load"]) == 0
    assert "Rebase this work first." not in capsys.readouterr().out


def _questions(repo, monkeypatch, branch="work") -> tuple[bool, list[str]]:
    """Did the branch land, and what git was asked for that."""
    asked, real = [], subprocess.run

    def run(argv, **options):
        asked.append(" ".join(map(str, argv[1:])))
        return real(argv, **options)

    with monkeypatch.context() as patch:
        patch.setattr(subprocess, "run", run)
        return merged_checker(repo)(branch), asked


def test_git_shows_no_patch_when_no_commit_touches_each_file_of_the_branch(repo, monkeypatch):
    git(repo, "switch", "-qc", "work")
    _commit(repo, "work.txt")
    _commit(repo, "second.txt")
    git(repo, "switch", "-q", "main")
    _commit(repo, "work.txt")
    _commit(repo, "third.txt")
    landed, asked = _questions(repo, monkeypatch)
    assert not landed
    assert [ask for ask in asked if ask.startswith("log")]
    assert not [ask for ask in asked if ask.startswith("log -p")]


def test_a_branch_that_goes_on_from_the_main_line_costs_one_question(repo, monkeypatch):
    git(repo, "switch", "-qc", "work")
    _commit(repo, "work.txt")
    git(repo, "switch", "-q", "--detach")
    landed, asked = _questions(repo, monkeypatch)
    assert not landed
    about_commits = ("merge-base", "merge-tree", "diff", "log")
    assert [ask.split()[0] for ask in asked if ask.startswith(about_commits)] == ["merge-base"]


def test_a_squash_that_the_main_line_changed_later_costs_no_more_than_this(repo, monkeypatch):
    git(repo, "switch", "-qc", "work")
    _commit(repo, "work.txt")
    _commit(repo, "second.txt")
    _squash(repo, "work")
    _commit(repo, "work.txt", "two\n")
    landed, asked = _questions(repo, monkeypatch)
    assert landed
    about_commits = ("merge-base", "merge-tree", "rev-parse", "diff", "log")
    assert len([ask for ask in asked if ask.startswith(about_commits)]) <= 10, asked


@pytest.mark.parametrize("name", [":colon.txt", "a [b]*.txt", "two\nlines.txt", " caf\u00e9.txt"])
def test_a_squash_counts_whatever_its_files_are_called(repo, monkeypatch, name):
    git(repo, "switch", "-qc", "work")
    _commit(repo, "work.txt")
    (repo / name).write_text("one\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "a file with a strange name")
    _squash(repo, "work")
    _commit(repo, "work.txt", "two\n")
    assert _questions(repo, monkeypatch)[0]


@pytest.mark.parametrize("kind", ["rename", "mode", "binary"])
def test_a_squash_counts_when_a_change_with_no_lines_came_before_it(repo, monkeypatch, kind):
    def change():
        if kind == "rename":
            git(repo, "mv", "old.txt", "new.txt")
        elif kind == "mode":
            git(repo, "update-index", "--chmod=+x", "old.txt")
        else:
            (repo / "old.txt").write_bytes(b"\0two")
            git(repo, "add", "old.txt")
        git(repo, "commit", "-qm", f"a {kind}")
        git(repo, "reset", "-q", "--hard")

    (repo / "old.txt").write_bytes(b"\0one" if kind == "binary" else b"one\ntwo\nthree\n")
    git(repo, "add", "old.txt")
    git(repo, "commit", "-qm", "start")
    git(repo, "switch", "-qc", "work")
    _commit(repo, "work.txt")
    change()
    git(repo, "switch", "-q", "main")
    change()
    git(repo, "commit", "--amend", "-qm", "the same by another hand")
    _squash(repo, "work")
    _commit(repo, "work.txt", "two\n")
    assert _questions(repo, monkeypatch)[0]


LIKE = [b"1 ", b"1\t", b"1\r", b"1\x0c", b"1\xff", b"1\x0b2", "1\u20282".encode()]


def _lands_as(repo, monkeypatch, ours: bytes, theirs: bytes, older: bool) -> str:
    """`work` writes `ours`, the main line writes `theirs` and then something else. Git lists the
    patch of that last change after the one that counts when its date is `older`."""

    def commit(text, day):
        monkeypatch.setenv("GIT_COMMITTER_DATE", f"2026-10-{day:02}T12:00:00Z")
        (repo / "a.txt").write_bytes(text + b"\n")
        git(repo, "add", "a.txt")
        git(repo, "commit", "-qm", f"a change on day {day}")

    commit(b"0", 1)
    git(repo, "switch", "-qc", "work")
    commit(ours, 2)
    git(repo, "switch", "-q", "main")
    commit(theirs, 11)
    commit(b"2", 10 if older else 12)
    return branch_reader(repo)("work")


@pytest.mark.parametrize("older", [False, True], ids=["last patch", "first patch"])
@pytest.mark.parametrize("text", LIKE, ids=repr)
def test_a_change_that_only_looks_alike_is_no_squash(repo, monkeypatch, text, older):
    """The end of a line and a byte that is no text make another change, in each place of the
    patches that git prints."""
    assert _lands_as(repo, monkeypatch, b"1", text, older) == OPEN


@pytest.mark.parametrize("older", [False, True], ids=["last patch", "first patch"])
@pytest.mark.parametrize("text", LIKE, ids=repr)
def test_a_squash_counts_whatever_its_last_line_ends_with(repo, monkeypatch, text, older):
    assert _lands_as(repo, monkeypatch, text, text, older) == DONE


def test_two_bytes_that_are_no_text_are_not_alike(repo, monkeypatch):
    assert _lands_as(repo, monkeypatch, b"\xfe", b"\xff", False) == OPEN


def test_a_nul_in_a_line_does_not_end_the_patch(repo, monkeypatch):
    (repo / ".gitattributes").write_text("a.txt diff\n")
    git(repo, "add", ".gitattributes")
    assert _lands_as(repo, monkeypatch, b"1", b"1\0" + b"2", False) == OPEN


@pytest.mark.parametrize(
    ("question", "rows"),
    [
        ("merge-base", ["half"]),
        ("merge-tree", ["half"]),
        ("rev-parse", [0, 1]),
        ("rev-parse", [0, 1, 2, 2]),
        ("rev-parse", [0, 1, "half"]),
    ],
    ids=str,
)
def test_half_an_answer_about_commits_proves_nothing(repo, monkeypatch, question, rows):
    """`work` changes a file and restores it, so nothing of it can land."""
    git(repo, "switch", "-qc", "work")
    _commit(repo, "README.md", "other\n")
    git(repo, "revert", "--no-edit", "HEAD")
    git(repo, "switch", "-q", "main")
    _commit(repo, "main.txt")
    assert branch_reader(repo)("work") == OPEN
    real, cut = subprocess.run, []

    def run(argv, **options):
        done = real(argv, **options)
        if argv[1] == question and (question != "rev-parse" or "^{tree}" in argv[-1]):
            lines = done.stdout.split()
            lines = [lines[-1][:20] if row == "half" else lines[row] for row in rows]
            done.stdout = "\n".join(lines) + "\n"
            cut.append(question)
        return done

    monkeypatch.setattr(subprocess, "run", run)
    assert branch_reader(repo)("work") == UNSURE
    assert cut


def _sign(repo, kind: str, step: int) -> None:
    """Stage a change that shows no added or removed line, or that is more than its lines say."""
    path = repo / "extra"
    other = {1: "4" * 40, 2: "5" * 40}[step]
    if kind == "empty file":
        (repo / f"empty{step}").write_bytes(b"")
        git(repo, "add", f"empty{step}")
    elif kind == "no more empty file":
        git(repo, "rm", "-q", f"gone{step}")
    elif kind == "new picture":
        (repo / f"picture{step}").write_bytes(b"\0picture")
        git(repo, "add", f"picture{step}")
    elif kind == "picture":
        (repo / "picture").write_bytes(b"\0" + b"picture" * step)
        git(repo, "add", "picture")
    elif kind == "rename":
        git(repo, "mv", f"name{step}", f"other{step}")
    elif kind == "mode":
        git(repo, "update-index", "--chmod=" + ("+x" if step == 1 else "-x"), "name1")
    elif kind == "link":
        path.unlink(missing_ok=True)
        path.symlink_to(f"target{step}")
        git(repo, "add", "extra")
    elif kind.startswith("submodule"):
        git(repo, "update-index", "--add", "--cacheinfo", f"160000,{other},module")


SIGNS = ["empty file", "no more empty file", "new picture", "picture", "rename", "mode", "link"]
SIGNS += ["submodule", "submodule that settings hide"]


def _signed_work(repo, monkeypatch, kind: str, older: bool, more: bool) -> None:
    """`work` changes a text and makes a change of this kind, and both land in one commit. Then the
    main line changes the text again. With `more`, `work` goes on with one more such change."""
    days = iter((1, 2, 11, 10 if older else 12, 13))

    def commit(text=None):
        day = next(days)
        monkeypatch.setenv("GIT_COMMITTER_DATE", f"2026-10-{day:02}T12:00:00Z")
        if text:
            (repo / "a.txt").write_text(text)
            git(repo, "add", "a.txt")
        git(repo, "commit", "-qm", f"a change on day {day}")
        git(repo, "reset", "-q", "--hard")

    if "hide" in kind:
        git(repo, "config", "diff.ignoreSubmodules", "all")
    for number in (1, 2):
        (repo / f"gone{number}").write_bytes(b"")
        (repo / f"name{number}").write_text(f"one\ntwo\nthree\n{number}\n")
    (repo / "picture").write_bytes(b"\0old")
    git(repo, "add", "-A")
    commit("0\n")
    git(repo, "switch", "-qc", "work")
    _sign(repo, kind, 1)
    commit("1\n")
    git(repo, "switch", "-q", "main")
    _sign(repo, kind, 1)
    commit("1\n")
    commit("2\n")
    git(repo, "switch", "-q", "work")
    if more:
        _sign(repo, kind, 2)
        commit()
    git(repo, "switch", "-q", "--detach", "main")


@pytest.mark.parametrize("older", [False, True], ids=["last patch", "first patch"])
@pytest.mark.parametrize("kind", SIGNS)
def test_more_work_that_shows_no_line_is_not_in_the_squash(repo, monkeypatch, kind, older):
    _signed_work(repo, monkeypatch, kind, older, more=True)
    assert branch_reader(repo)("work") == OPEN


@pytest.mark.parametrize("older", [False, True], ids=["last patch", "first patch"])
@pytest.mark.parametrize("kind", SIGNS)
def test_a_squash_with_a_change_that_shows_no_line_counts(repo, monkeypatch, kind, older):
    _signed_work(repo, monkeypatch, kind, older, more=False)
    assert branch_reader(repo)("work") == DONE


@pytest.mark.parametrize("more", [False, True], ids=["all landed", "more work"])
@pytest.mark.parametrize("kind", SIGNS)
def test_a_tidy_ends_the_note_only_when_all_the_work_landed(
    mem, repo, capsys, monkeypatch, kind, more
):
    _signed_work(repo, monkeypatch, kind, False, more)
    fact = _note(capsys, "--until-merged", "work")
    assert main(["tidy", "--auto"]) == 0
    assert (fact in capsys.readouterr().out) != more


def _same_text(repo, monkeypatch, ours, theirs) -> str:
    """The same lines on both sides. `ours` and `theirs` stage what the lines do not say."""
    for number, (name, stage) in enumerate((("work", ours), ("main", theirs))):
        git(repo, "switch", "-qc" if number == 0 else "-q", name)
        (repo / "a.txt").write_text("1\n")
        git(repo, "add", "a.txt")
        stage()
        git(repo, "commit", "-qm", f"a change on {name}")
        git(repo, "reset", "-q", "--hard")
    _commit(repo, "a.txt", "2\n")
    return branch_reader(repo)("work")


def test_lines_with_another_mode_are_another_change(repo, monkeypatch):
    """A file with a change of both its text and its mode, and a new file that can run."""
    run = ("update-index", "--chmod=+x", "a.txt")
    assert _same_text(repo, monkeypatch, lambda: git(repo, *run), lambda: None) == OPEN


def test_a_link_and_a_file_with_the_same_text_are_another_change(repo, monkeypatch):
    def link():
        (repo / "b").symlink_to("target")
        git(repo, "add", "b")

    def text():
        (repo / "b").write_text("target")
        git(repo, "add", "b")

    assert _same_text(repo, monkeypatch, link, text) == OPEN


def test_a_missing_line_break_at_the_end_is_another_change(repo, monkeypatch):
    def add(text):
        (repo / "b").write_text(text)
        git(repo, "add", "b")

    ours, theirs = (lambda: add("target")), (lambda: add("target\n"))
    assert _same_text(repo, monkeypatch, ours, theirs) == OPEN


def test_a_setting_that_converts_the_text_hides_no_difference(repo, monkeypatch):
    git(repo, "config", "diff.up.textconv", "wc -l <")
    _commit(repo, ".gitattributes", "b diff=up\n")
    _commit(repo, "b", "0\n0\n")

    def add(text):
        (repo / "b").write_text(text)
        git(repo, "add", "b")

    ours, theirs = (lambda: add("one\n")), (lambda: add("other\n"))
    assert _same_text(repo, monkeypatch, ours, theirs) == OPEN


@pytest.mark.parametrize("name", ["UTF-16", "ISO-8859-1"])
def test_a_squash_counts_whatever_the_encoding_of_the_log(repo, monkeypatch, name):
    git(repo, "config", "i18n.logOutputEncoding", name)
    assert _lands_as(repo, monkeypatch, b"1", b"1", False) == DONE


def test_a_cherry_pick_stays_one_whatever_the_encoding_of_the_log(repo, monkeypatch):
    git(repo, "switch", "-qc", "work")
    _commit(repo, "a.txt", "1\n")
    git(repo, "switch", "-q", "main")
    _commit(repo, "b.txt")
    git(repo, "cherry-pick", "work")
    _commit(repo, "c.txt")
    git(repo, "config", "i18n.logOutputEncoding", "UTF-16")
    assert branch_reader(repo)("work") == OPEN


def _with_an_earlier_part(repo, work, main) -> str:
    """`work` makes a change and a text change. The main line gets its own change first, then the
    text change alone, and then it changes the text again."""
    (repo / "old").write_text("one\ntwo\nthree\n")
    git(repo, "add", "old")
    _commit(repo, "a.txt", "0\n")
    for branch, change in (("work", work), ("main", main)):
        git(repo, *(("switch", "-qc") if branch == "work" else ("switch", "-q")), branch)
        change()
        git(repo, "commit", "-qm", f"first on {branch}")
        _commit(repo, "a.txt", "1\n")
        git(repo, "commit", "-q", "--amend", "-m", f"text on {branch}")
    _commit(repo, "a.txt", "2\n")
    return branch_reader(repo)("work")


def _put(repo, name, data):
    (repo / name).write_bytes(data)
    git(repo, "add", name)


def test_a_rename_counts_only_when_the_old_name_is_gone_too(repo):
    """The main line has the file under its new name, and also still under the old one."""
    rename = ("mv", "old", "new")
    text = b"one\ntwo\nthree\n"
    found = _with_an_earlier_part(repo, lambda: git(repo, *rename), lambda: _put(repo, "new", text))
    assert found == OPEN


def test_a_picture_that_the_main_line_has_in_another_form_is_open_work(repo):
    ours, theirs = (lambda: _put(repo, "p", b"\0one")), (lambda: _put(repo, "p", b"\0two"))
    assert _with_an_earlier_part(repo, ours, theirs) == OPEN


def test_a_picture_that_the_main_line_has_already_counts(repo):
    def same():
        _put(repo, "p", b"\0one")

    assert _with_an_earlier_part(repo, same, same) == DONE


SERVICES = "".join(
    f"{name}:\n  image: {name}\n  wait: 30\n  tries: 2\n\n" for name in ("a", "b", "c")
)
GUARDED = "".join(
    f"def {name}(row):\n    name = row['{name}']\n    return name\n\n\n" for name in "abc"
)
BLOCK = "    if not row:\n        return None\n"
PLACES = {  # the text at first, and the same lines at a place in it
    "changed line": (SERVICES, lambda at: _at(SERVICES, f"{at}:", "wait: 30", "wait: 60")),
    "new line": (SERVICES, lambda at: _at(SERVICES, f"{at}:", "tries: 2", "tries: 2\n  safe: yes")),
    "block": (GUARDED, lambda at: _at(GUARDED, f"def {at}", "    name", f"{BLOCK}    name")),
}
NEXT = {"changed line": ("60", "90"), "new line": ("yes", "no"), "block": ("None", "0")}


def _at(text, place, old, new):
    before, found, after = text.partition(place)
    return before + found + after.replace(old, new, 1)


def _placed(repo, monkeypatch, kind: str, main_at: str, older: bool) -> None:
    """`work` changes the place "b" and the main line the same lines at `main_at`. Then the main
    line changes the same file again. Git lists that last patch first, or second when `older`."""
    first, put = PLACES[kind]
    last = put(main_at).replace(*NEXT[kind])
    days = iter((1, 2, 11, 10 if older else 12))
    for branch, text in (("main", first), ("work", put("b")), ("main", put(main_at)), ("", last)):
        if branch:
            git(repo, *(("switch", "-qc") if branch == "work" else ("switch", "-q")), branch)
        monkeypatch.setenv("GIT_COMMITTER_DATE", f"2026-10-{next(days):02}T12:00:00Z")
        (repo / "a.txt").write_text(text)
        git(repo, "add", "a.txt")
        git(repo, "commit", "-qm", f"a change for {branch or 'later'}")


@pytest.mark.parametrize("older", [False, True], ids=["last patch", "first patch"])
@pytest.mark.parametrize("main_at", ["a", "c", "b"])
@pytest.mark.parametrize("kind", PLACES)
def test_the_same_lines_count_only_at_the_same_place(
    mem, repo, capsys, monkeypatch, kind, main_at, older
):
    _placed(repo, monkeypatch, kind, main_at, older)
    landed = main_at == "b"
    assert branch_reader(repo)("work") == (DONE if landed else OPEN)
    fact = _note(capsys, "--until-merged", "work")
    assert main(["tidy", "--auto"]) == 0
    assert (fact in capsys.readouterr().out) == landed


PROOFS = {  # a question behind the proof, and its answer with a part of it gone
    "merge: no text": ("merge-tree", lambda text: ""),
    "merge: half an id": ("merge-tree", lambda text: text[:20] + "\n"),
    "patch: no text": ("log -p", lambda text: ""),
    "patch: half an id": ("log -p", lambda text: text[:60] + "\n"),
    "patch: one is missing": ("log -p", lambda text: text[: text.rindex("\0")]),
}


@pytest.mark.parametrize("main_at", ["a", "b"], ids=["open work", "squash"])
@pytest.mark.parametrize("cut", PROOFS)
def test_half_an_answer_to_the_proof_of_a_squash_is_not_sure(repo, monkeypatch, cut, main_at):
    _placed(repo, monkeypatch, "changed line", main_at, False)
    question, part = PROOFS[cut]
    squash = git(repo, "rev-parse", "main~1").strip()
    real, seen = subprocess.run, []

    def run(argv, **options):
        done = real(argv, **options)
        asked = " ".join(argv[1:])
        if asked.startswith(question) and squash in asked:
            seen.append(asked)
            out = done.stdout
            done.stdout = part(out.decode()).encode() if isinstance(out, bytes) else part(out)
        return done

    monkeypatch.setattr(subprocess, "run", run)
    assert branch_reader(repo)("work") == UNSURE
    assert seen


def test_a_git_with_no_trial_merge_leaves_a_later_changed_squash_open(repo, monkeypatch):
    _placed(repo, monkeypatch, "changed line", "b", False)
    cut = cut_git(monkeypatch, "merge-tree", times=9, code=129)
    assert branch_reader(repo)("work") == OPEN
    assert len(cut) == 2


def test_a_squash_whose_conflict_was_solved_by_hand_is_open(repo):
    """The same lines change, but no merge can show that they are the same work."""
    _commit(repo, "a.txt", "x 1\ny 1\n")
    git(repo, "switch", "-qc", "work")
    _commit(repo, "a.txt", "x 1\ny 2\n")
    git(repo, "switch", "-q", "main")
    for text in ("x 5\ny 1\n", "x 5\ny 2\n", "x 5\ny 3\n"):
        _commit(repo, "a.txt", text)
    assert branch_reader(repo)("work") == OPEN


@pytest.mark.parametrize("kind", ["empty file", "new picture", "link"])
def test_work_that_takes_back_a_part_of_the_squash_is_open(repo, monkeypatch, kind):
    _signed_work(repo, monkeypatch, kind, False, more=False)
    git(repo, "switch", "-q", "work")
    name = {"empty file": "empty1", "new picture": "picture1", "link": "extra"}[kind]
    git(repo, "rm", "-q", name)
    git(repo, "commit", "-qm", "not this one")
    git(repo, "switch", "-q", "main")
    assert branch_reader(repo)("work") == OPEN


def test_the_new_name_of_a_branch_is_read_whatever_the_encoding_of_the_log(repo):
    """The renamed branch is open work, and an answer that cannot be read must not end it."""
    git(repo, "switch", "-qc", "work")
    _commit(repo, "work.txt")
    git(repo, "branch", "-m", "work", "better")
    git(repo, "switch", "-q", "--detach", "main")
    git(repo, "config", "i18n.logOutputEncoding", "UTF-16")
    assert branch_reader(repo)("work") == OPEN
