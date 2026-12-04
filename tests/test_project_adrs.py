"""Private decision records and project ADRs: where a project keeps its ADRs, what the load
shows of them, and how a private decision record is promoted to one."""

from __future__ import annotations

from pathlib import Path

import pytest

from cairnkit.project_adrs import AdrPlace, find


def put(root: Path, rel: str, text: str = "# A decision\n") -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def root(tmp_path: Path) -> Path:
    path = tmp_path / "proj"
    path.mkdir()
    return path


def places(root: Path) -> tuple[AdrPlace, ...]:
    return find(root, root.parent / "proj.memory")


# --- where a project keeps its ADRs ------------------------------------------------------------


def test_a_known_folder_with_one_adr_is_a_place(root):
    put(root, "doc/adr/0001-x.md")
    assert places(root) == (AdrPlace("doc/adr", ("0001-x.md",)),)


def test_a_known_folder_counts_each_md_file_whatever_its_name(root):
    put(root, "adr/choose-database.md")
    put(root, "adr/0002_use-x.MD")
    assert places(root) == (AdrPlace("adr", ("0002_use-x.MD", "choose-database.md")),)


def test_a_known_folder_matches_in_any_case_and_keeps_its_name_on_disk(root):
    put(root, "docs/ADR/ADR-0001-use-x.md")
    assert places(root) == (AdrPlace("docs/ADR", ("ADR-0001-use-x.md",)),)


def test_the_adr_dir_folder_comes_before_a_fuller_known_folder(root):
    put(root, "architecture/records/0001-a.md")
    for n in range(1, 4):
        put(root, f"docs/adr/000{n}-b.md")
    put(root, ".adr-dir", "architecture/records\n")
    assert [place.path for place in places(root)] == ["architecture/records", "docs/adr"]


def test_each_log4brains_adr_folder_is_a_place(root):
    put(root, "docs/arch-decisions/20200101-a.md")
    put(root, "packages/api/adr/20200102-b.md")
    put(
        root,
        ".log4brains.yml",
        "project:\n  name: x\n  adrFolder: ./docs/arch-decisions # The location of your ADR files\n"
        "  packages:\n    - name: api\n      adrFolder: 'packages/api/adr/'\n",
    )
    assert [place.path for place in places(root)] == ["docs/arch-decisions", "packages/api/adr"]


def test_a_known_folder_with_more_files_comes_first(root):
    put(root, "docs/decisions/0001-a.md")
    put(root, "doc/adr/0001-a.md")
    put(root, "doc/adr/0002-b.md")
    assert [place.path for place in places(root)] == ["doc/adr", "docs/decisions"]


def test_the_load_shows_at_most_three_places(root):
    for folder in ("doc/adr", "docs/adr", "docs/adrs", "docs/decisions"):
        put(root, f"{folder}/0001-a.md")
    assert len(places(root)) == 3


def test_a_folder_with_only_a_readme_index_and_template_is_no_place(root):
    for name in ("README.md", "index.md", "template.md", "adr-Template-v2.md", "notes.txt"):
        put(root, f"docs/adr/{name}")
    assert places(root) == ()


def test_a_project_with_no_adr_folder_has_no_place(root):
    put(root, "src/app.py", "x = 1\n")
    assert places(root) == ()


def test_a_known_folder_that_links_outside_the_repo_is_skipped(root, tmp_path):
    put(tmp_path / "outside", "0001-x.md")
    (root / "docs").mkdir()
    (root / "docs" / "adr").symlink_to(tmp_path / "outside", target_is_directory=True)
    assert places(root) == ()


@pytest.mark.parametrize("named", ["../outside", "/etc", ".git/adr", "memory-bank/notes"])
def test_a_config_folder_outside_the_repo_or_in_git_or_the_memory_is_skipped(root, tmp_path, named):
    put(tmp_path / "outside", "0001-x.md")
    put(root, ".git/adr/0001-x.md")
    put(root, "memory-bank/notes/0001-x.md")
    put(root, ".adr-dir", f"{named}\n")
    assert places(root) == ()


def test_an_adr_file_that_is_a_link_does_not_count(root, tmp_path):
    put(tmp_path, "secret.md")
    (root / "adr").mkdir()
    (root / "adr" / "0001-x.md").symlink_to(tmp_path / "secret.md")
    assert places(root) == ()
