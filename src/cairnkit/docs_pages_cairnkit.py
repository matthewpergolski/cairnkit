"""Atlas pages that describe cairnkit itself (session, lifecycles, CLI layout)."""

from __future__ import annotations

from pathlib import Path

from cairnkit.docs_cmd import Page
from cairnkit.docs_inventory import SKIP_MODULES, ProjectInventory, node_id
from cairnkit.docs_maps import ANY, CREATED, Lifecycle, Transition, lifecycle_page

_STATUSES = ("active", "superseded", "expired", "wrong", "promoted")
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
        Transition("active", "superseded", "tidy: duplicate", "tidy._duplicates"),
        Transition("active", "superseded", "tidy: replaced in words", "tidy._replaced_in_words"),
        Transition("superseded", "superseded", "tidy: chain to the newest", "tidy._chains"),
        Transition("active", "expired", "tidy: one-time approval landed", "tidy._landed"),
        Transition("active", "expired", "tidy: pinned and ended", "tidy.build_proposals"),
        Transition(
            "active", "expired", "end date or merged branch", "state.effective_status", True
        ),
        Transition("expired", "active", "memory keep (read-time expiry only)", "writing.keep_fact"),
        *(
            Transition(ANY, status, "memory change --status", "writing._one_change")
            for status in _STATUSES
        ),
        Transition(ANY, "purged", "memory purge", "writing.purge_fact"),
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
        Transition(ANY, "doing", "a helper call names an open card", "cards.on_call"),
        Transition(ANY, "doing", "memory card start", "cards._start"),
        Transition(ANY, "next", "memory card next", "cards._run"),
        Transition(ANY, "backlog", "memory card backlog", "cards._run"),
        Transition(ANY, "blocked", "memory card block", "cards._run"),
        Transition(ANY, "dropped", "memory card drop", "cards._run"),
        Transition(ANY, "done", "memory card done", "cards.run_done"),
        Transition("doing", "done", "its helper ended with proof", "cards._done"),
        Transition(ANY, "done", "an open story card matches the code", "docs_stop.close_cards"),
    ),
)
LIFECYCLES = (FACT_LIFECYCLE, CARD_LIFECYCLE)

COMMAND_MODULES = frozenset(
    {
        "init",
        "migrate",
        "migrate_refs",
        "presets",
        "skills",
        "update",
        "instructions",
        "writing",
        "check",
        "hooks_cmd",
        "hookrun",
        "load",
        "reading",
        "tidy",
        "docs_cmd",
        "refresh",
        "autotidy",
        "followups",
        "board",
    }
)


def _module_stems(inv: ProjectInventory) -> list[str]:
    return sorted(
        {
            stem
            for item in inv.files
            if item.path.startswith("src/cairnkit/")
            and item.path.endswith(".py")
            and (stem := item.path.rsplit("/", 1)[-1][: -len(".py")]) not in SKIP_MODULES
        }
    )


def build_cairnkit_pages(root: Path, inv: ProjectInventory) -> list[Page]:
    root_id = "cairnkit"
    modules = _module_stems(inv)
    lifecycles = [page for lc in LIFECYCLES if (page := lifecycle_page(inv, lc, root_id))]
    links: dict[str, str] = {"MemorySession": "agent-session"}
    nodes = ["Person[You and agents]", "MemorySession[Memory session]"]
    edges = ["Person --> MemorySession"]
    for page in lifecycles:
        links[node_id(page.id)] = page.id
        nodes.append(f"{node_id(page.id)}[{page.title}]")
        edges.append(f"MemorySession --> {node_id(page.id)}")
    sources = ["README.md"]
    if (root / "pyproject.toml").is_file():
        sources.append("pyproject.toml")
    if modules:
        links["Package"] = "architecture"
        nodes.insert(1, "Package[cairnkit package]")
        edges.insert(0, "Person --> Package")
        edges.insert(1, "Package --> MemorySession")
        sources.append("src/cairnkit/cli.py")

    map_lines = ["flowchart LR"]
    map_lines.extend(f"    {line}" for line in nodes)
    map_lines.extend(f"    {line}" for line in edges)
    if inv.layout_entries:
        map_lines.append("    subgraph Layout[Top-level layout]")
        for entry in inv.layout_entries:
            map_lines.append(f"        {node_id(entry)}[{entry}]")
        map_lines.append("    end")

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
    pages = [
        Page(
            state_path="README.md",
            id=root_id,
            title=inv.project_name,
            kind="system",
            status="implemented",
            summary=inv.summary,
            parent=None,
            sources=tuple(dict.fromkeys(sources)),
            diagram_links=links,
            body=root_body,
            source_revision=inv.revision,
        ),
        Page(
            state_path="agent-session.md",
            id="agent-session",
            title="Agent session",
            kind="flow",
            status="implemented",
            summary="How an agent session loads facts, works, and stops.",
            parent=root_id,
            sources=("src/cairnkit/hookrun.py", "src/cairnkit/load.py")
            if modules
            else ("memory-bank",),
            diagram_links={},
            body=(
                "# Agent session\n\n"
                "A session starts with a hook that loads standing facts, then the "
                "agent works against the checkout, then a stop hook can tidy.\n\n"
                "```mermaid\n"
                "flowchart TD\n"
                "    Start[Session start hook] --> Load[memory load]\n"
                "    Load --> Work[Agent work in the checkout]\n"
                "    Work --> Add[memory add or change]\n"
                "    Work --> Search[memory search]\n"
                "    Add --> Stop[Session stop hook]\n"
                "    Search --> Stop\n"
                "```\n"
            ),
        ),
    ]
    pages += lifecycles

    if modules:
        commands = [m for m in modules if m in COMMAND_MODULES]
        library = [m for m in modules if m not in COMMAND_MODULES and m != "cli"]
        arch_lines = ["flowchart TB", "    CLI[cli] --> Commands[command modules]"]
        if library:
            arch_lines.append("    CLI --> Library[library modules]")
        for mod in commands:
            arch_lines.append(f"    Commands --> {node_id(mod)}[{mod}]")
        for mod in library:
            arch_lines.append(f"    Library --> {node_id(mod)}[{mod}]")
        if "memory" in modules and "store" in modules:
            arch_lines.append("    memory --> store")
        if "load" in modules and "memory" in modules:
            arch_lines.append("    load --> memory")
        arch_body = (
            "# Package architecture\n\n"
            "The `memory` / `cairnkit` CLI dispatches into command modules. "
            "Shared helpers sit under library modules. "
            "Facts live outside the repo and are linked in as `memory-bank`.\n\n"
            "```mermaid\n" + "\n".join(arch_lines) + "\n```\n"
        )
        pages.append(
            Page(
                state_path="architecture.md",
                id="architecture",
                title="Package architecture",
                kind="service",
                status="implemented",
                summary="CLI entry points and the main cairnkit modules.",
                parent=root_id,
                sources=tuple(f"src/cairnkit/{m}.py" for m in modules),
                diagram_links={},
                body=arch_body,
            )
        )
    return pages
