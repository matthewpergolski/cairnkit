"""After an install and an uninstall, a rules file of the person has the same bytes as before.

One exception: a last line with no line end keeps the one that the tool gave it."""

import pytest

from cairnkit import instructions, rules_target
from cairnkit.cli import main
from cairnkit.instructions import END, START

LOCAL = "CLAUDE.local.md"
OWN = {
    "a last line end": b"# Mine\n\nTabs, not spaces.\n",
    "no last line end": b"# Mine\n\nTabs, not spaces.",
    "own empty lines at the end": b"# Mine\n\n\n\n",
    "one own empty line at the end": b"# Mine\n\n",
    "Windows line ends": b"# Mine\r\n\r\nTabs, not spaces.\r\n",
    "Windows line ends and no last one": b"# Mine\r\n\r\nTabs, not spaces.",
    "Windows line ends and own empty lines": b"# Mine\r\n\r\n\r\n",
    "both kinds of line ends": b"# Mine\r\nTabs.\nNot spaces.\r\n",
    "a byte that is not UTF-8": b"# Gr\xfc\xdfe\n",
    "only empty lines": b"\n\n",
    "nothing": b"",
}
own_files = pytest.mark.parametrize("own", OWN.values(), ids=OWN)


def ended(own):
    """The text with a line end after its last line. Nobody can tell later who wrote that one."""
    return own if not own or own.endswith(b"\n") else own + b"\n"


def write_rules():
    assert main(["instructions", "--write-instructions"]) == 0


def uninstall():
    assert main(["hooks", "uninstall"]) == 0


@own_files
@pytest.mark.parametrize("shared", ["CLAUDE.md", "AGENTS.md"])  # beside AGENTS.md: the import
def test_an_uninstall_gives_an_own_rules_file_its_bytes_back(repo, mem, own, shared):
    (repo / shared).write_text("# Ours\n")
    path = repo / LOCAL
    path.write_bytes(own)
    write_rules()
    assert START in path.read_text(errors="replace")
    uninstall()
    assert path.read_bytes() == ended(own)
    uninstall()  # a second time finds nothing to do
    assert path.read_bytes() == ended(own)


@own_files
def test_a_second_write_and_a_refresh_do_not_lose_what_the_tool_added(
    repo, mem, own, monkeypatch, capsys
):
    path = repo / LOCAL
    (repo / "AGENTS.md").write_text("# Ours\n")
    path.write_bytes(own)
    write_rules()
    first = path.read_bytes()
    write_rules()
    assert main(["init", "--refresh"]) == 0
    assert path.read_bytes() == first
    monkeypatch.setattr(instructions, "TEXT", instructions.TEXT + "\nA newer line.\n")
    assert main(["init", "--refresh"]) == 0
    assert "A newer line." in path.read_text(errors="replace")
    uninstall()
    assert path.read_bytes() == ended(own)


@own_files
def test_a_line_that_the_person_adds_below_the_block_stays(repo, mem, own):
    path = repo / LOCAL
    path.write_bytes(own)
    write_rules()
    path.write_bytes(path.read_bytes() + b"\nLater.\n\n")
    uninstall()
    assert path.read_bytes() == ended(own) + b"\nLater.\n\n"


@own_files
@pytest.mark.parametrize("typed", [b"Typed later.\n", b"\n"], ids=["a line", "an empty line"])
def test_a_line_that_the_person_types_above_the_block_stays(repo, mem, own, typed):
    path = repo / LOCAL
    path.write_bytes(own)
    write_rules()
    path.write_bytes(path.read_bytes().replace(START.encode(), typed + START.encode()))
    uninstall()
    assert path.read_bytes() == ended(own) + typed


@pytest.mark.parametrize(
    "text",
    ["# Mine\n\nThe last line.", f"# Mine\n{START}\nhalf", f"{END}\n# Mine\n{START}\n"],
    ids=["no block", "half a block", "turned markers"],
)
def test_the_import_changes_no_text_when_the_block_is_not_whole(tmp_path, text):
    """Another program can take the block out between the two writes of one command."""
    path = tmp_path / LOCAL
    path.write_text(text)
    rules_target.add_import(path)
    assert path.read_text() == f"@AGENTS.md\n\n{text}"


def test_an_editor_that_changes_the_line_ends_does_not_leave_a_part_of_the_block(repo, mem):
    path = repo / LOCAL
    path.write_bytes(b"# Mine\n")
    write_rules()
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    changed = path.read_bytes()
    assert main(["init", "--refresh"]) == 0
    assert path.read_bytes() == changed  # the same rules, so there is nothing to write
    uninstall()
    assert path.read_bytes() == b"# Mine\r\n"


@pytest.mark.parametrize("shared", ["CLAUDE.md", "AGENTS.md"])
def test_a_file_that_the_tool_made_goes(repo, mem, shared):
    (repo / shared).write_text("# Ours\n")
    write_rules()
    assert (repo / LOCAL).is_file()
    uninstall()
    assert not (repo / LOCAL).exists()
    assert not (repo / ".cursor").exists() and not (repo / ".pi").exists()


def test_an_empty_line_in_a_file_that_the_tool_made_stays(repo, mem):
    write_rules()
    path = repo / LOCAL
    path.write_bytes(path.read_bytes() + b"\n")
    uninstall()
    assert path.read_bytes() == b"\n"


def test_an_import_that_the_person_wrote_stays(repo, mem):
    (repo / "AGENTS.md").write_text("# Ours\n")
    path = repo / LOCAL
    own = b"@AGENTS.md\n\n# Mine\n"
    path.write_bytes(own)
    write_rules()
    uninstall()
    assert path.read_bytes() == own


def test_an_empty_line_before_the_block_of_an_older_version_stays(repo, mem):
    """0.6.0 put an empty line there, and the person can have done so too. Nobody can tell."""
    path = repo / LOCAL
    path.write_text(f"# Mine\n\n{START}\nold\n{END}\n")
    assert main(["init", "--refresh"]) == 0
    uninstall()
    assert path.read_bytes() == b"# Mine\n\n"
