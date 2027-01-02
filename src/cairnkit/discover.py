"""The look-up line of the load, the short rules of a session start, and the capture guide."""

from __future__ import annotations

DISCOVER = (
    "Look up: `memory search WORDS`, then `memory show ID`. All of it: `memory instructions`."
)

ADD_LINE = (
    '`memory add "TEXT" --basis told` for what the owner said, else `--basis seen`. '
    "Nothing worth saving? Say so and finish."
)

# Each block prints this. The 157 words before this guide were 43 percent of all hook words.
# `--supersedes ID` is in RULES_SHORT, which each session reads at its start.
CAPTURE_GUIDE = (
    "Ask: what would the next agent get wrong if this session ended now? Record each owner "
    "decision or approval, a promise or a limit, each review finding, work underway (purpose "
    "and next step), and a failure and its fix. Include the reason and the files. A commit, "
    "a branch or the diff is no fact. If a note builds on another, include the earlier "
    f"note's ID.\n{ADD_LINE}"
)

RULES_SHORT = """\
Memory rules: save a decision, trap or lesson with `memory add "TEXT"`
(`--basis told` if the owner said it). `--short` is for a branch's state and ends with it.
Save what stays true separately. Replace one with `--supersedes ID`; end one with
`memory change ID --status expired|wrong`, or `--status promoted --held-by FILE` when a
tracked file holds it. Never store secrets or edit memory files."""
