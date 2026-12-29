"""Untracked files that load the rules block for harnesses that skip CLAUDE.local.md.

Each path is kept out of git with `.git/info/exclude`. Codex gets the rules from its
SessionStart hook, so the tool writes nothing to its tracked `AGENTS.md`. OpenCode has no
native project-local rules file that loads without a tracked config or a plugin. That gap
is documented, not papered over with a tracked write.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Target:
    """One local file a harness reads, relative to the checkout root."""

    rel: str
    harness: str
    prefix: str = ""


# Cursor loads .cursor/rules/*.mdc with alwaysApply frontmatter.
# Pi appends .pi/APPEND_SYSTEM.md after trust.
# Claude Code and Grok Build read CLAUDE.local.md (the primary local file).
# Codex: the SessionStart hook.
TARGETS = (
    Target(
        ".cursor/rules/cairnkit.mdc",
        "Cursor",
        prefix="---\nalwaysApply: true\n---\n\n",
    ),
    Target(".pi/APPEND_SYSTEM.md", "Pi"),
)


def rels() -> tuple[str, ...]:
    return tuple(t.rel for t in TARGETS)
