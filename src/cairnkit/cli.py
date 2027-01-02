"""cairnkit (short name: memory): a private, dated memory for any project, kept outside
the repo."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from cairnkit.clock import parse_time
from cairnkit.schema import BASES, KINDS, STATUSES

# The agent tools the hook command knows. Kept here so building the parser imports no adapter.
AGENTS = ("claude", "codex", "cursor", "generic", "opencode", "pi", "grok", "antigravity")

# Keep discoverability copy in --help without importing cairnkit.discover at parse time.
_DISCOVER_EPILOG = (
    "Look up: `memory search WORDS`. Read one: `memory show ID`. "
    "Pin for every session: `--pinned`. Link: `memory change ID --link related:OTHER`. "
    "Clean up: `memory tidy`."
)


def _time(value: str) -> str:
    try:
        parse_time(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"{value!r} is not an ISO 8601 date or date-time") from exc
    return value


class _Version(argparse.Action):
    """Print the version. It imports the install code only when someone asks."""

    def __init__(self, option_strings, dest, **kwargs):
        text = "show the version; a dev build also names its channel and commit"
        super().__init__(option_strings, dest, nargs=0, help=text, **kwargs)

    def __call__(self, parser, namespace, values, option_string=None):
        from cairnkit.install_source import version_text

        print(f"{parser.prog} {version_text()}")
        parser.exit()


def build_parser() -> argparse.ArgumentParser:
    # Two commands run this: cairnkit, and its short name memory.
    prog = "cairnkit" if Path(sys.argv[0]).name == "cairnkit" else "memory"
    parser = argparse.ArgumentParser(prog=prog, description=__doc__, epilog=_DISCOVER_EPILOG)
    parser.add_argument("--version", action=_Version)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--path", help="memory folder (else MEMORY_DIR, .memory-path, default)")
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    p = sub.add_parser(
        "init", parents=[common], help="make the memory folder and link it into each checkout"
    )
    p.add_argument("--dry-run", action="store_true", help="show the steps; change nothing")
    p.add_argument(
        "--no-hooks", action="store_true", help="do not connect the agent tools and git hooks"
    )
    p.add_argument(
        "--no-skills", action="store_true", help="skip user-level pstack and Scrum setup"
    )
    p.add_argument("--verbose", action="store_true", help="print each step")
    p.add_argument(
        "--refresh",
        action="store_true",
        help="rewrite the rules block and hooks that memory wrote here, in place",
    )
    p.add_argument(
        "--write-instructions",
        nargs="?",
        const="local",
        choices=("local", "shared"),
        help="add the agent rules block to CLAUDE.local.md (ignored by git), plus untracked "
        "harness copies. It changes no tracked file. "
        "shared is refused",
    )
    p.add_argument(
        "--instructions-file",
        help="untracked file for --write-instructions, relative to the checkout",
    )

    p.add_argument(
        "--preset",
        action="append",
        metavar="NAME",
        help="add the rules of a preset: commits, basic, dev or none (the default); "
        "repeat to stack presets",
    )
    p.add_argument(
        "--no-default-rules", action="store_true", help="add no rule facts (same as --preset none)"
    )

    p = sub.add_parser(
        "migrate",
        parents=[common],
        help="fold a prose memory folder (memory-bank) into the memory",
        description="Move an old prose memory folder out of the repo (to <repo>.memory-old, "
        "never deleted), run `memory init`, copy the old files into notes/, and write a "
        "worklist of candidate facts (proposals/migrate-candidates.jsonl). It writes no "
        "fact and calls no model. Without --yes it shows the plan and changes nothing: run "
        "`memory migrate`, read the plan, then run `memory migrate --yes`. "
        "It edits no project doc. Lines that name the old layout, and what needs "
        "judgment, go to proposals/migrate-followups.md, a task for an agent. A rerun "
        "finishes a run that stopped. After that it reads the task again, and removes it "
        "when nothing is left.",
    )
    p.add_argument(
        "--from",
        dest="from_dir",
        default="memory-bank",
        metavar="DIR",
        help="the old folder, inside the project (default: memory-bank)",
    )
    p.add_argument(
        "--yes",
        action="store_true",
        help="do it. Without --yes, migrate only shows the plan and changes nothing",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="show the plan (the default; kept for compatibility). Refused with --yes",
    )
    p.add_argument(
        "--preset",
        action="append",
        metavar="NAME",
        help="rules to add, as for `memory init`: commits, basic, dev or none (the default)",
    )
    p.add_argument("--no-default-rules", action="store_true", help="same as --preset none")
    p.add_argument(
        "--untrack",
        action="store_true",
        help="when git tracks the old folder, remove it from the index (never commits)",
    )

    p = sub.add_parser("preset", help="list, show or add rule presets")
    preset_sub = p.add_subparsers(dest="preset_command", metavar="ACTION", required=True)
    preset_sub.add_parser("list", help="list the presets")
    h = preset_sub.add_parser("show", help="print the rules of a preset")
    h.add_argument("name")
    h.add_argument(
        "--detect", action="store_true", help="say which rules init would add in this project"
    )
    h = preset_sub.add_parser(
        "add", parents=[common], help="add the missing rules of presets to this memory"
    )
    h.add_argument("names", nargs="*", metavar="NAME")
    h.add_argument(
        "--file",
        action="append",
        default=[],
        metavar="PATH",
        help="add the rules of a preset file that the project owns (same format); "
        "repeat for more files",
    )
    h.add_argument("--dry-run", action="store_true", help="show the rules; change nothing")

    p = sub.add_parser("skills", help="check pstack or install skills for your agent tools")
    skills_sub = p.add_subparsers(dest="skills_command", metavar="ACTION", required=True)
    skills_sub.add_parser("status", help="say which tools have pstack, and which version")
    h = skills_sub.add_parser(
        "install", help="install pstack or scrum at user level (plan without --yes)"
    )
    h.add_argument("name", choices=("pstack", "scrum"))
    h.add_argument(
        "--tool",
        choices=("claude", "codex", "cursor", "opencode", "pi", "grok", "antigravity", "all"),
        help="add or update one tool, or all that are found (default: all detected "
        "tools for scrum, existing installs for pstack)",
    )
    h.add_argument(
        "--adopt",
        "--all",
        dest="adopt",
        action="store_true",
        help="replace same-named skill folders so every pstack skill is installed",
    )
    h.add_argument("--yes", action="store_true", help="do it; without this, only show the plan")

    p = sub.add_parser("update", help="install the newest memory from its source")
    p.add_argument("--skills", action="store_true", help="also update existing pstack installs")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="only say if an update exists")
    mode.add_argument("--dry-run", action="store_true", help="check, then list the steps")
    p.add_argument("--source", metavar="PATH|URL", help="the folder or git URL to install from")
    p.add_argument(
        "--channel",
        choices=("stable", "dev"),
        help="stable: the highest release tag. dev: the newest commit of the dev branch",
    )
    p.add_argument("--plain", action="store_true", help="plain step lines, no cairn and no pause")

    sub.add_parser(
        "status", parents=[common], help="say the version, the source, and what needs an update"
    )

    p = sub.add_parser("instructions", help="print or write the rules block for agents")
    p.add_argument(
        "--write-instructions",
        nargs="?",
        const="local",
        choices=("local", "shared"),
        help="write the block to CLAUDE.local.md (ignored) and untracked harness copies; "
        "It changes no tracked file. shared is refused",
    )
    p.add_argument(
        "--instructions-file",
        help="untracked file to write, relative to the checkout",
    )

    p = sub.add_parser("add", parents=[common], help="write a new fact")
    p.add_argument("text", help="the fact, up to 2000 characters (a rule: 400)")
    p.add_argument(
        "--summary",
        help="optional load line, up to 200 characters. A longer fact without it is clipped",
    )
    p.add_argument(
        "--about",
        metavar="TOPIC",
        help="with --basis told: what the owner's words are about, in at most 8 words, when they "
        "do not say it. It shows after them as your topic. Not for a rule",
    )
    p.add_argument("--kind", choices=KINDS, default="fact")
    p.add_argument(
        "--area",
        help="one area of the work, for example deploy or a module (default: general)",
    )
    p.add_argument(
        "--basis",
        choices=BASES,
        help="seen (you observed it), told (a person said it) or guess (default: guess)",
    )
    p.add_argument(
        "--source",
        help="commit:<hash>, file:<path>, pr:<n>, person:<role> (default: session:<today>)",
    )
    p.add_argument("--tag", action="append", help="a search word (repeat for more)")
    p.add_argument(
        "--files",
        nargs="+",
        action="extend",
        metavar="PATH",
        help="repo paths the fact is about, kept beside the text and outside its limit",
    )
    p.add_argument("--happened-at", type=_time, help="when it became true (default: today)")
    p.add_argument("--link", action="append", help="<rel>:<id>, rel related|depends_on|...")
    p.add_argument("--pinned", action="store_true", help="show this fact on every load")
    p.add_argument(
        "--enforced-by", metavar="TYPE:VALUE", help="rules only: the check that fails, e.g. ci:lint"
    )
    p.add_argument("--supersedes", metavar="ID", help="this fact replaces ID")
    p.add_argument("--reason", help="why ID is replaced (with --supersedes)")
    p.add_argument(
        "--short",
        action="store_true",
        help="short-term working note. It ends when its branch is merged, or when you end it",
    )
    p.add_argument("--expires", type=_time, help="end date of a short-term fact")
    p.add_argument(
        "--until-merged",
        nargs="?",
        const="",
        metavar="BRANCH",
        help="short-term until BRANCH (default: this branch) is merged",
    )

    p = sub.add_parser(
        "change", parents=[common], help="change the status or links of one or more facts"
    )
    p.add_argument("ids", nargs="+", metavar="ID", help="one or more facts; all change, or none")
    p.add_argument("--status", choices=STATUSES)
    p.add_argument("--reason", help="why (required with --status)")
    p.add_argument("--superseded-by", metavar="ID")
    p.add_argument("--held-by", metavar="PATH", help="tracked file that now holds the fact")
    p.add_argument("--link", action="append", help="<rel>:<id> to add")
    p.add_argument("--unlink", action="append", help="<rel>:<id> to remove")
    group = p.add_mutually_exclusive_group()
    group.add_argument("--enforced-by", metavar="TYPE:VALUE", help="rules only: the check")
    group.add_argument("--no-enforced-by", action="store_true", help="the rule is advisory again")

    for name, text in (("keep", "make a short-term fact long-term"), ("promote", None)):
        # `promote` is the old name of `keep`. It has no help line, so it stays hidden.
        p = sub.add_parser(name, parents=[common], **({"help": text} if text else {}))
        p.add_argument("id")
        p.add_argument("--reason")

    p = sub.add_parser("purge", parents=[common], help="remove a fact for good (secrets only)")
    p.add_argument("id")
    p.add_argument("--reason", required=True, help="for example: secret")
    p.add_argument("--yes", action="store_true", help="confirm; there is no undo")

    sub.add_parser(
        "repair",
        parents=[common],
        help="settle bad lines and a bad config that `memory check` names; deletes no fact",
    )

    p = sub.add_parser("check", parents=[common], help="check facts, links and secrets")
    p.add_argument("--strict", action="store_true", help="warnings are errors too")
    p.add_argument("--advisory", action="store_true", help="also list rules that no check enforces")

    p = sub.add_parser("hooks", help="connect memory to agent tools and git")
    hooks_sub = p.add_subparsers(dest="hooks_command", metavar="ACTION", required=True)
    h = hooks_sub.add_parser("install", parents=[common], help="install the hooks")
    h.add_argument("--agent", default="auto", choices=("auto", *AGENTS))
    h.add_argument("--dry-run", action="store_true")
    h.add_argument(
        "--no-git-hook",
        action="store_true",
        help="skip the git pre-commit, post-checkout, pre-push and post-merge hooks",
    )
    h.add_argument(
        "--commit-msg-guard",
        nargs="?",
        const="local",
        choices=("local",),
        help="install a commit-msg hook that rejects AI attribution lines (.git/hooks). "
        "It installs by itself when the memory holds a rule against them",
    )
    h = hooks_sub.add_parser("uninstall", parents=[common], help="remove the hooks")
    h.add_argument("--dry-run", action="store_true")

    # Called by the installed hooks. Not for people.
    p = sub.add_parser("hook", parents=[common])
    p.add_argument(
        "event",
        choices=(
            "session-start",
            "stop",
            "pre-commit",
            "post-checkout",
            "pre-push",
            "pre-push-note",
            "post-merge",
            "post-commit",
            "before-shell",
            "after-shell",
            "post-tool",
            "pre-invocation",
            "prompt",
            "pre-compact",
            "subagent-start",
            "helper-call",
            "subagent-stop",
        ),
    )
    p.add_argument("--agent", default="generic", choices=AGENTS)

    p = sub.add_parser("mcp", help="serve read-only project memory over MCP on stdio")
    p.add_argument("--project", required=True, type=Path, help="absolute path to the project root")

    p = sub.add_parser("load", parents=[common], help="print the facts for this session")
    p.add_argument("--area", help="only this area (and pinned facts)")
    p.add_argument("--budget", type=int, default=600, help="word budget; 0 for no limit")
    p.add_argument(
        "--explain", action="store_true", help="also print the rank of each fact and why"
    )

    p = sub.add_parser(
        "board",
        parents=[common],
        help="show what the agent and its helpers work on, what waits and what is left",
        description="Print the work in groups: In progress, Blocked, Next, Backlog, and Done "
        "with work left. It reads the helper records, the sessions at work, the checkouts with "
        "changes, git, and the head of notes/status.md. It writes no file. A git that does not "
        "answer in time gives an unknown line.",
    )
    p.add_argument(
        "--agent",
        metavar="WHO",
        help="only the rows of one holder: lead (a session), a helper id or its start, "
        "or a helper type",
    )
    p.add_argument("--session", metavar="ID", help="only the rows of one agent session")
    p.add_argument("--here", action="store_true", help="only the rows of this checkout")
    p.add_argument(
        "--all", action="store_true", help="also list the backlog and every done or dropped card"
    )
    p.add_argument("--json", action="store_true", help="print JSON, for a script")

    p = sub.add_parser(
        "card",
        help="list the board, add a card or move one",
        description="A card is one piece of work on the board: backlog, next, doing, blocked, "
        "done or dropped. A move adds a line to its history, and no card is deleted. ID is the "
        "short id (c-a3f0b1), the full id, or a unique start of either. Each change prints one "
        "line.",
    )
    card_sub = p.add_subparsers(dest="card_command", metavar="ACTION", required=True)
    card_sub.add_parser("list", parents=[common], help="show the default board")
    h = card_sub.add_parser("add", parents=[common], help="write a new card (default: in next)")
    h.add_argument("title", help="what the work is; at most 12 words are kept")
    where = h.add_mutually_exclusive_group()
    where.add_argument("--next", action="store_true", help="put it last in next (the default)")
    where.add_argument("--backlog", action="store_true", help="put it in the backlog")
    where.add_argument("--start", action="store_true", help="doing now, held by you and here")
    h.add_argument("--fact", action="append", metavar="ID", help="link a fact (repeat for more)")
    h.add_argument("--why", help="a note for the history line")
    for action, text in (
        ("start", "doing now, held by you and this checkout"),
        ("next", "first in next, and free"),
        ("backlog", "back to the backlog, and free"),
        ("show", "print one card and its history"),
    ):
        h = card_sub.add_parser(action, parents=[common], help=text)
        h.add_argument("id", metavar="ID")
        if action != "show":
            h.add_argument("--why", help="a note for the history line")
    h = card_sub.add_parser("block", parents=[common], help="the card waits for something")
    h.add_argument("id", metavar="ID")
    h.add_argument(
        "--on",
        nargs="+",
        required=True,
        metavar="WHAT",
        help="owner, other, card ID, helper ID, or check CMD",
    )
    h.add_argument("--why", required=True, help="what it waits for, such as the question")
    h = card_sub.add_parser("done", parents=[common], help="the work is done")
    h.add_argument("id", metavar="ID")
    h.add_argument("--fact", action="append", metavar="ID", help="a fact that records the result")
    h.add_argument("--why", help="a note for the history line")
    h = card_sub.add_parser("drop", parents=[common], help="the work will not be done")
    h.add_argument("id", metavar="ID")
    h.add_argument("--why", required=True, help="why not")

    p = sub.add_parser("show", parents=[common], help="print one fact and its history")
    p.add_argument("id")

    p = sub.add_parser("tidy", parents=[common], help="list clean-up changes that need a decision")
    p.add_argument("--apply", nargs="+", metavar="ID", help="write the approved proposals")
    p.add_argument(
        "--auto",
        action="store_true",
        help="retire the clear mechanical cases now (repeats of the same text, ended short-term "
        "facts, short-term facts whose source file is gone), log each one, delete nothing. "
        "The session-start hook does this too, "
        "and so do the personal pre-push and post-merge git hooks",
    )
    p.add_argument("--dry-run", action="store_true", help="with --auto: show, change nothing")
    p.add_argument(
        "--release",
        action="store_true",
        help="after a review of undone retires: start a new window for the auto mode",
    )

    p = sub.add_parser("search", parents=[common], help="find facts, then note lines, by words")
    p.add_argument(
        "query",
        nargs="+",
        help="words or a question; a fact with any of the words is found (--strict: all). "
        "With no whole-word match, a word of 4+ letters may start a longer one "
        "(deploy finds deployment)",
    )
    p.add_argument("--all", action="store_true", help="also non-active facts, with reasons")
    p.add_argument(
        "--strict",
        action="store_true",
        help="the old match: every word must appear, as a substring, no ranking by rarity",
    )
    p.add_argument(
        "--limit",
        type=int,
        help="print this many facts, each one whole (without it: 20 facts, and a long one "
        "far below the best score shows the part that fits best, marked `cut`)",
    )

    p = sub.add_parser(
        "export",
        parents=[common],
        help="print this project's facts as dated lines, to paste into another assistant",
        description="Print the active facts as `[YYYY-MM-DD] - text` lines under headings. "
        "This is no backup: an import of it loses pins, links, areas and tags, and a branch note "
        "comes back as a fact that does not end. For a backup, copy the memory folder.",
    )
    p.add_argument(
        "--output",
        metavar="PATH",
        help="write to PATH (mode 600); a path that git does not ignore is refused",
    )
    p.add_argument("--force", action="store_true", help="with --output: replace a file")
    p.add_argument("--all", action="store_true", help="also ended facts, with their status")

    p = sub.add_parser(
        "import",
        parents=[common],
        help="add facts from an export, another assistant's answer, or Claude Code's notes",
        description="Read dated lines under headings (an export, or an answer to "
        "`memory import --prompt`), Claude Code memory notes, or the rule-like list items of an "
        "AGENTS.md or CLAUDE.md. Personal entries, secrets and text this memory has are skipped. "
        "Each fact gets basis seen; a rule loads as data until the owner states it with "
        "`memory add --basis told`. Without --yes it shows the plan and changes nothing.",
    )
    p.add_argument("file", nargs="?", metavar="FILE|-", help="a file or folder; - reads stdin")
    p.add_argument(
        "--prompt", action="store_true", help="print the prompt to paste into another assistant"
    )
    p.add_argument(
        "--native", action="store_true", help="read Claude Code's own memory of this project"
    )
    p.add_argument("--yes", action="store_true", help="write the facts; without it, only plan")

    p = sub.add_parser(
        "docs",
        parents=[common],
        help="write a Nessa Docs atlas (docs/state) for this project",
    )
    p.add_argument("--dry-run", action="store_true", help="show the pages; write nothing")
    p.add_argument(
        "--force",
        action="store_true",
        help="rewrite the atlas pages in docs/state; other Markdown there stays",
    )
    p.add_argument(
        "--check",
        action="store_true",
        help=(
            "compare docs/state with a fresh atlas and write nothing. The atlas maps the tracked "
            "files and the untracked files that git does not ignore, so a global ignore of one "
            "machine can change it: run it in CI on a clean checkout"
        ),
    )
    p.add_argument(
        "--open",
        action="store_true",
        help="build <memory>/docs/view.html with the stories and the structure, and open it",
    )
    # A subcommand's own --path must not reset one given before it.
    story_common = argparse.ArgumentParser(add_help=False)
    story_common.add_argument("--path", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    docs_sub = p.add_subparsers(dest="docs_command", metavar="story|save|forget")
    s = docs_sub.add_parser(
        "story",
        parents=[story_common],
        help="list the subjects and their stories, or print one subject's shape and a brief",
        description="With no NAME, list each saved story with its freshness (Current, Moved, "
        "Gap, Gone) and the subjects worth a story. With NAME, print the subject's shape with "
        "file:line, the story file now, what changed in the shape since it was saved, and a "
        "brief for the agent. Stories live in the memory folder, never in the repo.",
    )
    s.add_argument("name", nargs="?", metavar="NAME", help="a story name or a subject id")
    s.add_argument("--subject", metavar="ID", help="the subject of a story with another name")
    s.add_argument(
        "--kind",
        choices=("process",),
        help="process, for a story whose sources are files",
    )
    s.add_argument("--all", action="store_true", help="list every subject, not only the ranked")
    s = docs_sub.add_parser(
        "save",
        parents=[story_common],
        help="check a story against the shape and record its fingerprint",
        description="Check <memory>/docs/stories/NAME.md: the Nessa front matter, one Mermaid "
        "block, a `card=` on its fence that Nessa knows and that fits the chart, the "
        "diagramDetails targets, no long dash, and that each write site, outcome, schedule and "
        "state of the subject is cited in a `Code:` line or listed under `Not shown` with a "
        "reason. It notes, and does not refuse, a class that is no state role and no classDef: "
        "Nessa gives it no color. On success, record the fingerprint, commit, agent and time in "
        "<memory>/docs/index.json, which only the tool writes.",
    )
    s.add_argument("name", metavar="NAME", help="the story name")
    s.add_argument("--subject", metavar="ID", help="the subject, the first time a name is saved")
    s = docs_sub.add_parser(
        "forget",
        parents=[story_common],
        help="drop the saved record of one story; the story file stays",
        description="Remove the record of NAME from <memory>/docs/index.json, such as after "
        "the story file was deleted or renamed. The story file, if any, stays.",
    )
    s.add_argument("name", metavar="NAME", help="the story name")
    return parser


def _open(project, args):
    from cairnkit.memory import Memory

    return Memory.open(project, getattr(args, "path", None))


def run(args) -> int:
    # Imported here, not at the top: building the parser (--help, --version) needs none of this.
    from cairnkit import adapters, autotidy, followups, hooks_cmd
    from cairnkit import presets as presets_module
    from cairnkit import skills as skills_module
    from cairnkit.autotidy import run_auto
    from cairnkit.check import run_check
    from cairnkit.docs_cmd import run_docs, run_docs_check
    from cairnkit.hookrun import run_hook
    from cairnkit.hooks_cmd import run_install, run_uninstall
    from cairnkit.init import run_init
    from cairnkit.instructions import block as instructions_block
    from cairnkit.instructions import write_instructions
    from cairnkit.load import run_load
    from cairnkit.memory import MemoryMissing
    from cairnkit.migrate import needs_migration, run_migrate
    from cairnkit.paths import copy_line_once, find_project, resolve_memory_dir
    from cairnkit.reading import run_search, run_show
    from cairnkit.refresh import run_refresh
    from cairnkit.repair import run_repair
    from cairnkit.tidy import run_tidy
    from cairnkit.update import run_status, run_update
    from cairnkit.writing import (
        Refused,
        add_fact,
        change_fact,
        fail,
        keep_fact,
        purge_fact,
        purge_leftovers,
    )

    if args.command == "update":
        code = run_update(args.source, args.check, args.dry_run, args.channel, plain=args.plain)
        if code or not args.skills:
            return code
        return skills_module.run_install(None, not (args.check or args.dry_run))
    if args.command == "mcp":
        from cairnkit.mcp_server import run_mcp

        return run_mcp(args.project)
    project = find_project()
    if args.command == "docs":
        flags = [args.check, args.dry_run, args.force, args.open]
        if args.docs_command and any(flags):
            return fail(f"`memory docs {args.docs_command}` takes no atlas flag")
        if args.docs_command == "story":
            from cairnkit.docs_story import run_story

            return run_story(project, args.path, args.name, args.subject, args.all, args.kind)
        if args.docs_command == "save":
            from cairnkit.docs_story import run_save

            return run_save(project, args.path, args.name, args.subject)
        if args.docs_command == "forget":
            from cairnkit.docs_story import run_forget

            return run_forget(project, args.path, args.name)
        if args.open:
            if any(flags[:3]):
                return fail("--open cannot be combined with --check, --dry-run or --force")
            from cairnkit.docs_view import run_open

            return run_open(project, args.path)
        if args.check and (args.dry_run or args.force):
            return fail("--check cannot be combined with --dry-run or --force")
        if args.check:
            return run_docs_check(project)
        return run_docs(project, args.dry_run, args.force)
    if args.command == "instructions":
        if args.write_instructions:
            return write_instructions(
                project, args.write_instructions, args.instructions_file, dry_run=False
            )
        print(instructions_block(), end="")
        return 0
    if args.command == "skills":
        if args.skills_command == "status":
            return skills_module.run_status()
        if args.name == "scrum":
            from cairnkit.scrum import run_scrum

            if args.adopt:
                return fail("--adopt and --all apply only to pstack")
            return run_scrum(args.tool, args.yes)
        return skills_module.run_install(args.tool, args.yes, adopt=args.adopt)
    if args.command == "preset":
        if args.preset_command == "list":
            return presets_module.run_list()
        if args.preset_command == "show":
            return presets_module.run_show(args.name, project if args.detect else None)
        code = presets_module.run_add(project, args.path, args.names, args.dry_run, args.file)
        if code == 0 and not args.dry_run and hooks_cmd.githook_connected(project):
            hooks_cmd.sync_guard_only(project, args.path)
        return code
    if args.command == "init" and args.refresh:
        return run_refresh(project, args.path, args.dry_run)
    if args.command in ("init", "migrate"):
        chosen = args.preset
        if args.no_default_rules:
            chosen = [*(chosen or []), presets_module.NONE]
        try:
            presets_module.check_names(chosen or [])
        except presets_module.UnknownPreset as exc:
            print(f"error: {exc}\nNothing changed.", file=sys.stderr)
            return 1
        if args.command == "migrate":
            if args.dry_run and args.yes:
                print(
                    "error: --dry-run and --yes contradict each other. "
                    "Use one. Without --yes, migrate only shows the plan.\nNothing changed.",
                    file=sys.stderr,
                )
                return 1
            return run_migrate(
                project,
                args.path,
                args.from_dir,
                not args.yes,
                chosen,
                args.untrack,
            )
        if needs_migration(project):
            code = run_migrate(
                project, args.path, "memory-bank", args.dry_run, chosen, initializing=True
            )
        else:
            code = run_init(project, args.path, args.dry_run, chosen, verbose=args.verbose)
        hooks = hooks_cmd.INSTALL_ON_INIT and not args.no_hooks
        if code == 0 and hooks:
            code = run_install(
                project,
                "auto",
                args.dry_run,
                True,
                None,
                args.path,
                quiet=not args.verbose and not args.dry_run,
                initializing=True,
                last=not args.write_instructions,
            )
        if code == 0 and args.write_instructions:
            code = write_instructions(
                project, args.write_instructions, args.instructions_file, args.dry_run, hooks
            )
        if code == 0 and not args.no_skills:
            memdir, _ = resolve_memory_dir(project, args.path)
            skills_module.setup_on_init(memdir, args.dry_run)
        if code == 0 and not args.dry_run and (hint := adapters.command_hint(setup=True)):
            print(hint)
        return code
    if args.command == "status":
        return run_status(project, args.path)
    if args.command == "check":
        return run_check(project, args.path, args.strict, args.advisory)
    if args.command == "hooks":
        if args.hooks_command == "install":
            return run_install(
                project,
                args.agent,
                args.dry_run,
                not args.no_git_hook,
                args.commit_msg_guard,
                args.path,
            )
        return run_uninstall(project, args.dry_run)
    if args.command == "hook":
        return run_hook(project, args.path, args.event, args.agent)
    if args.command == "load":
        return run_load(project, args.path, args.area, max(args.budget, 0), args.explain)
    if args.command == "import" and args.prompt:
        from cairnkit.transfer import prompt_text

        print(prompt_text(project.main_root.name), end="")
        return 0
    if args.command == "import" and not (args.file or args.native):
        return fail("name a FILE, - for stdin, or --native; --prompt prints the prompt")
    try:
        memory = _open(project, args)
        if args.command in ("export", "import"):
            from cairnkit import transfer

            if args.command == "export":
                if args.force and not args.output:
                    return fail("--force goes with --output")
                return transfer.run_export(memory, args.output, args.all, args.force)
            return transfer.run_import(memory, args.file, args.native, args.yes)
        if args.command == "add":
            new = add_fact(memory, args)
            line = copy_line_once(project, memory.dir)
            if line:
                print(line, file=sys.stderr)
            if new and args.kind == "rule" and hooks_cmd.githook_connected(project):
                hooks_cmd.sync_guard_only(project, args.path)
        elif args.command == "change":
            change_fact(memory, args)
        elif args.command in ("keep", "promote"):
            keep_fact(memory, args.id, args.reason)
            print(f"kept {args.id} as long-term")
        elif args.command == "purge":
            dropped = purge_fact(memory, args.id, args.reason, args.yes)
            print(f"purged {args.id}: removed {dropped} line(s), wrote a tombstone")
            for note in purge_leftovers(memory, args.id):
                print(note)
        elif args.command == "repair":
            return run_repair(memory)
        elif args.command == "show":
            return run_show(memory, args.id)
        elif args.command == "board":
            from cairnkit.board import run_board

            if args.agent is not None and not args.agent.strip():
                return fail(
                    "--agent needs a value: lead, a tool name, a helper id or its start, or a type"
                )
            if args.session is not None and not args.session.strip():
                return fail("--session needs a session id")
            return run_board(memory, args.agent, args.here, args.all, args.json, args.session)
        elif args.command == "card":
            from cairnkit.cards import run_card

            return run_card(memory, args)
        elif args.command == "tidy":
            if args.dry_run and not args.auto:
                return fail("--dry-run goes with --auto")
            if args.auto and args.apply:
                return fail("--auto and --apply do not go together")
            if args.release:
                autotidy.release(memory)
                followups.refresh(memory)
                print("released: the auto mode counts a new window of 3 sessions and 7 days")
                return 0
            if args.auto:
                return run_auto(memory, args.dry_run)
            return run_tidy(memory, args.apply)
        elif args.command == "search":
            return run_search(memory, " ".join(args.query), args.all, args.limit, args.strict)
    except (MemoryMissing, Refused) as exc:
        return fail(str(exc), getattr(exc, "keep_lines", False))
    return 0


def _not_text(args: argparse.Namespace) -> str | None:
    """The first argument that is not valid UTF-8. A path may hold any bytes."""
    for key, value in vars(args).items():
        for item in value if isinstance(value, list) else [value]:
            if key != "path" and isinstance(item, str):
                try:
                    item.encode("utf-8")
                except UnicodeEncodeError:
                    return key
    return None


def _quiet_stdout() -> None:
    """The reader of stdout is gone. Without this, Python fails its last flush with exit 120."""
    os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())


def main(argv: list[str] | None = None) -> int:
    from cairnkit import deadline
    from cairnkit.paths import shared_branches

    deadline.new_command()
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "card" and args.card_command == "list":
        path = args.path
        args = parser.parse_args(["board"])
        args.path = path
    if args.command is None:
        parser.print_help()
        return 0
    from cairnkit.store import LockBusy

    # A load and a hook never block a session, whatever went wrong.
    never_blocks = args.command in ("load", "hook")
    bad = None if never_blocks else _not_text(args)
    if bad:
        print(f"error: {bad} is not valid UTF-8. Nothing was written.", file=sys.stderr)
        return 1
    # The budget starts before the first git call, because a slow git is what it must outlast.
    name = args.event if args.command == "hook" else args.command
    try:
        with deadline.within(deadline.COMMAND_BUDGET.get(name)), shared_branches():
            code = run(args)
    except LockBusy as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except BrokenPipeError:
        _quiet_stdout()
        return 0 if never_blocks else 141  # as a process that SIGPIPE ended
    except OSError as exc:
        if never_blocks:
            print(f"memory: not loaded: {exc}")
            return 0
        print(f"error: {exc}", file=sys.stderr)
        return 1
    try:
        sys.stdout.flush()
    except BrokenPipeError:
        _quiet_stdout()
    return code


if __name__ == "__main__":
    sys.exit(main())
