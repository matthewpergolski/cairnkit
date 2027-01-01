"""Atlas pages that describe cairnkit itself, and the tables in code that give them meaning."""

from __future__ import annotations

from pathlib import Path

from cairnkit.docs_cmd import Page
from cairnkit.docs_inventory import ProjectInventory, node_id
from cairnkit.docs_maps import (
    ANY,
    CREATED,
    Group,
    Lifecycle,
    Transition,
    architecture_pages,
    hook_page,
    lifecycle_page,
)

_STATUSES = ("active", "superseded", "expired", "wrong", "promoted")
NOT_PURGED = Group("Any state but purged", "schema", "STATUSES")
OPEN_CARD = Group("Any open state", "cards", "OPEN")
FACT_LIFECYCLE = Lifecycle(
    page="fact-lifecycle",
    title="Fact lifecycle",
    module="schema",
    name="STATUSES",
    field="status",
    extra=("purged",),
    transitions=(
        Transition(CREATED, "active", "memory add", "writing.add_fact"),
        Transition(CREATED, "active", "a preset rule", "presets._record"),
        Transition("active", "superseded", "memory add --supersedes", "writing.add_fact"),
        Transition(CREATED, "active", "the owner approves an agent rule", "writing._told_copy"),
        Transition("active", "superseded", "its told copy replaces it", "writing._copied"),
        Transition("active", "superseded", "tidy: duplicate", "tidy._duplicates"),
        Transition("active", "superseded", "tidy: replaced in words", "tidy._replaced_in_words"),
        Transition("superseded", "superseded", "tidy: chain to the newest", "tidy._chains"),
        Transition("active", "expired", "tidy: one-time approval landed", "tidy._landed"),
        Transition("active", "expired", "tidy: pinned and ended", "tidy.build_proposals"),
        Transition("active", "expired", "auto retire: ended or file gone", "autotidy.find"),
        Transition("active", "superseded", "auto retire: exact repeat", "autotidy.find"),
        Transition("active", "expired", "a fact the 0.3.1 gate wrote", "legacy.clean"),
        Transition(
            "active", "expired", "purge of a damaged line that ended it", "writing._whole_end"
        ),
        Transition(
            "active", "expired", "end date or merged branch", "state.effective_status", True
        ),
        Transition("expired", "active", "memory keep (read-time expiry only)", "writing.keep_fact"),
        *(
            Transition(NOT_PURGED, status, "memory change --status", "writing._one_change")
            for status in _STATUSES
        ),
        Transition(NOT_PURGED, "purged", "memory purge", "writing.purge_fact"),
    ),
)
CARD_LIFECYCLE = Lifecycle(
    page="card-lifecycle",
    title="Card lifecycle",
    module="cards",
    name="STATES",
    field="state",
    extra=(),
    transitions=(
        Transition(CREATED, "next", "memory card add", "cards._add"),
        Transition(CREATED, "backlog", "memory card add --backlog", "cards._add"),
        Transition(CREATED, "doing", "memory card add --start", "cards._add"),
        Transition(CREATED, "doing", "a helper call with no open card", "cards.on_call"),
        Transition(CREATED, "backlog", "a story ask at stop", "docs_asks.post_card"),
        Transition(OPEN_CARD, "doing", "a helper call names an open card", "cards.on_call"),
        Transition(ANY, "doing", "memory card start", "cards._start"),
        Transition(ANY, "next", "memory card next", "cards._run"),
        Transition(ANY, "backlog", "memory card backlog", "cards._run"),
        Transition(ANY, "blocked", "memory card block", "cards._run"),
        Transition(ANY, "dropped", "memory card drop", "cards._run"),
        Transition(ANY, "done", "memory card done", "cards.run_done"),
        Transition("doing", "done", "its helper ended with proof", "cards._done"),
        Transition(OPEN_CARD, "done", "a story card matches the code", "docs_stop.close_cards"),
    ),
)
LIFECYCLES = (FACT_LIFECYCLE, CARD_LIFECYCLE)

# Each area of the package and the module stems it claims: an exact stem, or a prefix and `*`.
# The first area in this order that claims a module wins. A module that none claims is Unsorted.
AREAS = (
    ("cli", ("cli", "mcp_server")),
    ("docs", ("docs_*",)),
    (
        "hooks",
        ("hookrun", "hooks_cmd", "adapters", "githook", "session", "helpers", "reads", "watched"),
    ),
    ("guards", ("beforeshell", "forgery", "loopbreak", "branchgate", "rule_notices")),
    (
        "load",
        ("load", "selection", "discover", "hygiene", "live", "signals", "native", "project_adrs"),
    ),
    ("facts", ("writing", "reading", "ranking", "similar", "usage", "transfer", "check")),
    ("tidy", ("tidy", "autotidy", "not_landed", "followups", "landed", "repair", "legacy")),
    ("board", ("board", "cards")),
    ("rules", ("rules", "rules_target", "presets", "detect", "enforcement", "instruction*")),
    (
        "trust",
        ("secretscan", "envsecrets", "owner_evidence", "pending_asks", "told_match", "transcripts"),
    ),
    (
        "setup",
        (
            "init",
            "migrate*",
            "candidates",
            "update",
            "install_source",
            "progress",
            "refresh",
            "skills",
            "pstack_bundle",
            "scrum",
            "harness_local",
        ),
    ),
    (
        "core",
        (
            "schema",
            "state",
            "store",
            "memory",
            "config",
            "paths",
            "plainfile",
            "clock",
            "deadline",
            "markers",
            "ignore",
        ),
    ),
)


def build_cairnkit_pages(root: Path, inv: ProjectInventory) -> list[Page]:
    root_id = "cairnkit"
    children = [
        page
        for page in (
            hook_page(inv, root_id),
            *(lifecycle_page(inv, lc, root_id) for lc in LIFECYCLES),
        )
        if page
    ]
    areas = architecture_pages(inv, AREAS, root_id)
    children += areas[:1]
    map_lines = ["flowchart LR"]
    map_lines += [f"    p_{node_id(page.id)}[{page.title}]" for page in children]
    if inv.layout_entries:
        map_lines.append("    subgraph Layout[Top-level layout]")
        for entry in inv.layout_entries:
            map_lines.append(f"        {node_id(entry)}[{entry}]")
        map_lines.append("    end")
    sources = ["README.md"]
    if (root / "pyproject.toml").is_file():
        sources.append("pyproject.toml")
    root_body = (
        f"# {inv.project_name}\n\n"
        f"{inv.summary}\n\n"
        "This atlas was written by `memory docs`. Open the project folder in "
        "[Nessa Docs](https://github.com/nessalabs/nessa-docs) to browse the "
        "diagrams. Boxes with a + open a deeper page.\n\n"
        "The root `sourceRevision` is the git commit inventoried for this system "
        "map. It is not a claim that every child page was behavior-reviewed at "
        "that commit. Child template pages omit `sourceRevision`.\n\n"
        "```mermaid\n" + "\n".join(map_lines) + "\n```\n"
    )
    readme = Page(
        state_path="README.md",
        id=root_id,
        title=inv.project_name,
        kind="system",
        status="implemented",
        summary=inv.summary,
        parent=None,
        sources=tuple(sources),
        diagram_links={f"p_{node_id(page.id)}": page.id for page in children},
        body=root_body,
        source_revision=inv.revision,
    )
    return [readme, *children, *areas[1:]]
