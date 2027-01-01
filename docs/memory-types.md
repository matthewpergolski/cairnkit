# Memory types

This page maps the common terms for agent memory onto what `memory` does.
The README has the short table. This page has the detail.

## Context and memory

- **Context** is the text the agent model reads now. Some people call it
  working memory. The agent tool owns it. `memory` does not.
- **Memory** is what stays after the session ends: the memory folder.
- Memory helps only when it goes into the context. `memory load` does that
  step. The session-start hook runs it. An agent with no hook gets the memory
  only when its instructions tell it to run `memory load`.

## Short-term and long-term

| Term | In `memory` | Loaded by `memory load`? | How it ends |
|---|---|---|---|
| Long-term | A fact with `scope: long`. This is the default. | Yes. Rules: first, up to 1000 words, and the load names any that it held back. Pinned facts: always. Other facts: the best ranks, within the word budget (default 600 words). Rules do not use the budget. `memory load --explain` prints each part of the rank. | A recorded event: a newer fact replaces it, or an agent ends it. Age ends nothing. A source file that is gone ends nothing: the load names the fact to the agent. |
| Short-term | A fact with `scope: short` (`memory add --short` or `--until-merged`). | Yes, for the current branch only, in a quarter of the budget. | It reads as `expired` when its branch reads as merged, or after `--expires DATE` when an agent set one. The read computes it. Auto-tidy also writes it as `expired`, with a log line. Auto-tidy also ends a note whose `file:` source is in no checkout. An agent can end a note at any time. `memory keep ID` makes it long-term. |
| Short-term prose | `branches/<branch>.md`. | The first 8 lines, on that branch only. | It does not end by itself. Delete or rewrite the file when the branch is done. |
| Current status | `notes/status.md`. | The first 8 lines, on every branch. | Rewrite it. Do not append. |
| Archive | Every fact and change in `facts/*.jsonl`. | No. Use `memory search WORDS --all` or `memory show ID`. | It does not end. Only `memory purge` removes a fact. |

`--short` in a git repo ends with the current branch. `--short --expires DATE` ends
on that date and has no branch. Outside git, or on a detached HEAD, `--short` alone
has no end. An agent ends that note. `--expires` without `--short` has no effect.

A branch reads as merged in these cases. A base is the default branch, `dev` or
`develop`, local or on `origin`. The default branch is `origin/HEAD`, else `main`,
else `master`.

- Its tip is in a base, and the reflog shows a commit of its own there.
- A merge of its tip into a base changes nothing, which shows a squash merge. This
  needs git 2.38 or later.
- One of the last 30 commits of a base on those files adds and removes the same lines
  as the whole branch, which shows a squash that the base changed later.
- It has only a remote copy, and a squash or a merge commit took the tip of that copy.
  Any other branch with only a remote copy is open work.
- The branch is in no ref, and its recorded tip is here and landed. If not, merged is
  unknown and the note stays.

The default branch itself never reads as merged. A repo with no default branch reads
no branch as merged.

A short-term fact with a branch shows on that branch. A short-term fact with no
branch shows to the writer that wrote it (the branch name, or `MEMORY_WRITER`).

## Episodic and semantic

- **Episodic memory** records an event and its result: "The deploy failed
  because the pool was full. A larger pool fixed it."
- **Semantic memory** is a fact that is true without the story: "The service
  uses Postgres."

The `kind` field holds this. Do not change the kinds. They are part of the
record format.

