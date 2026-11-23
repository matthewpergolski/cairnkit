"""`memory docs`: write a Nessa Docs atlas under docs/state."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from cairnkit import plainfile
from cairnkit.memory import Memory, MemoryMissing
from cairnkit.paths import Project
from cairnkit.selection import clean_path
from cairnkit.writing import fail

if TYPE_CHECKING:
    from cairnkit.docs_inventory import ProjectInventory

STATE_DIR = Path("docs") / "state"
_SCALAR = r'(?:[A-Za-z0-9_./-]+|"(?:[^"\\]|\\.)*")'
# What render_page writes, line by line. A page with this front matter is the tool's own.
_ATLAS_FRONT_MATTER = re.compile(
    rf"---\nid: \S+\ntitle: {_SCALAR}\nkind: \S+\nstatus: \S+\n"
    rf"summary: {_SCALAR}\nparent: {_SCALAR}\n"
    r'(?:sourceRevision: "[^"\n]+"\n)?'
    r"sources:\n(?:  \[\]\n|(?:  - .+\n)+)"
    r"diagramLinks:(?: \{\}\n|\n(?:  .+\n)+)"
    r"---\n\n"
)


@dataclass(frozen=True)
class Page:
    state_path: str
    id: str
    title: str
    kind: str
    status: str
    summary: str
    parent: str | None
    sources: tuple[str, ...] = ()
    diagram_links: dict[str, str] = field(default_factory=dict)
    body: str = ""
    source_revision: str | None = None


@dataclass(frozen=True)
class Absent:
    pass


@dataclass(frozen=True)
class Current:
    pass


@dataclass(frozen=True)
class Stale:
    changed: tuple[str, ...]

    def __post_init__(self) -> None:
        ordered = tuple(sorted(set(self.changed)))
        if not ordered or ordered != self.changed:
            raise ValueError("Stale.changed must be non-empty, unique, and sorted")


@dataclass(frozen=True)
class Unknown:
    """The code could not be listed, so nothing says whether the atlas is current."""

    reason: str


AtlasFreshness = Absent | Current | Stale | Unknown


def _yaml_scalar(value: object) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    text = str(value)
    if re.fullmatch(r"[A-Za-z0-9_./-]+", text):
        return text
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def render_page(page: Page) -> str:
    lines = ["---", f"id: {page.id}", f"title: {_yaml_scalar(page.title)}", f"kind: {page.kind}"]
    lines.append(f"status: {page.status}")
    lines.append(f"summary: {_yaml_scalar(page.summary)}")
    lines.append(f"parent: {_yaml_scalar(page.parent)}")
    if page.source_revision:
        lines.append(f'sourceRevision: "{page.source_revision}"')
    lines.append("sources:")
    if page.sources:
        lines.extend(f"  - {item}" for item in page.sources)
    else:
        lines.append("  []")
    if page.diagram_links:
        lines.append("diagramLinks:")
        lines.extend(f"  {key}: {value}" for key, value in page.diagram_links.items())
    else:
        lines.append("diagramLinks: {}")
    lines.append("---")
    lines.append("")
    lines.append(page.body.rstrip())
    lines.append("")
    return "\n".join(lines)


def build_atlas(project: Project, inv: ProjectInventory | None = None) -> list[Page]:
    """The atlas pages from `inv`, or from a new inventory, which raises ListingFailed."""
    from cairnkit.docs_inventory import ProjectKind, inventory
    from cairnkit.docs_pages_cairnkit import build_cairnkit_pages
    from cairnkit.docs_pages_generic import build_generic_pages

    inv = inventory(project.root) if inv is None else inv
    if inv.kind is ProjectKind.CAIRNKIT:
        return build_cairnkit_pages(project.root, inv)
    return build_generic_pages(project.root, inv)


def write_atlas(root: Path, pages: list[Page], *, dry_run: bool) -> list[Path]:
    written: list[Path] = []
    for page in pages:
        path = root / STATE_DIR / page.state_path
        written.append(path)
        if dry_run:
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        plainfile.write_text(path, render_page(page), encoding="utf-8")
    return written


def _prune_old_pages(
    root: Path, atlas: dict[Path, str], written: list[Path], *, dry_run: bool
) -> list[Path]:
    """Remove each atlas page that has no source now. All else in the folder stays."""
    state = root / STATE_DIR
    removed = sorted((path for path in atlas if path not in written), reverse=True)
    for path in [] if dry_run else removed:
        path.unlink(missing_ok=True)
        for folder in path.parents:
            if folder == state or any(folder.iterdir()):
                break
            folder.rmdir()
    return removed


_SOURCE_REVISION_LINE = re.compile(r"^sourceRevision:[^\n]*\n", re.MULTILINE)


def _strip_source_revision(text: str) -> str:
    return _SOURCE_REVISION_LINE.sub("", text)


def _atlas_pages(root: Path) -> dict[Path, str]:
    """The pages under docs/state that render_page wrote, with no `sourceRevision` line. A page
    that is a link, is under one, or is not a regular file (a pipe there would hang a read) is
    not the tool's own."""
    from cairnkit.docs_inventory import read_file

    state = root / STATE_DIR
    found: dict[Path, str] = {}
    if plainfile.through_link(root, state) or not state.is_dir():
        return found
    for path in sorted(state.rglob("*.md")):
        text = read_file(root, path.relative_to(root).as_posix())
        if text is not None and _ATLAS_FRONT_MATTER.match(text):
            found[path] = _strip_source_revision(text)
    return found


def _not_ours(root: Path, path: Path, atlas: dict[Path, str]) -> bool:
    """Something else holds this atlas path, such as a hand-written page or a link. It stays."""
    return path not in atlas and (os.path.lexists(path) or plainfile.through_link(root, path))


def atlas_freshness(project: Project) -> AtlasFreshness:
    """How the atlas on disk compares with the code. No file in the project makes it raise."""
    from cairnkit.docs_inventory import ListingFailed

    disk = _atlas_pages(project.root)
    if not disk:
        return Absent()
    try:
        pages = build_atlas(project)
    except ListingFailed as exc:
        return Unknown(str(exc))
    return freshness(project.root, pages, disk)


def freshness(
    root: Path, pages: list[Page], disk: dict[Path, str] | None = None
) -> Absent | Current | Stale:
    """How the atlas on disk compares with these pages. `disk` is the atlas on disk when the
    caller has listed it already."""
    disk = _atlas_pages(root) if disk is None else disk
    if not disk:
        return Absent()
    fresh = {
        root / STATE_DIR / page.state_path: _strip_source_revision(render_page(page))
        for page in pages
    }
    changed = tuple(
        sorted(
            path.relative_to(root).as_posix()
            for path in {*fresh, *disk}
            if fresh.get(path) != disk.get(path) and not _not_ours(root, path, disk)
        )
    )
    if not changed:
        return Current()
    return Stale(changed)


def status_line(project: Project) -> str | None:
    """One line for `memory status` when the atlas differs from the code. Never raises."""
    try:
        result = atlas_freshness(project)
    except Exception:
        return None
    if not isinstance(result, Stale):
        return None
    return (
        f"Docs atlas: {len(result.changed)} page(s) in {STATE_DIR.as_posix()} differ from the "
        "code. `memory docs --force` uses no model and no network. It rewrites only the atlas "
        "pages, removes an atlas page that has no source now, and keeps all other Markdown. "
        "The folder may be tracked, so nothing runs it by itself, and no session hears this. "
        "`memory docs --check` fails while they differ, for a project that wants CI to own it."
    )


def run_docs_check(project: Project) -> int:
    result = atlas_freshness(project)
    if isinstance(result, Unknown):
        return fail(result.reason)
    if isinstance(result, Stale):
        for path in result.changed:
            print(path)
        return 1
    return 0


def run_docs(project: Project, path: str | None, dry_run: bool, force: bool) -> int:
    try:
        Memory.open(project, path)
    except MemoryMissing as exc:
        return fail(str(exc))

    from cairnkit.docs_inventory import ListingFailed

    root = project.root
    if plainfile.through_link(root, root / STATE_DIR):
        return fail(
            f"{STATE_DIR.as_posix()} is a link or is under one, so a page could land outside "
            "the repo. Make it a plain folder.\nNothing changed."
        )
    atlas = _atlas_pages(root)
    if atlas and not force and not dry_run:
        return fail(
            f"{STATE_DIR.as_posix()} already exists ({len(atlas)} atlas page(s)). "
            "Re-run with --force to rewrite them, or remove them first.\nNothing changed."
        )

    try:
        pages = build_atlas(project)
    except ListingFailed as exc:
        return fail(str(exc))
    kept = [
        path for page in pages if _not_ours(root, path := root / STATE_DIR / page.state_path, atlas)
    ]
    mine = [page for page in pages if root / STATE_DIR / page.state_path not in kept]
    paths = write_atlas(root, mine, dry_run=dry_run)
    removed = _prune_old_pages(root, atlas, paths, dry_run=dry_run) if force else []
    rels = [clean_path(p.relative_to(root).as_posix()) for p in paths]
    if dry_run:
        print(f"Would write {len(rels)} page(s) under {STATE_DIR.as_posix()}:")
        for rel in rels:
            print(f"  {rel}")
        for path in removed:
            print(f"  remove {clean_path(path.relative_to(root).as_posix())}")
    else:
        print(f"Wrote {len(rels)} page(s) under {STATE_DIR.as_posix()}:")
        for rel in rels:
            print(f"  {rel}")
        for path in removed:
            print(f"  removed {clean_path(path.relative_to(root).as_posix())}")
    for path in kept:
        why = (
            "it is a link or is under one"
            if plainfile.through_link(root, path)
            else "it is not an atlas page"
        )
        print(f"  keep {clean_path(path.relative_to(root).as_posix())}: {why}")
    print(
        "Browse with Nessa Docs: https://github.com/nessalabs/nessa-docs "
        "(open this project folder in the app)."
    )
    return 0