| Kind | Type | Meaning | Load order |
|---|---|---|---|
| `event` | episodic | Something that happened, and its result. `happened_at` is the date of the event. | By score |
| `lesson` | semantic | The reusable part of one or more events. Link it to the event with `--link caused_by:ID`. | By score |
| `rule` | semantic | What an agent must or must not do. Enforced or advisory (see below). | First, all of them |
| `decision` | semantic | A choice and its reason: a private decision record. A project ADR in the repo can hold it later (`promoted`). A promoted decision still loads, with a marker, until a landing branch holds its project ADR, for at most 90 days. See [Decision records](../README.md#decision-records). | By score |
| `trap` | semantic | Something that looks right and is wrong. | By score, with a small extra weight |
| `preference` | semantic | How the owner wants the work done. | By score, with a small extra weight |
| `fact` | semantic | Any other true statement. This is the default kind. | By score |

Every fact has `happened_at` (when it became true) and `learned_at` (when it
was written). For an event, `happened_at` is the date of the event. For a
semantic fact, it is the date the fact became true.

## How a fact gets its place in the load

`memory load` prints the rules, the pinned facts, the short-term facts for this
branch, and then the best-ranked long-term facts. A fact that does not fit stays
active and searchable.

Five places after the pinned facts do not go by the rank:

- They go to the facts that best match the words of the branch name, as `memory search` ranks
  them. The part before the first `/` does not count, because it names a person or a kind of work.
- The newest statements of a person take the places that are left. On a main line (the default
  branch, `dev` or `develop`), in a helper's branch, on a detached HEAD or with no match, they
  take all five.
- Up to two statements of a person from the last two days keep a place in each case.

A fact that does not fit in the word budget loses its place.

The rank is the sum of seven parts. `memory load --explain` prints each one, and why each fact
has its place.

| Part | Value | When |
|---|---|---|
| recency | 2.0, halved every 30 days since `learned_at` | Always. It only orders facts. It ends nothing. |
| kind | 1.0 | A trap or a preference. |
| area | 3.0 | The area or a tag matches a part of a file that the work changed. |
| mention | 1.5 | No area matches, and the text or the source names a changed file or folder. |
| trap | 2.0 | A trap with an area or a mention match. |
| branch | 2.0 for each word, at most 2 words | A word of the branch name matches a tag or the area. |
| use | 1.5, halved every 14 days since the last lookup | An agent looked up the fact on purpose. |

The work is the set of uncommitted changes and the files of the branch's own commits, the
newest 200. A commit is the branch's own when no main line holds it, here or on `origin`. So a
local `main` that nobody pulls adds no files. When that set is empty, the load has no signal. Then one third of the
budget keeps one place for each area. The oldest fact of the area holds the place,
so the newer facts of a busy area do not crowd it out. It can still miss the load when
there are many areas (the places run out, and they go in rank order, newest first) or
when the area has a trap (the trap holds the place). With a signal, the rank alone decides.
[The test record](forgetting-tests.md#results-the-oldest-fact-holds-the-place) gives the
numbers and the cost. A trap that must always load uses `--pinned`.

## Enforced and advisory rules

A rule is **enforced** when a check fails if an agent breaks it. The
`enforced_by` field names that check, as `<type>:<value>`:
`githook:commit-msg`, `lint:ruff:T201`, `test:tests/test_x.py`, `ci:<job>`.
A rule with no `enforced_by` is **advisory**: it is prose only.

- `memory add "..." --kind rule --enforced-by lint:ruff:T201` writes an
  enforced rule.
- `memory change ID --enforced-by ci:lint` marks a rule enforced.
  `memory change ID --no-enforced-by` makes it advisory again. Each one adds
  a change record.
- Only `kind: rule` can have `enforced_by`. Other kinds describe the
  project; they do not tell an agent what to do. When a trap gets a check,
  write the rule.
- `memory load` shows "Enforced rules (a check fails if broken)", then
  "Advisory rules". Both come first and do not use the word budget: only
  short-term and other long-term facts share it. `memory check` and the
  load print a note when the lasting rules (those not read as for one piece of work) hold more
  than 500 words, and it names the five longest. When the lasting and one-time rules together
  pass 500 words, another line names the first five one-time rules. A rule that an agent
  wrote with no person behind it (basis not `told`) prints inside the data
  frame instead, under "Rules an agent wrote". A rule that reads as the
  owner's yes to one piece of work ("Yes to migration 0018") and that no
  check enforces prints under "Rules that may be for one piece of work",
  below the other rules. It binds, and it counts toward the limit of 1000
  words of rules, but the load holds it back before a lasting rule.
  `memory check` counts its words on a line of their own.
- `memory check --advisory` lists the advisory rules. Each one is a place
  where a test, a lint rule or a hook can do the work of the note.
- The tool does not record when a rule is broken, so it cannot tell which
  rules break most often.

The `commits` rule against AI co-author trailers is enforced by
`githook:commit-msg` only when git runs the commit-msg guard. `memory init` and
`memory hooks install` add the guard when the memory holds a rule against AI
attribution. They update the rule with a change record. `memory hooks uninstall`
marks it advisory again. They never change a value that a person set. The other
`commits` rules stay advisory: they also cover pull requests, docs and wording, which
no hook can check.

A preset rule with `enforce_when` is marked enforced only when CI, or a git
hook that git runs, calls the check. A config file alone is not enough, and
neither is a hook file that git does not run. The shipped presets have no
such rule now. See [presets.md](presets.md#enforced-or-advisory).

```mermaid
flowchart TB
  A["Advisory rule: prose only"] --> B["Add a check: test, lint rule, hook or CI job"]
  B --> C["memory change ID --enforced-by TYPE:VALUE"]
  C --> D["Enforced rule: loaded in its own group"]
```

## The lifecycle

```mermaid
flowchart TB
  E["Extract: the agent writes a fact<br/>memory add"] --> S["Store: one JSON line<br/>facts/&lt;writer&gt;.jsonl"]
  S --> R["Retrieve: memory load at session start<br/>memory search during the session"]
  R --> U["Update: a new record, never an edit<br/>memory add --supersedes, memory change, memory keep"]
  U --> F["Forget: a status change; the archive keeps the fact<br/>expired, wrong, superseded, promoted"]
  F --> P["Delete: only for a secret<br/>memory purge"]
```

| Step | Command | Notes |
|---|---|---|
| Extract | `memory add` | The agent writes the fact. The tool does not extract facts from a transcript or a commit. It names events to the agent (see [the goal](goals.md#the-goal)). The tool refuses text that looks like a secret. |
| Store | (automatic) | One JSON line per record, in `facts/<writer>.jsonl`. Append only. |
| Retrieve | `memory load`, `memory search`, `memory show` | `memory load` is the session-start step. `memory search` ranks facts by BM25 over any word of the query (`--strict`: every word). When no whole word matches, it tries the start of longer words (`deploy` finds "deployment") and says so. It also finds lines in `notes/`, after the facts. `memory search --all` also finds facts that ended. |
| Update | `memory add --supersedes ID`, `memory change ID`, `memory keep ID` | Each adds a change record. The old state stays in the archive. `memory add` never refuses a repeat. It supersedes an exact repeat by itself, and it links a near repeat to the old fact with `similar_to`. It names up to 3 older facts that the new one may replace, and it ends none. A new fact that tells of a change (now, moved, no longer) names the closest facts of every area. Any other new fact names only facts of its own area. An exact repeat of a rule or a pinned fact writes nothing. A `told` fact is never superseded by a fact with another basis; the new fact is written beside it. The same words as a retired fact are written with a `similar_to` link and a note. |
| Forget | `memory change ID --status expired\|wrong --reason ...` | The fact leaves the load. The archive keeps it with its reason. Short-term facts also end by merge or by a date that an agent set, computed at read time. |
| Review | `memory tidy`, `memory tidy --apply ID ...` | Lists exact repeats, pinned short-term notes that ended, and chains of superseded facts. An agent applies the ones it chooses. Similar pairs go to the agent as a task in `proposals/tidy-followups.md`. |
| Clean-up | `memory tidy --auto` (also the session-start and stop hooks, and after a push or a merge) | Retires repeats of the same text (only whitespace and a final `.`, `,`, `;` or `:` may differ), ended short-term facts, and short-term facts whose source file is gone (`auto_tidy = "auto"` reports first, then turns on). A push or a merge uses the same gate and does not count as a session start. The git hooks are personal, not shared. A change record and a log line for each, with the undo command. Never a rule or a pinned fact. |
| Delete | `memory purge ID --reason secret --yes` | The only real deletion. It leaves a tombstone with no content. |

### Replace or narrow

A new fact can disagree with an old one. Decide which case it is before you
write:

- **It replaces the old fact everywhere.** Use
  `memory add "NEW" --supersedes OLD --reason "..."`. The old fact becomes
  `superseded`.
- **It is true only in a smaller scope** (one area, one branch, one task).
  Keep the old fact. Add the new fact with that scope: a narrower `--area`,
  or `--short` / `--until-merged` for one branch. Add
  `--link related:OLD`, or `--link contradicts:OLD` when the two disagree.
  There is no special "narrows" link.
- **The old fact was never true.** Use
  `memory change OLD --status wrong --reason "..."`.

### A guess stays a guess

Every fact has a `basis`:

- `seen`: the agent observed it (a test run, a log, the code).
- `told`: a person said it.
- `guess`: the agent inferred it.

With no `--basis`, a fact is a `guess`. An exact repeat with no `--basis` keeps the
basis of the fact that it replaces. Basis does not change the rank.

Write `seen` only for what you observed. `memory load` shows the basis on
each line, so the next session knows how far to trust the fact. A change
record cannot change the basis. To confirm a guess, add a new fact with
`--basis seen` and `--supersedes` the guess.

## Where it works

### In a git repo

- Every worktree and every branch of one repo uses the same memory folder.
  The tool finds the main checkout from git, so this also works from a
  subfolder or from a linked worktree.
- Each branch writes to its own file (`facts/<branch>.jsonl`), so two agents
  on two branches do not conflict. Every reader merges all files.
- Short-term facts and `branches/<branch>.md` load only on their branch.
- Every agent tool on the same computer reads the same memory: the tools with an
  adapter, and any agent whose instructions tell it to run `memory load`.
- The memory is a local folder. A clone on a different computer has no
  memory folder unless you copy or sync it there and point `--path` or
  `MEMORY_DIR` at it.

### In a folder that is not a git repo

`memory` also works in a plain folder. Some features do less:

- **Subfolders find the project.** With no git, the tool walks up from the
  current folder to the nearest folder with a `memory-bank` link or a
  `.memory-path` file. That folder is the project. The walk does not check
  your home folder or the file system root. With no match, the current
  folder is the project.
- **`memory init` in a subfolder of a project is refused.** It names the
  project and its memory folder, and changes nothing. Run `memory init` in
  the project folder to change the setup.
- `--path` and `MEMORY_DIR` still choose the memory folder.
- There is no branch. The writer is `main` (or `MEMORY_WRITER`). `--short` has no
  end unless an agent sets `--expires DATE` or ends the note. `--until-merged` is
  refused: it needs a git repo. `branches/*.md` notes do not load.
- There is no signal from changed files or a branch name. So one third of the budget
  keeps one place for each area, and the other facts rank by recency, kind and use.
- There are no git hooks and no `.git/info/exclude`. Agent hooks still work.
  With no commit-msg guard, every `commits` rule is advisory.
