# On-disk format

This page specifies the files that cairnkit reads and writes. It is precise
enough to write another implementation of the `memory` command in another
language. It describes version 0.6.3. It also includes the changes under
`Unreleased` in [CHANGELOG.md](../CHANGELOG.md), which are on the `dev` branch.

For what each kind and scope means, see [memory-types.md](memory-types.md).

All text files are UTF-8 with `\n` line ends. All JSON is plain JSON.

## 1. Where the memory folder is

The memory folder is outside the project. The project is the main checkout of
a git repo, or a plain folder.

The memory folder is the first of these:

1. the `--path DIR` flag;
2. the `MEMORY_DIR` environment variable;
3. the first line of `.memory-path` in the project's home, when that folder holds `facts/`.
   A relative path is relative to the home. `~` is expanded;
4. the folder that a `memory-bank` link resolves to, when it holds `facts/`. The link of the
   main checkout goes first. A link to a memory whose id is not the one in point 5 does not count
   when only another worktree has it, or when the repo moved since that file was written. In a
   worktree that its repo does not list, a link does not count while a repo is at the old place
   and another folder near lists the worktree;
5. the folder with the id in `<common git folder>/cairnkit-memory`: at the recorded path, where a
   memory with no id counts too, or
   directly in the parent of the home or of the recorded path, when its name is the recorded name
   or a default name and no other folder near has that id. Near also means one level inside an
   expected folder. When a link in point 4 did not count, only the recorded path is used;
6. the `.memory-path` target that does not exist yet;
7. the default: `<parent of home>/<name of home>.memory`. A folder there that holds `facts/`
   counts only when something shows that it is this project's: the home's own `memory-bank` link
   reaches it (one that git tracks counts here only when it is older than the git folder); its id
   is the one in this repo's record, or it has no id and is at the recorded path; or, with no
   record, it shares a root commit with this repo, or its root commits are not known on one side
   and `info/exclude` has the line `memory-bank`. It never counts while another owner still uses
   it. With a record, only the folder of point 5 counts. When it does not count, the default is
   the first of `<name>-own.memory`, `<name>-own-2.memory` and so on that is free or this
   project's. A load names each skipped folder.

A `.memory-path` or a `memory-bank` link counts only when the current user owns it and git does
not track it. A tracked one is skipped, and the load and `memory check` show a line for each.
`Memory.open` refuses a memory folder in which git tracks a file, so no hook and no load reads
it, and `memory check` exits 1.

The home is the first entry of `git worktree list`: the main checkout, or the bare repo. A
submodule's first entry is its git folder, so its home is the `core.worktree` of that folder.
All worktrees of one repo use the same memory folder. For a bare repo, the default drops a
`.git` suffix. A bare folder whose name starts with `.` uses the name of its parent:
`proj/.bare` gives `proj/proj.memory`.

When the home is inside another work tree, the default is
`<parent of the outermost work tree>/<outermost name>.<path inside it, joined by dots>.memory`.
An existing `<name of home>.memory` that holds `facts/` is kept. The sibling is also used when
that parent is not writable. Any memory inside a work tree gets a line `/<path>` in that repo's
`info/exclude`, and `git check-ignore` must confirm it.

`<common git folder>/cairnkit-memory` has three lines: the memory id, its absolute path, and
the absolute path of the common git folder that wrote the file.
`.identity` in the memory folder has three lines: a random id, the project's root commits
separated by spaces, and the owner: the absolute path of the owner's common git folder, or of
the folder of a project with no git. Neither file holds a time. A file with fewer lines is from
an earlier version, and the next load adds the line when the memory is this project's. A memory
made before the first commit has no root commits, and a later load adds them.

A folder that gets a git folder, or loses it, stays the same owner while its link reaches the
memory. The next load writes the new owner line.

A memory belongs to another project when its owner still exists and that owner's record names
the memory at this folder, or when its owner is gone and its root commits share none with this
repo. With its owner gone and the roots not against it, a memory is unclaimed: the repo can be the
owner moved or a copy of it. A load does not change the owner line. `memory init` in such a repo
writes it. The record of an unclaimed memory keeps the repo line that it had, and only the place
can change. A repo that sees another repo beside it, or beside the old owner, with a record of the
same id and place, says so. A record that names another git folder, with a live owner, means that
this repo is a copy or a move. `<common git folder>/cairnkit-copy-noted` holds that repo's git
folder and the state, after it has heard this once in that state. The local git setting
`cairnkit.sharedmemory = true` says that a project shares another project's memory on purpose.

A folder `<name>.memory` with no folder `<name>` is named as this project's earlier memory only
when `<name>` is the last part of a path in the record or of the `origin` URL. The local git
setting `cairnkit.notearlier`, which can hold many values, denies a folder by its name.

Each checkout (the main checkout and each worktree) holds a symbolic link
named `memory-bank` to the memory folder. The link target is a relative path,
from the checkout to the memory folder. A real folder named `memory-bank` is
an error.

`memory init` adds these two lines to `.git/info/exclude` (in the common git
folder, so every worktree has them). It adds a line only when it is missing,
after the header line `# Private project memory (a link to a folder outside the repo)`:

```
memory-bank
.memory-path
```

Write `memory-bank` with no trailing slash. Git sees a link as a file, and
`memory-bank/` does not match a file.

Outside git, the project is the nearest folder, from the current folder up,
that holds a `memory-bank` link or a `.memory-path` file that the current user owns. The walk
stops before the home folder and the file system root.

## 2. The memory folder

```
<project>.memory/
  README.md                     what this folder is
  config.toml                   settings (section 5)
  facts/<writer>.jsonl          the fact files (section 3); default.jsonl holds the preset rules
  notes/status.md               prose: where things stand now
  notes/**                      other prose notes (read by `memory search`, never parsed)
  branches/<branch>.md          working notes for one branch
  notes/**                      other prose notes (read by `memory search`, never parsed)
  branches/<branch>.md          working notes for one branch
  proposals/<date>.md           output of `memory tidy`
  proposals/tidy-followups.md   the agent task for similar pairs (rebuilt; removed when empty)
  proposals/migrate-candidates.jsonl   output of `memory migrate`
  proposals/migrate-followups.md       the agent task of `memory migrate` (removed when nothing is open)
  proposals/old-copies/**              copies that lost to a note; an agent compares, then deletes each one
  board/<id>.json               one open card of the board (section 2, Cards); never removed
  board/done/<id>.json          one done or dropped card; a reopen moves it back to board/
  docs/stories/<name>.md        a behavior story that an agent wrote (Nessa Docs Markdown); never loaded, never searched. `kind: process` is a story about files. Its body has one flowchart and one or more `scenario` fences
  docs/index.json               written only by `memory docs save` and `forget`: each story's subject key, fingerprint, commit, agent, time, citations and shape lines. A process story has `kind` `process`, key `process <name>`, and one `items` line per source: `source <path> sha256:<hex of the file bytes>`
  docs/index.json.bad-<time>    an index.json that could not be read; a save moved it aside and kept the records it could read
  docs/view.html                built by `memory docs --open` (safe to delete)
  docs/.index.lock, docs/.*.tmp the lock for a save, and a write that a kill ended
  docs/<other>                  not the tool's: an old note there is a stray file for `memory migrate`
  board/.locks/<id>.lock        the lock of one card
  board/.new.lock               the lock of new cards in 0.6.1 and older; not used any more (safe to delete when no cairnkit 0.6.1 or older runs in the project)
  board/.card-*.tmp, board/done/.card-*.tmp   a card write that a kill ended; the next new card removes one older than an hour
  auto-tidy.log                 one line per retire, with the undo command (tidy --auto, session start, stop, push, merge)
  tool-version.json             the tool version that last wrote the repo files (section 6)
  .sessions/<session>.json      hook state per session (safe to delete); `code_start` maps each Python file that was dirty or untracked at the session start to the git blob of its content then; the `docs` entry holds a hash of the session's code files at the last look, the HEAD at the last stop, the compare commit of each file that a HEAD move from elsewhere changed, the story subjects that the stop asked about, whether it asked for a new story, a seed that waits for a stop that can say it, and whether a look ran out of time
  .sessions/{before,asked,stash}-<hash>.json  what a session heard once, written under a lock: facts before a command, stop events, the stash refusal of each agent (safe to delete)
  .sessions/live/<session>-<checkout>  a session in a turn in that checkout: holds its path, and the file time is the last event (safe to delete)
  .sessions/helpers/open.json   each helper with no recorded end: why it started, and where (safe to delete)
  .sessions/asks.json           {"asks": [{"id", "status", "path", "new", "reason", "at", "state": "open" or "declined", "shown": [session keys], "start": true (optional)}]}: each change of a stated fact, or promotion of a private decision record, that waits for the owner's yes, written whole under `.sessions/asks.lock`; no ask text and no command; one row for each promotion of a fact, whatever its path; `start` marks a promotion to the first project ADR of the project, and a no to it holds for the project; a row goes after 14 days, a declined promotion after 365 days (safe to delete: the asks are lost)
  .usage/<writer>.log           lookups for the rank: one line per lookup, a time and a fact id (safe to delete)
  .auto-tidy-state.json         the last whole tidy (`last_tidy_at`), the last tidy that did not get each answer from Git (`tidy_cut_at`), the round that it left open (`tidy_round`: `start`, the id of the note where the next run starts, or empty, and `seen`, the ids of the notes whose branch was checked; a value that cannot be read starts a new round), and the window of `auto_tidy = "auto"` (safe to delete)
  .auto-tidy.lock               the lock for a retire
  .landed.json                  {"version": 2, "tips": [...], "facts": {KEY: [commit, date, subject] or null or "unknown"}}: the commit that landed the work of each one-time approval, kept until a main branch moves or the fact changes; "unknown" when git did not answer in time; a bad entry is ignored; written whole (safe to delete)
  .stop-problems.json           hashes of the problems that a stop already named (safe to delete)
  config.toml.bad               the old file, when `memory repair` changed `config.toml`
  repairs.jsonl                 the lines that `memory repair` settled, by file and hash
  .loop-breaker.json            the last command and its fail streak (safe to delete)
  .loop-breaker.lock            the lock for that file
  .native-memory.json           the Claude Code native notes that the session start already named (safe to delete)
  .older-instructions.json      the lines of older repo docs that the session start already named (safe to delete)
  .skills-advisory.json         whether migrate named pstack once (safe to delete)
  .agents-seen.json             the agent tools seen at setup and since; a tool not in it is new
  .rule-notices                 ids of rules that an agent changed; the next load names each once
  .owner-notes-told             {hash of a note on a state that only the owner can end: the session whose load named it} (safe to delete)
  .identity                     this memory's id and its project's root commits (section 1); do not copy it to another memory
```

An implementation must create `facts/`, `notes/`, `branches/`, `README.md`
and `config.toml`. It may skip the other files. Files that start with a dot
are caches or locks.

### Cards

A card is one piece of work on the board (`memory board`, `## Board` in the load). It is no
fact: it moves several times a day, and it shows by its state, not by rank. `memory export` does
not include cards. Each card is one file, one JSON object: `board/<id>.json` while it is open
(`backlog`, `next`, `doing`, `blocked`), and `board/done/<id>.json` while it is `done` or
`dropped`:

```json
{
  "id": "c-20261119-a3f0b1",
  "title": "Host link per invitation: API and migration 0016",
  "state": "doing",
  "rank": 2,
  "blocked_on": null,
  "agent": {"tool": "claude", "session": "3f2a...", "helper": "a94fe09f91b4ea340",
            "kind": "general-purpose", "call": "toolu_01..."},
  "checkout": "/repo/.claude/worktrees/agent-a94fe09f91b4ea340",
  "branch": "worktree-agent-a94fe09f91b4ea340",
  "base": "e01841c...",
  "facts": ["f-20261119-77aa"],
  "done_by": null,
  "source": "hook",
  "created_at": "2026-11-19T13:24:00+00:00",
  "updated_at": "2026-11-19T13:58:00+00:00",
  "history": [
    {"at": "2026-11-19T13:24:00+00:00", "state": "doing", "by": "hook:helper-call", "why": "helper called"},
    {"at": "2026-11-19T13:24:02+00:00", "state": "doing", "by": "hook:subagent-start", "why": "helper started"}
  ]
}
```

| Field | Values |
|---|---|
| `id` | `c-YYYYMMDD-xxxxxx`, the same as the file name. A new card takes six hex digits that no card in `board/` and `board/done/` has, so the short id `c-xxxxxx` names one card. Very rarely, two cards made at the same moment on two dates (at midnight, or in two time zones) share them; then the short id takes the open card first, with no question, and `memory card` asks for more of the id when both are open. The full id always names one card. A card of an older build has four hex digits (`c-YYYYMMDD-xxxx`), and it stays valid. `memory card` takes the short id, the id, or a unique start of either: the open cards first, then the file names in `board/done/`. |
| `title` | At most 12 words and 200 characters, masked and made one line. |
| `state` | `backlog`, `next`, `doing`, `blocked`, `done`, `dropped`. Only `memory card`, the helper call and the moves of the tool (below) change it. |
| `rank` | A whole number: the order in `next` and `backlog`. `memory card next ID` gives the card the lowest rank in `next`. |
| `blocked_on` | Null, or `{"kind": "owner" \| "card" \| "helper" \| "check" \| "other", "ref", "why", "since"}` while the state is `blocked`. `ref` is a card id, a helper id or a command, else `""`. |
| `agent` | Null for a free card, or who holds it: `tool` (the agent tool, `""` when unknown), `session` (the session id: the hook payload's, or `CLAUDE_CODE_SESSION_ID`, `CODEX_THREAD_ID` or `GROK_SESSION_ID` in the shell), and for a helper `helper` (its `agent_id`), `kind` (its agent type) and `call` (the `tool_use_id` of its call). `next` and `backlog` set it to null. |
| `checkout`, `branch`, `base` | Where the work is: the helper's own checkout, else the checkout where `memory card start` ran, its branch (read from the git files, with no git), and HEAD when the work started. |
| `facts` | Fact ids. A fact does not link back. |
| `done_by` | Null, or `{"kind": "commit" \| "pr" \| "fact" \| "said", "ref"}` while the state is `done`. `memory card done --fact ID` writes `fact`; else `said`, with the `--why` text as `ref`. |
| `source` | `agent`, or `hook` for a card that a helper call or a stop made. |
| `docs` | Only on a card that a stop made in `docs_stories = "board"` mode (section 5): `{"subject": KEY, "id": ID, "story": NAME or null, "fingerprint": "sha256:..."}`. `subject` is the subject key of `docs/index.json`, `id` its short id, `story` the saved story (null for "No story yet"), and `fingerprint` the subject's shape when the card was made. |
| `history` | Each move and each helper event, kept for good: `at`, `state` (the state after it, one of the states above), `by` (`agent`, `agent:TOOL`, `hook:helper-call`, `hook:subagent-start`, `hook:subagent-stop`, `hook:helper-result`, `tool:helper-end`, `tool:load`, `tool:docs-stop`, `tool:docs-save`) and `why`. |

A reader leaves out a field that it does not know. A file that is not such an object, whose `id`
is not its file name, or with a field of the wrong type, is no card: the board and the load leave
it out, and `memory check` names it (section 9). Each text is masked and made one line before it
is written, and each view cleans it again and shows it as data.

A write takes the lock of the card (`board/.locks/<id>.lock`) for at most 0.5 seconds, reads the
card, writes a temp file in the folder of the card and renames it over the card. When the new
state is `done` or `dropped`, it then renames the file into `board/done/`, still under the lock;
a move back to an open state renames it back. So one file holds each card at all times. A new
card takes an id that no file name in `board/` and `board/done/` holds, with no read of a card,
and only the lock of that id, so it waits only for a card with the same id. When the wait ends,
nothing is written: `memory card` says so and exits 1. A hook waits once more when its time
budget has room for that wait, and then goes on without that card. One file for each card, so
two helpers that write at the same time never write the same file.

The hooks, the load, the stop and the check that a hook runs read only `board/*.json`, so their
cost does not grow with the done cards. `memory board` reads the files in `board/done/` newest
first by file time, only as far as its Done group needs; `memory board --all` and `memory check`
read them all. A read of cards stops when the time budget of the command ends; then `## Board`
and `memory board` say that the time ran out before each card was read, and the JSON of
`memory board` has `"complete": false`. One load, with its passes, and one stop read the open
cards once.

The tool moves a card with a `docs` field to `done`, with `done_by: {"kind": "said", "ref": "the
story's fingerprint matches the shape again"}`, when `memory docs save` saves a story for its
subject (by `tool:docs-save`), or when a stop finds that story Current (by `tool:docs-stop`). It
moves no other card of that kind, and none that an agent made. A card with a `docs` field
is never one of the helper cards below.

The only other move that the tool makes by itself takes a card with `source: hook` and state
`doing` to `done`, with `done_by: {"kind": "said", "ref": PROOF}`, when the helper that holds it
ended and is known to have left no work:

- A plain helper, with no own checkout, whose start was heard in the parent's checkout: its end
  (`subagent-stop`, or the result of a foreground call) moves the card with the proof
  "helper ended; its work is in the lead's checkout", by `tool:helper-end`. Its changes, if any,
  are in the lead's checkout, which the lead's session row shows.
- A helper whose own checkout is gone, as when Claude Code removes the worktree of a helper that
  changed nothing: at its end, or at a later load (at most 3 cards for each load), git reads the
  card's `branch` in the project. When that branch is gone, or
  `git rev-list --count refs/heads/BRANCH ^BASE ^LANDING...` is 0, the card moves with the proof
  "helper ended with no work left".
- A load that finds a helper record with `"ended": true` whose own checkout holds no work (the
  evidence by which the load removes such a record, section 7) moves the card with the same
  proof, by `tool:load`. A record with no `branch`, from an older build, counted HEAD alone, so
  its card waits for the next case.
- A card whose helper ended, with a `base`, and whose `checkout` is still a listed checkout, but
  whose record the load did not read (the load reads at most 3 old records, and the file keeps
  the newest 50): a load checks at most 3 such cards and gone-checkout cards together, picked at
  random, so cards whose work never lands cannot take each check. When the checkout holds no
  work, the card moves with the same proof, by `tool:load`. A helper that started again (the
  history line "helper started again") before the write keeps its card.

The work of a helper's own checkout is each uncommitted change, and each commit since `base` that
no landing ref holds on HEAD or on the card's or record's `branch`:
`git rev-list --count HEAD refs/heads/BRANCH ^BASE ^LANDING...`. HEAD alone is no proof: the
helper can move HEAD off its commits, and a new checkout can take the folder of a removed one. An
edit of a tracked file counts whatever its name, also under `build/` or `env/`; an untracked file
of that kind (`build/`, `dist/`, `node_modules/`, a `.log` file and such) does not. A `branch` that is no plain branch name is unknown work.

When the branch holds such commits, when git fails or gives no answer in time, when the helper
worked in a folder that is no listed checkout, or when the start of the helper was not heard, the
work is unknown, and the card stays `doing`: unknown work never moves a card. A card with
`source: agent` never moves by the tool. No card ends or hides because of its age.

A `doing` card is maybe finished when it did not move for 72 hours, or for 12 hours after its helper
ended, and no work on it is known. Work is known when its session, or the lead of its helper, reads
the card or has a marker in `.sessions/live/`, and when its checkout has uncommitted changes. A
checkout that the command did not read is unknown, and then the card says nothing. The list of live
work reads at most 12 checkouts, and no checkout is read outside git. A removed checkout has no
uncommitted changes. When its parent folder is missing too, it is unknown: its disk can be away. A
helper that had its own checkout, or may have had one, never counts. This is a guess with no git call
of its own, and nothing is stored. The card stays in its place. Its line in the load says "maybe
finished" and since when, and `memory board` adds the command that closes it.

### Pages, front matter and index

There is no page front matter and no index file. Notes and branch files are
plain Markdown with no required structure. The tool never parses them. The
fact files are the only structured data. A reader builds the index in memory:
it reads every `facts/*.jsonl` file and folds the records (section 3).

## 3. Fact files

The memory folder holds one fact file per writer: `facts/<writer>.jsonl`.
The writer is the `MEMORY_WRITER` environment variable, else the git branch
name, else `main`. Each character that is not a letter, a digit, `.`, `_` or
`-` becomes `-`. Leading and trailing `.` and `-` are removed. An empty result
is `main`. One file per writer lets two agents in two worktrees write at the
same time with no conflict. Readers merge all files.

Each line is one JSON object, written with no spaces between items
(`separators=(",", ":")`) and non-ASCII characters as they are. There are
three record types: `fact`, `change` and `tombstone`. A reader also accepts a `repair` record that an earlier dev build wrote.

A write appends all its lines in one write, under an exclusive `flock` on the
file (no lock on Windows). When the file does not end with `\n`, the write
starts with `\n`. A wait for the lock ends after 5 seconds, and then nothing is written.

A reader works by line, in bytes. Only `\n` ends a line. A line that is not UTF-8 or not JSON, or a
record with no usable `id` or `text`, is skipped and counted. The other lines still count.

An id is `f-YYYYMMDD-xxxx`: the date of `learned_at` and 4 random lower-case
hex characters. A new id must not exist in any fact file.

### Rules

- **Append only.** The tool adds lines. It never edits or deletes a line.
- **The current state of a fact** is the fact plus all its changes, applied
  in order of `at`.
- **The only rewrite** is `memory purge`. It removes the lines of one id and
  adds a tombstone. A line of another fact that only names the id stays.
- **A damaged line keeps its effect.** When a line that ended a fact can no longer be read in
  full, its id and status still count. `memory check` names the line.

### Fact

| Field | Required | Meaning |
|---|---|---|
| `type` | yes | `"fact"` |
| `id` | yes | `f-YYYYMMDD-xxxx`: the date it was learned and 4 random hex characters. Never reused. |
| `kind` | yes | `rule`, `decision`, `event`, `trap`, `preference`, `lesson` or `fact`. `memory load` shows `rule` facts first. |
| `text` | yes | The fact body. At most 2000 characters (400 for `kind` `rule`). |
| `summary` | no | Short load line. At most 200 characters. Not for rules. Load shows this instead of the full body when set. |
| `about` | no | What the owner's words are about, as the agent sees it: a topic of at most 8 words and 80 characters, with no quote, bracket, question mark or fact id, and no full stop before a space. Only with basis `told`, not for rules, and not together with `summary`. A reader ignores one on a rule, and one that is no text. `memory check` reports both. It never replaces `text`: a reader shows `text` whole, then `[agent's topic, not the owner's words: "TOPIC"]`, or leaves the topic out. `text` with another `about` is another fact, so no exact repeat and no tidy joins the two. |
| `area` | yes | One area of the work, for example `deploy` or `database`. |
| `tags` | no | A list of words for search and ranking. |
| `files` | no | A list of 1 to 10 paths that the fact is about, relative to the repo root, each once. A path has `/` between its parts, at most 200 characters, no `.` or `..` part, no comma and no character that does not print (`app/[id]/page.tsx` and `docs/My Notes.md` are paths). Files show only inside the data frame: a rule that loads as an instruction above the frame shows no files on its line. They do not count in the `text` limit. A changed file that a path names, or that sits under it, counts as a mention in the load rank and in the "match the files you changed" hint. A fact that supersedes another with no `files` keeps the old fact's files. |
| `happened_at` | yes | When it happened or became true. A date (`2026-10-03`) or a date-time. |
| `learned_at` | yes | When it was written. A date-time with an offset. |
| `source` | yes | Where it came from, as `<kind>:<value>`: `commit:<hash>`, `pr:<n>`, `file:<path>`, `session:<date>`, `person:<role>`. `memory add` writes `session:<today>` when no source is given. The rules of the `commits` preset use `default`. Other preset rules use `preset:<name>`, for example `preset:dev`. A rule from a preset file uses the prefix of its key as the name. `memory import` writes `import:<name>:<date>`: the file name with each run of white space as `-` (`paste` for stdin), and the date of the import. |
| `basis` | yes | `seen` (observed), `told` (a person said so) or `guess` (inferred). It is the writer's own claim. `memory add` writes `guess` when no basis is given. An exact repeat with no basis keeps the basis of the older fact. A repeat of an active fact that a person stated writes nothing when it adds no area, pin, summary, end, tag, file or link (a repeat with no `--area` adds none). `memory add --supersedes` and `memory tidy` never retire a fact that a person stated (a confirmed `told` fact, or a rule with no `author`) with a fact that a person did not state, and an agent's replacement of such a fact also needs the owner's approval in that session (`owner_evidence.gate`). A clean copy of a fact with a built-in secret shape keeps its basis, its scope, its end and its `enforced_by`. An agent's `told` claim of only an answer (`3`, `both`, `Yes, every one`, `option B`; see `told_match.bare_answer`) writes nothing, also with `--link`, and an active `told` fact of only such an answer stays out of the load. |
| `confirmed` | no | Only `false`, only with basis `told`: an agent claimed that a person said it, and the owner's words in that session did not match (see `owner_evidence.py`). The owner's words are only what the owner typed, with one exception: a paste that Claude Code wraps in `<pasted_content id="...">` confirms a plain fact (`owner_words.via` is `pasted`), never a rule. Not the owner's words: a fenced block, a quoted line (it starts with `> ` or is only `>`), a notification, the note of a side agent, and a quoted sentence (a sentence end and six words or more in quote marks) with the sentence or line that holds it do not count. A quote that copies whole items of the numbered list that ends the agent's last message (a run of `>` lines, a closed paste, or double quotes alone on a line or after the reply; line breaks, indents, `**` and backticks ignored) points at those items: it is neither the owner's words nor text beside the reply, and the reply approves or declines only those items (`owner_evidence.pointers`). The reply below a side agent's note and the words after a paste do count. A message that the owner typed while the agent worked counts as typed: Claude Code runs the prompt hook for it between tool calls and records it in the transcript as a `queued_command` attachment, and only one with the origin `human` and no meta, rewritten, relayed or forwarded mark counts. The label that the owner picked in an agent question counts, each label of a multi-select too (Claude Code joins them with `, ` and puts a label that holds `, ` or `"` in JSON quotes); an answer that holds the text of a label in another shape counts as a pick, never as typed words; the answer of a dialog that closed while the owner was away, or of a question that Claude Code marks as unanswered, does not. The words that the owner types in an agent question instead of a pick (Claude Code's `response`) count as a free answer. A claim can hold the dialog's question before the label (`Q? LABEL.`), and the transcript must then hold the pair `"QUESTION"="LABEL"`; a claim of only a label of fewer than four words writes nothing. A `Yes` to a dialog question that is a save ask (`Shall I save the rule: ...?`) approves that ask. A pick or a yes counts until the next prompt with words that the owner typed, also words that name a command of this tool; a notification or another prompt with no owner words does not end the turn and adds nothing. A short quoted sentence, and a paste that Claude Code does not wrap, read as typed: a short paste is not known to be wrapped, and a session that does not fetch feature flags wraps no paste. Such a fact loads as `told (via agent, not confirmed)` data, a rule among the rules an agent wrote, and it does not outrank a fact with another basis. An agent confirms it by adding it again with `--supersedes` in the turn where the owner's words match, for example after the owner's yes to the closing question that the add output gives ("Shall I save the rule: TEXT?"). The owner can also state the same text at a terminal. Absent otherwise, and in older facts. |
| `owner_words` | no | `{"via": VIA, "words": TEXT}`, VIA one of `prompt`, `pasted` (text that the owner pasted; such a fact is not under the owner gate), `choice`, `approval` or `recs` (a yes to the recommendations), on a told fact that an agent wrote and the owner's words confirmed: the owner's sentence (or the picked label, or the approved question) that the claim copies, masked. On the told copy that an approved replacement writes, the approved question or the typed request. Data for a reader (`memory show`); it never loads. The guard stops a confused agent and a naive injection, not a determined forger: any process of the user can write the evidence and the transcript. Absent otherwise, and in older facts. |
| `author` | no | `agent:<tool>` (`claude`, `codex`, `cursor`, `opencode`, `pi` or `grok`) when the tool could tell that an agent wrote the fact. Two tools' markers give `agent:claude+cursor`. `memory import` writes `import`, with basis `seen`, so an imported rule loads as data. Absent otherwise, and in older facts. |
| `status` | yes | Always `active` in a fact record. Changes set other values. |
| `scope` | no | `long` (default) or `short`. |
| `expires_at` | no | The date-time when the fact ends. Present only when an agent passed `--expires`. It counts only with `scope: short`. There is no default. |
| `until_branch_merged` | no | Short-term only. The fact ends when this branch reads as merged (section 4). `--short` sets it to the current branch unless `--expires` is given. On a rule that an agent wrote, the load does not print it on the owner's rule line; `memory show` prints it. |
| `branch_tip` | no | The full commit hash of that branch when the fact was written, from a local branch or a remote copy. Absent when no ref had the name. It is the record that the branch existed (section 4). |
| `links` | no | A list of `{"rel": ..., "id": ...}`. `rel` is `related`, `depends_on`, `caused_by`, `contradicts` or `similar_to`. |
| `pinned` | no | `true` loads the fact in every session. Use it rarely. |
| `enforced_by` | no | Rules only. The check that fails when the rule is broken, as `<type>:<value>`: `githook:commit-msg`, `lint:ruff:T201`, `test:tests/test_x.py`, `test:tests/test_x.py::test_name`, `ci:<job>`. No spaces, at most 120 characters after the colon. A rule without it is advisory. So is a rule that names one test which is not in the file, or which can only come from elsewhere, such as a parent class in another file. On a rule that an agent wrote, the load does not print it on the owner's rule line, and `enforced_by` does not make it an enforced rule; `memory show` prints it. |
| `preset_rule` | no | Rules from a preset only. The rule key, for example `dev.tests`. `memory preset add` uses it to add each rule once. |
| `writer` | yes | The writer name. |

### Change

A change does not edit the fact. It adds a new state.

| Field | Required | Meaning |
|---|---|---|
| `type` | yes | `"change"` |
| `id` | yes | The id of the fact that changes. |
| `at` | yes | When the change was made. |
| `status` | no | The new status. |
| `reason` | with `status` | Why. |
| `superseded_by` | with `superseded` | The id of the newer fact. |
| `held_by` | with `promoted` | The path of the tracked file that now holds the fact (a rule file, doc, project ADR, test or lint check). It must be a regular file in the repo (its real path too, after links), not in `.git` or the memory folder, and exist when the change is written. `memory change` stores it as a repo path with `/`. Later, `memory check` accepts a path that exists here or in the history of any branch. |
| `scope` | no | `long` or `short`. `memory keep` writes `"scope": "long"`. |
| `add_links` | no | Links to add. |
| `remove_links` | no | Links to remove, each one the fact holds. A build before this field keeps the link, and its `memory check` names the record. |
| `enforced_by` | no | Rules only. A `<type>:<value>` string sets it. `null` clears it (the rule is advisory again). |
| `branch_tip` | no | Auto-tidy only. The first tip that it saw of the end branch of a fact with no `branch_tip`. It changes no status. |
| `cid` | no | A hash that auto-tidy writes. Two sessions that write the same change write it once. A reader applies only the first change with a `cid`. |
| `case` | no | Auto-tidy only. Why it retired the fact: `duplicate`, `ended`, `file-gone` or `mined`. An older record can hold `near-duplicate`. |
| `author` | no | `agent:<tool>`, as in a fact, when an agent marked a fact that a person stated `expired`, `wrong`, `promoted`, `superseded` or `active`, with `memory change` or `memory tidy --apply`, or moved it between enforced and advisory (`--enforced-by`, `--no-enforced-by`). `memory keep` writes no `author`. The owner approved it in that session (see `ACTIONS` in `owner_evidence.py`): a sentence the owner typed in one of the typed forms, or a yes to the agent's message whose last sentence is the exact question. A yes to the recommendations approves no such change. Absent otherwise. A purge of such a fact needs the same approval; its tombstone has no `author`. |
| `writer` | yes | The writer name. |

A change must set at least one of `status`, `scope`, `add_links`, `remove_links`,
`enforced_by` or `branch_tip`.

`memory change` with more than one ID writes one change record for each ID, with the same `at`,
in one append. When the check of one ID refuses, it writes no record.

### Status

| Status | Meaning | Loaded? |
|---|---|---|
| `active` | True now, as far as we know. | Yes, within the word budget |
| `superseded` | A newer fact replaces it. | No |
| `expired` | It stopped being true. An agent ended it, or auto-tidy wrote a short-term note as ended. A short-term fact that has ended also reads as `expired` (computed, not written). A long-term fact never expires by itself. | No |
| `wrong` | It was never true, or it was a bad guess. | No |
| `promoted` | A tracked file in the project now holds it. | No |

### Tombstone

`memory purge ID --reason secret --yes` writes one tombstone and removes all
other lines for that id, in every fact file. `ID` must be the id of a record, or the
`line-HASH` that `memory check` or a purge prints for a damaged line. When only that line ended
a fact, the purge puts that end in the place of the line, as a good line. A purge refuses text that looks
secret as an id or a reason. It refuses a fact with a mask that holds true text, unless a
live fact supersedes it, or the call gives both `--reason secret` and `--yes`.

| Field | Meaning |
|---|---|
| `type` | `"tombstone"` |
| `id` | The purged id. Links and changes to it stay valid. |
| `at` | When it was purged. |
| `reason` | Why. Do not repeat the secret here. |
| `writer` | The writer name. |

A tombstone holds no content.

### Repair

`memory repair` writes one row to `repairs.jsonl` in the memory folder for each bad line.
The row is not in a fact file, because the tool of 0.3.1 refuses a commit when a fact file
holds a type it does not know. The line stays in its file. A reader and `memory check` stop
counting a line whose bytes match. A new bad line has other bytes. A dev build before this
wrote the same fields to a fact file with `"type": "repair"`, and a reader still accepts that.

When a damaged line is the only thing that ends a fact, the row names that fact in `ended`, and
the repair says how to bring it back. A row with no `ended`, from an older tool, does not settle
such a line.

A repair does not settle a line that may have ended a fact that still loads. The load and
`memory check` name that line until the fact is ended or replaced. When the line holds no
readable id, they name it until `memory purge line-HASH --reason WHY --yes` removes it.

| Field | Required | Value |
|---|---|---|
| `file` | yes | The name of the fact file that holds the line. |
| `sha` | yes | The first 16 characters of the SHA-1 of the line, with no outer white space. |
| `line` | no | The line number when it was written. |
| `at` | yes | The time. |
| `writer` | yes | The writer. |
| `ended` | no | The ids of the facts that only this line ends. |

### Example

```json
{"type":"fact","id":"f-20261003-e5f6","kind":"decision","text":"The shop and its admin app use two separate database projects.","area":"database","happened_at":"2026-10-03","learned_at":"2026-10-03T12:00:00-05:00","source":"session:2026-10-03","basis":"told","status":"active","scope":"long","writer":"main"}
{"type":"fact","id":"f-20261003-0a1b","kind":"decision","text":"The shop and its admin app use one database project with two schemas.","area":"database","happened_at":"2026-10-03","learned_at":"2026-10-03T23:30:00-05:00","source":"commit:abc1234","basis":"seen","status":"active","scope":"long","writer":"main"}
{"type":"change","id":"f-20261003-e5f6","at":"2026-10-03T23:30:00-05:00","status":"superseded","superseded_by":"f-20261003-0a1b","reason":"One project stays on the free tier.","writer":"main"}
```

More examples: [tests/fixtures/example-facts.jsonl](../tests/fixtures/example-facts.jsonl).

## 4. Short-term facts and computed state

A reader computes the status of a fact; it does not only read it:

- Fold: start with the fact record. Apply each change record for its id in
  order of `at`. A later value wins. `add_links` adds to `links`, and `remove_links` takes
  each of its links out of `links`.
- A short-term fact (`scope: short`) reads as `expired` when its `expires_at` is
  past, or when its `until_branch_merged` branch reads as merged. Nothing is written.
  Auto-tidy may write the change later.
- A long-term fact never reads as `expired` by itself, also when it holds
  `expires_at`.
- The default branch is `origin/HEAD`, else `main`, else `master`. A repo with no
  default branch reads no branch as merged, and the default branch itself never reads
  as merged.
- A branch with a local copy reads as merged when its tip is not the tip of the
  default branch and one of these is true: the tip is an ancestor of the default
  branch, or `git merge-tree --write-tree BASE TIP` gives the tree of the default
  branch (a squash merge; git 2.38 or later).
- A base is the default branch, `dev` or `develop`, local or on `origin`. Each test for
  merged runs against each base. A squash also counts when the base changed it later: a merge
  of the branch into the parent of one of the last 30 commits of the base on those files gives
  exactly the files of that commit. Git tries this only for a commit that adds and removes the
  same lines as the whole branch. With a Git before 2.38, or when somebody solved a conflict of
  the squash by hand, such a branch reads as open.
- A branch with only a remote copy reads as open, unless a squash or a merge commit in a
  base took the tip of that copy.
- A branch in no ref in `refs/heads` or `refs/remotes` reads as merged or deleted only
  when `branch_tip` names a commit in this clone that landed in a base. This is also so for a
  renamed branch whose new name is in no ref. Otherwise it reads as unknown: the fact stays
  active, and `memory tidy` names it. A fact from before `branch_tip` has none, so it
  stays until auto-tidy sees its branch, or until an agent ends it.
- A branch is not sure when a Git call for it, or for the default branch, got no answer in time or
  ended with no answer, such as an error or a list with a row that is not whole. Then the fact
  stays active in each command, unless its
  `expires_at` is past. A tidy can still end it because its `source` file is in no checkout.
  This is also so when a `.git` is there that Git cannot use: its repo is away, it is not whole, or
  nobody here can read it. An ordinary "no" of Git is a sure answer: a branch or a commit that is
  not there, no `origin`, a repo with no commit, or a Git too old for a trial merge. In a folder
  with no `.git` in it or above it, and with no `GIT_DIR` set, no repo is there. Then an error is a
  sure answer too, and so is a Git that is missing.

A short-term fact loads when `until_branch_merged` is the current branch. With no
such field, it loads when `writer` is the current writer.

## 5. `config.toml`

```toml
auto_tidy = "auto"            # "auto", "report" (only say), "on" (retire) or "off"
docs_stories = "auto"         # "auto" (the stop asks), "board" (a card) or "off"
thoughts = false              # true enables one linked decision or trap after a file read (docs/thoughts.md)
proactive_recall = false      # true enables one relevant decision or trap at a prompt
skills_check = true           # false: skip pstack setup on init and advisory on status and migrate
skills_auto_update = false    # true: session start updates pstack where it is installed (user level)
                              # (adds no tool; does not --adopt same-named folders)

[areas]                       # path prefix -> area, for ranking in `memory load`
"src/db/" = "database"

[commit_msg_guard]            # extended regular expressions, matched without case
patterns = ["^co-authored-by:.*(some-tool)", "^generated with "]
```

A file that cannot be parsed, a bad `auto_tidy` value and a key close to `auto_tidy` turn auto-tidy
off, the safest behavior. `memory check` names each bad setting, and `memory repair` drops it.

`docs_stories` says what a stop does when the session's own code changes reach a behavior story
(`memory docs story`). A process story is not part of that ask. `auto`: one line in the stop's block asks the agent to update each saved
story whose shape moved, and to write at most one new story for each session. `board`: no ask;
the stop puts one card for each subject in the backlog (section 2, Cards). `off`: neither. A
file that cannot be parsed, a bad value and a key close to `docs_stories` (such as
`docs_story`) give `board`, which spends no tokens; a close key whose value is `"off"` gives
`off`. `memory check` names each, and `memory repair` writes `docs_stories = "board"` (or
`"off"`) in place of the bad line.

A file from an older version may hold `short_term_days` or `rules_file`. The tool
uses neither.

## 6. Text that the tool writes into repo files

Each block has a start marker and an end marker. A writer finds the block by
its markers and replaces the text between them, markers included. Text
outside the markers never changes.

Marker rules for every block:

- One start marker, then one end marker: the block is found. Replace it in
  place. Never add a second block.
- No marker: add the block (where the section says).
- Anything else (a lost marker, two blocks, or markers of the new and the old
  name in one file) is broken. Change nothing and report the file.
- The old markers, from the name `project-memory`, are read as well. A block
  found with old markers is replaced by one block with the new markers.

### Rules block for agents

Files: `CLAUDE.local.md` (the default), untracked harness copies
(`.cursor/rules/cairnkit.mdc`, `.pi/APPEND_SYSTEM.md`),
`AGENTS.local.md` (older versions), or an untracked file that a person names.
Tracked `CLAUDE.md` and `AGENTS.md` never receive a new cairnkit block. A
write or refresh changes no tracked file. It removes an old block from an untracked file, and it
writes the rules to `CLAUDE.local.md`. An old block in a tracked file stays, with a note.

| | Start | End |
|---|---|---|
| New | `<!-- cairnkit:start -->` | `<!-- cairnkit:end -->` |
| Old | `<!-- project-memory:start -->` | `<!-- project-memory:end -->` |

The block is the start marker line, the text of `memory instructions`, and
the end marker line. A new block goes at the end of the file, with no empty line
before it. `memory init --refresh` only replaces a block that exists in an
untracked file; it migrates blocks out of tracked shared files.

When the tool added the import, or found an empty file, the line before the end marker says so:
`<!-- cairnkit:added WORDS -->`. The words are `import` (`@AGENTS.md` and an empty line at the top)
and `empty-file` (the file was there and empty). A refresh keeps this line. An uninstall takes back
only what it names, and it changes no other byte. When the last line of the file had no line end,
the tool adds one and does not record it, so that line end stays. 0.6.0 and older versions wrote no
such line. What they added or changed outside the block stays after an uninstall: an empty line
before the block, `@AGENTS.md` and an empty line at the top, and changed line ends.

A reader that looks for hand-written rules in these files skips the block,
from a line that is a start marker to the line that is its end marker. A start
marker with no end marker runs to the end of the file.

### Git hooks

Files: `pre-commit`, `post-checkout`, `pre-push`, `post-merge` and `commit-msg`
in the hooks folder that git uses (`git rev-parse --git-path hooks`).
When that folder is outside the repo's git folder (`core.hooksPath` names a folder in a
checkout, or a global folder), the tool writes nothing there. The files go to
`.git/cairnkit-hooks` instead, and each one gets `hook.cairnkit-NAME.event` and
`hook.cairnkit-NAME.command` in the local git config, so git 2.54 or newer runs it beside that
folder. The command is
`"$(git rev-parse --path-format=absolute --git-common-dir)"/cairnkit-hooks/NAME`. It holds no
path, so a moved or copied repo keeps working. Session start replaces a path that an earlier
install stored. A hook in that folder that already runs memory gets no second run, and the tool
names it. Git older than 2.54 does not read `hook.*`, so it ignores these settings with no
error: only the hook in its hooks folder runs. The tool writes nothing then, and it says so.
Install and refresh remove a `post-commit` block that 0.3.1 wrote.

| | Start | End |
|---|---|---|
| New | `# >>> cairnkit >>>` | `# <<< cairnkit <<<` |
| Old | `# >>> project-memory >>>` | `# <<< project-memory <<<` |

A new hook file is `#!/bin/sh`, then the block. In a hook file that exists,
the block goes right after the first line. A file whose first line is not a
`#!` line for `sh`, `bash`, `zsh`, `dash` or `ksh`, and that holds no block,
is not changed. The file mode gets `+x`. Uninstall removes the block, and
removes the file when only `#!/bin/sh` is left.

Block bodies (`PY` is the full path of the Python that runs the tool):

- `pre-commit`: when `PY` can import the tool, `PY -P -m cairnkit hook pre-commit || exit 1`.
  Otherwise it prints one line that names `memory init --refresh`, and refuses only
  `memory-bank` and `.memory-path` in the staged files, with `sh`, `git` and `grep`.
- `post-checkout`: runs `PY -P -m cairnkit hook post-checkout` only when `$1`
  (the old HEAD) is all zeros, which is `git worktree add`. It never fails.
- `pre-push`: a short shell block. When `PY` is executable it
  runs `PY -P -m cairnkit hook pre-push` with stdin, stdout and stderr on `/dev/null`,
  under a wall-clock bound of 3 seconds (`timeout` / `gtimeout` when present,
  else `perl` `alarm`+`exec`, which ships on macOS and Linux). The perl
  command runs in a group that discards output, so the shell's alarm line is
  not printed. With none of those tools the command runs unbounded. It ends
  with `|| true`. It does not read the hook arguments. It never fails the push.
  When the commit-msg guard is installed, a check comes first. It begins with
  `# Refuse a new commit with an AI identity or attribution line.`, reads the
  ref list on stdin and puts it back for the rest of the file. For each ref it greps
  the commits that no remote holds, with the identity patterns on
  `Name <email>`, a tab and the short id, and with the message patterns on the
  message. A new commit is one that `.git/cairnkit-guard-base` and a shallow edge do
  not reach. That file holds a `^HASH` line for each ref when the check was installed. An
  install that finds the check already on does not write it again, and neither does the hook.
  With no such file, each commit that no remote holds is new. A new commit with an AI identity,
  or with a line and the current user as committer, prints the lines and exits 1. For each pushed
  ref that holds one, it prints a command that can move only that ref. A branch is named in the
  rebase, and a branch checked out in another worktree gets `git -C`. A tag gets a rebase on a
  detached HEAD and then `git tag -f`. Any other commit gets a rebase on a detached HEAD and a
  push. A line with another committer is named. An older commit counts in one line. The hook does
  not read its arguments to choose what it does.
- `.git/cairnkit-fix-commit`: written with the check, gone with it, and never a hook. It amends
  HEAD to drop such lines and an AI author, and leaves a commit that a remote holds. The printed
  rebase runs it on each commit.
- The branch-note gate, a test arm that is off by default. The local git setting
  `cairnkit.branchnotegate = true` turns it on. It acts only in the shell of an agent tool, which is
  a process with `CLAUDECODE`, `CODEX_THREAD_ID`, `CURSOR_AGENT`, `OPENCODE`, `PI_CODING_AGENT` or
  `GROK_SESSION_ID`. Off, it costs one `git config` read per push. `pre-commit` refuses the first
  commit of a branch that is not the default branch and has no open short note with
  `until_branch_merged` set to that branch. `pre-push` starts with a block that runs
  `PY -P -m cairnkit hook pre-push-note` on the ref list and gives the list back. It refuses a branch
  with new patches and no such note, and a branch whose notes are the same as at its last push.
  Each refusal prints a `memory add ... --short` command. Only exit code 3 of that command stops the
  push. `.git/cairnkit-branch-notes.json` holds the state. These states pass: a merge, a rebase, a
  pick, a revert or a bisect in progress, an amend, a detached HEAD, a repo with no default branch,
  a tag, a delete, a push with no new patch, and any failure or slow git. It looks only at whether a
  note exists and changed. `memory hooks uninstall` removes the setting and the state.
- `post-merge`: that same quiet tidy block. It never fails the merge.
- `commit-msg`: a comment line that starts with
  `# Refuse AI self-attribution lines.`, then `grep -iqE` with the patterns of
  `[commit_msg_guard]` on the lines of `$1` that do not start with `#`. A
  match prints the line and the settings that stop a tool adding it, and exits 1.
  Then a line `# Refuse an AI author or committer.`, and `grep -iE` with
  `identity_patterns` of `[commit_msg_guard]` on `git var GIT_AUTHOR_IDENT` and
  `git var GIT_COMMITTER_IDENT`, as `Name <email>`. An identity pattern must not end
  in `$`. A match prints the identity and exits 1. It installs when an active rule fact matches
  `attribution`, `co-author` or `generated with` (no case), or with
  `--commit-msg-guard`.

### Agent hooks

Files that git does not track. A tracked file is never written; the tool
prints the commands instead. Each file is added to `.git/info/exclude`.

`CMD` is `PY -P -m cairnkit hook EVENT --agent AGENT`. A timeout is in seconds.

| Agent | File | Events and hook events |
|---|---|---|
| Claude Code | `.claude/settings.local.json` | `SessionStart` (matcher `startup\|resume\|clear\|compact\|new\|load`, timeout 10): `session-start`. `Stop` (timeout 30): `stop`. `PreToolUse` (matcher `Bash`, timeout 5): `before-shell`. `PostToolUse` and `PostToolUseFailure` (timeout 5): `after-shell`. `UserPromptSubmit` (timeout 5): `prompt`. `SubagentStart` (timeout 10): `subagent-start`. |
| Codex | `.codex/hooks.json` | The same shape, with no `PostToolUseFailure`. The start matcher omits the Grok sources `new` and `load`. |
| Grok Build | `.grok/hooks/cairnkit.json` | `SessionStart` has no matcher (timeout 10): `session-start`. `Stop` (timeout 30): `stop`. `PostToolUse` and `PostToolUseFailure` (timeout 5): `after-shell`. `PostCompact` (timeout 5): `pre-compact`. `UserPromptSubmit` (timeout 5): `prompt`. `SubagentStart` (timeout 10): `subagent-start`. No `PreToolUse`. It leaves out each hook that this checkout's Claude Code file surely runs for Grok Build. That file has no `PostCompact`. |
| Cursor | `.cursor/hooks.json` | `version: 1`. `hooks.sessionStart[]` (timeout 10): `session-start`. `hooks.stop[]` (timeout 30, `loop_limit: 1`): `stop`. `hooks.beforeSubmitPrompt[]` (timeout 5): `prompt`. `hooks.postToolUse[]` (matcher `Shell|Write|Delete|Read`) and `hooks.postToolUseFailure[]` (timeout 5): `after-shell`. `hooks.preCompact[]` (timeout 5): `pre-compact`. |

Antigravity CLI uses a named `cairnkit` group in `.agents/hooks.json`.
Its `SessionStart` list contains the command directly. A start needs a
conversation ID and a workspace path matching the checkout root. The reply
places lookup context in `injectSteps[].systemMessage.systemMessage`.
The adapter ignores `lastUserInput` and records no owner evidence.
Its `PreInvocation` list (timeout 10) runs `pre-invocation`. With `thoughts = true`, the hook reads the
files of the last step from the end of the session log and replies in the same form.

For the table above, a JSON entry has the shape `{"matcher": ..., "hooks": [{"type": "command", "command":
CMD, "timeout": N}]}`, except in Cursor, where an entry is `{"command": CMD, "timeout":
N}`. A hook entry belongs to the tool when its command runs `-m cairnkit hook`, or the
old `-m project_memory hook`. Other text in the file, such as a permission, does not count. Install first removes the entries that belong to the tool,
then adds new ones, so a hook is never written twice. Other entries stay.

Pi and OpenCode load code, so the tool owns one generated file for each. The first
line holds `cairnkit hook`. A file with that path and another first line is not
changed.

| Agent | File | Tool events and hook events |
|---|---|---|
| Pi | `.pi/extensions/cairnkit.ts` | `session_start` and `session_compact`: `session-start`, held until the next prompt. `before_agent_start`: `prompt`, then returns a hidden message with the held load and the news. `tool_call` for `bash`: `before-shell`, and a reply returns `{ block: true, reason }`. `tool_result` for `bash` and `read`: `after-shell`. `agent_end`: `stop`, sent once as a follow-up that starts a turn. |
| OpenCode 2 | `.opencode/plugins/cairnkit.js` | The default export registers a `context` hook. It checks the session directory and calls `prompt` with source `opencode-context` for lookup only. The reply is JSON: `text`, `asked` (the text with a hint for this prompt), `recall`, `seconds`, `files`, a list of paths with a stamp of each, and `folders`, where a new `.env` file can come: path, stamp and the names that count. The plugin uses `text` again while each file has the same stamp, each folder has the same stamp or the same names, and `seconds` (at most 300) are not over. A payload with no `shown` list gets plain text. An `execute.after` hook for `read` calls `prompt` with source `opencode-read` and adds the reminder to the read's result. |
| OpenCode 1 | `.opencode/plugins/cairnkit.js` | `session.created` and `session.compacted`: `session-start`, sent with `noReply`. `session.idle`: `stop`, sent once as a prompt. `tool.execute.before` for `bash`: `before-shell`, and a reply is thrown as an error, which stops the call. `tool.execute.after` for `bash`: `after-shell`, sent with `noReply`. `tool.execute.after` for `read`: `after-shell`, added to the read's output. |

### `tool-version.json`

In the memory folder. It records the tool version that last wrote the blocks
and hooks of this repo, and the commit of that build when the tool knows it:

```json
{"version": "0.2.0", "at": "2026-10-25T09:00:00+00:00", "blocks": ["CLAUDE.local.md"], "commit": "6b4bdf0..."}
```

`blocks` lists the files that got a rules block, relative to the checkout.
`commit` is the full commit that `memory --version` shortens to `@6b4bdf0`. Two
dev builds can have one version number, so the refresh line names both builds:
"come from memory 0.3.1 @6b4bdf0; this is 0.3.1 @81f8499". A record with no
`commit` reads as an older build of that version.
When Git gives no answer in time, a command that writes these files exits with
code 1 and keeps the `version`, `at` and `commit` on record. It can still add the
files that it wrote to `blocks`, so a record can hold `blocks` alone. Run that
command again.
When `version` is lower than the running tool, the session start prints one
line that asks for `memory init --refresh`. For the same `version`, when
`commit` and the running build's commit are both known and differ, the session
start and `memory load` compare the current checkout's agent hooks and rules.
`memory check` and `memory status` compare those files in all checkouts.
Both comparisons include the shared Git hooks. The tool asks for a refresh
only when the running build would change a file in that scope. The comparison
writes no repo file. The stop hook skips it. The same line appears when the
local `post-merge` hook still holds `# cairnkit:docs-check`, the docs check
that older builds of the same version wrote. A release that changes a block
or hook raises the version.

## 7. The hook commands

`memory hook EVENT --agent AGENT` reads a JSON object on stdin (or nothing).
The session key is `session_id`, else `sessionId`, else `conversation_id`, else `default`.
When the environment holds `GROK_HOOK_EVENT`, the agent is `grok`, because Grok Build also runs
a project's Claude Code and Cursor hooks. With no memory folder, each event does
nothing and exits 0, except that `pre-commit` still refuses a private memory path.

- `session-start`: ends the facts that the 0.3.1 commit miner wrote, and removes its
  files. Runs the auto-tidy step. Names new native memory notes, and each new line of
  `AGENTS.md`, `CLAUDE.md` or `CLAUDE.local.md` that names the old notes or the old checker,
  unless a migration task is open. Prints the output of
  `memory load` and a short rules text. For `cursor` it prints
  `{"additional_context": TEXT}`. For `grok` it holds the text in the session file,
  prints `{"systemMessage": "Project memory is ready."}`, and the next `after-shell`
  gives the text. A payload with `source: compact` keeps the same session. It always
  exits 0.
- `stop`: when `stop_hook_active` or `stopHookActive` is true, or `loop_count` or `loopCount`
  is above 0, it says nothing more. Else it runs auto-tidy when the last whole tidy is more than
  one day old. Its Git calls get about 4 seconds. A tidy that ran out of time goes on at each
  session start, and at a later stop about once in an hour. It starts at the note where the last
  run stopped. The tidy is whole when the branch of each note was checked, in one run or in
  several. A note whose branch is not sure (section 4) is not checked. The run still checks the
  other branches. An end date still counts.
  When Git gave no sure list of the checkouts, a run ends no note for a missing file.
  It is then not whole if it found such a note. A run settles a repeat only when it checked the
  branch, and the missing file, of each note with the same text. All this also holds for
  `memory tidy --auto`, which says how many notes it did not check. `memory tidy` proposes nothing
  with such a note, and says that its list can miss a proposal. `memory tidy --apply` checks again.
  It writes nothing when one of the named proposals is not proved now.
  Before it writes, each tidy takes the write lock and looks again at what shows the end. For a past
  date, that is the note. For a missing file, it is the note and the file. For a branch, it is the
  note and only what its answer used: the branch, its copies or later names, the main lines, and
  whether a checkout has it. When one of them changed, the note stays for the next run, and
  `memory tidy --apply` writes nothing. A commit after that check is not seen.
  `memory export` keeps such a
  note as active, and says how many there are.
  Then it builds a message from these parts: problems from `memory check --strict`,
  except a line that looks secret in a file that this session did not write (the next
  prompt or tool result names those lines once), the loop nudge, the load that a tool holds, and the events of this session. The events
  are a command that failed at least twice and then passed, a command that failed and then
  passed with a setting or a wrapper in front of it, a revert since the session
  started, a correction, and a lost file that no prompt named or asked to remove. A pass pairs
  with a failure only when both do the same work steps in the same order, where a `cd`,
  `pushd`, `popd`, `echo` or `printf` step is no work, and nor is a `tail`, `head`, `grep`,
  `wc`, `tee`, `sort`, `uniq`, `less` or `cat` step that a pipe (`|`, `|&`) leads into. Each
  event is named once; a command or revert event that a stop named is kept in
  `.sessions/asked-*.json`. A fix with a setting in front is no event when an active fact names the
  setting and the command. It adds the capture check when no fact followed new work or a statement
  of the owner, and the guide. Events with no capture check get the `memory add` line and no guide.
  A payload with `agent_id` gets no capture check. It adds no text
  for news, unless the agent is `generic`, which has no other hook. A stop with no `agent_id` has
  at most one board line. When a card that a helper of this session holds is `doing` and its
  newest hook line says that the helper ended, the line names that card (at most 3), once for
  each card and end (`told` in `.sessions/<session>.json`). Else, when the capture check found
  that the work changed and no `doing` card is held by this session (or, for a card with no
  session, held in this checkout), the line says that no card names the work. The helper line
  joins a block that runs for another reason; the "no card" line never does, so a capture block
  keeps its size. A line that joins no block is held for the next prompt or tool result
  (`heard_next`), so it costs no turn. A `generic` agent has no such hook, so a line that joins no
  block waits for a later stop that blocks. An ended helper's card is marked told only when its
  line was said or held. Output is
  `{"decision": "block", "reason": TEXT}` for `claude`, `codex` and `grok`,
  `{"followup_message": TEXT}` for `cursor`, TEXT on stdout with exit 0 for `pi` and
  `opencode`, and TEXT on stderr with exit 1 for `generic`. With nothing to say it
  prints nothing, or `{}` for `codex` and `cursor`, and exits 0.
- `prompt`: counts the prompt, notes a statement or a correction, and prints the news on stdout. The news is a compaction notice, up to 5 facts
  that another branch or auto-tidy wrote or ended since the load, and up to 5 stored
  facts that match files changed since the load, traps first. Each item is named once.
  It always exits 0.
- `before-shell`: before a shell command runs. First it refuses a command that would forge the
  owner's evidence (see `forgery.py`): one that runs `memory hook ...` or `python -m cairnkit
  hook` by hand, changes or removes an agent marker (`env -u`, `env -i`, `NAME=`, `unset`) and
  runs `memory`, calls cairnkit's evidence code from a `python -c` script, or writes into the
  memory folder's `facts/` or `.sessions/`. The reason of that deny says why. Then it splits the
  command into steps at `;`, `&&`,
  `||`, `|` and newlines. A step is its `NAME=value` settings and its core, the other words without
  output redirects. An active fact matches when its text holds the whole core behind a prefix that
  the step lacks: a setting, or one of the wrappers `env`, `sudo`, `uv run`, `poetry run`,
  `pdm run`, `pipenv run`, `hatch run`, `bundle exec`, `npx`, `pnpm exec` and `bunx`. The fact
  speaks once in a session (`.sessions/before-*.json`). Its masked line, labelled as data, and the
  longer form are the reason of a deny:
  `{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
  "permissionDecisionReason": TEXT}}` for `claude` and `codex`, and TEXT on stdout for `pi` and
  `opencode`. It never prints an allow, because an allow skips the person's own approval. With
  nothing to say, on any error and past 2.5 seconds, it prints nothing (`{}` for `codex`), and the
  command runs. Other agents get nothing. It always exits 0. A command that holds `stash` and
  has a `git stash` step that can take or lose an entry of other work (`clear`; `pop`, `apply`
  or `drop` with no entry named; `branch` with no entry; a push or `save` with no message; also
  in `( )` or `$( )`, or after `sudo` or `env` with their options and the values of those
  options (`sudo -u root`, `env -u NAME`); not in a `bash -c` script or a git alias) gets the
  same deny, when a marker in `.sessions/live/` from the last 30 minutes names another session,
  or this session in another checkout. TEXT names the live checkouts, a WIP commit on a branch,
  `git stash push -m TAG`, `git stash apply SHA` and `git stash drop stash@{n}` for the line with
  TAG, and says to run the command again only when each entry that it uses is the agent's own.
  Only the first such command of each agent in a session is refused: the record
  (`.sessions/stash-*.json`) has the session id and the payload's `agent_id`, when there is one.
  It is written before the deny, so a record that fails refuses nothing. When a fact stops the
  same call, its deny also gives the stash reason, and the stash record is written. A payload with
  no `session_id` or `conversation_id`, or with the session id `pi` from `pi`, is never refused.
- `after-shell` and `post-tool`: record one shell or tool result for the loop
  breaker and for the events of `stop`. Then they add the same news as
  `prompt`, and the load that `grok` holds. The third identical failure adds the nudge. The output is
  `{"hookSpecificOutput": {"hookEventName": EVENT, "additionalContext": TEXT}}` for
  `claude`, `codex` and `grok`, where EVENT is `hook_event_name`, else `hookEventName`.
  It is `{"additional_context": TEXT}`
  for `cursor`, and TEXT on stdout for `pi` and `opencode`. A payload with no command, or
  a command and no outcome, is not counted. The hook always exits 0.
- `subagent-start`: prints `{"hookSpecificOutput": {"hookEventName": "SubagentStart",
  "additionalContext": TEXT}}`, where TEXT is a load of 300 words with no helper of its own
  session. It adds the `agent_id`, the checkout (`cwd`, when it is not the parent's) and that
  checkout's HEAD to the record of the call: the record that a background launch named, else the
  oldest call of the session for that `agent_type` with no helper yet. A resume (SendMessage)
  starts the same `agent_id` again with no call: it sets `"ended": false` on the record of that
  `agent_id` while the record's `checkout` is there. When no record and no call fit and `cwd` is a
  checkout of the project named `agent-<agent_id>`, as Claude Code names the worktree of an
  isolated helper (`.claude/worktrees/agent-<agent_id>`), it adds a record with `call` set to the
  `agent_id` and no `about` or `task`. A plain helper runs in the parent's checkout, which can be a
  linked worktree on the owner's own branch, so it gets no such record. Then, in its own error
  guard, it fills the open card that holds the call of that record or that `agent_id`: `helper`,
  `kind`, and on the first start `checkout` (the helper's own checkout, else the `cwd` of the
  payload, else the parent's), `branch` and `base`, with the history line "helper started", or
  "helper started again" after an end. The start is the first when no "helper started" line came
  after the newest "helper called" line, so a background launch that named the helper first does
  not count. The `## Board` of this load shows only the card of this helper and the card that it waits
  on (`blocked_on` of kind `card`), under `## Board (your card)`.
- `helper-call` (Claude Code `PreToolUse`, matcher `Agent|Task`) and `subagent-stop` (Claude Code
  `SubagentStop`): print nothing and exit 0, so they never allow, deny or stop anything. They give
  up after 2.5 seconds. `helper-call` adds a record to `.sessions/helpers/open.json`: a JSON list
  of objects with `call` (the `tool_use_id`), `session`, `kind` (`subagent_type`), `about` (the
  `description`, at most 12 words), `task` (the prompt, at most 60 words), `started_at` (Unix
  seconds), `parent` (the parent's `cwd`), `agent`, `checkout`, `base`, `branch` (the branch of
  `checkout` at the start, from the git files), `told` (the sessions
  whose load named it) and `transcript` (the helper's own transcript, set by `subagent-start`:
  `agent_transcript_path` when it is in the folder of `transcript_path`, else
  `<transcript_path without .jsonl>/subagents/agent-<agent_id>.jsonl`), and `ended` (true after
  an end event that kept the record, below). A reader leaves out a
  field that it does not know, so a record of a later build is still read. It skips a record
  with a field of the wrong type (such as `"kind": null` or a `started_at` that is not a finite
  number) or with a NUL in a path, and the next write leaves it out. Each text field is
  masked and made one line before it is written. The file
  holds at most 50 records, under the lock `.sessions/helpers/.lock`. Each write leaves out a
  record with `"ended": true` whose `checkout` is not there. `subagent-stop` removes the
  record of that `agent_id`. `after-shell` on the `Agent` tool removes the record of the call, or,
  for `"status": "async_launched"`, adds its `agentId`. When the record's own `checkout` is still
  there, these two set `"ended": true` in place of the removal. `stop` removes the calls of its turn with
  no helper, and each record that its session's load named whose checkout is not there.
  After the record, in its own error guard, `helper-call` writes the card of the helper (section
  2, Cards). A card id in brackets in the `description`, such as `[c-a3f0b1] Build the API`, names
  an open card: the helper joins it, and it moves to `doing` with `agent` set to this tool,
  session, `subagent_type` and `tool_use_id`. With no id, with the id of a `done` or `dropped`
  card, or with the id of a card that a helper with no end holds, it makes a card with
  `source: hook`, `state: doing`, and the `description` (without the id) as its title; a card that
  a helper holds then gets the history line "a second helper was started for this card: card
  c-xxxxxx". A call heard twice makes one card. `subagent-stop`, and `after-shell` on the result
  of a call that was no background launch, add the history line "helper ended" to the open card
  of that helper; its state stays, except for the one move of the tool (section 2, Cards), which
  reads the helper record as it was before this end. For a background launch, `after-shell` sets
  the `helper` of the card from `agentId`.
- The load adds one `- [helper]` line under `## Live work` for each of the 3 newest records (with
  the count of the others) whose `started_at` is in the last 24 hours, or whose own checkout still
  holds uncommitted changes or commits since `base`, on HEAD or on the record's `branch`, that no
  `main`, `master`, `dev` or `develop` ref (local or `origin`) holds. An edit of a tracked file
  counts whatever its name. The refs of the checkout's own branch do not count, and for a
  `base` that git does not know, or for no `base`, it counts the commits that those refs do not
  hold. That count can be too high until the work lands. A count that git cannot give even so is
  unknown: the line says that the commits could not be counted, and the load keeps the record. A
  record whose `transcript` file exists and has a file time older than 30 minutes ended, as a
  record with `"ended": true` did: it is named only while its checkout holds such work, and its
  line says that it ended. The load reads only that file time. It reads the checkouts of at most 3
  records that are past 24 hours, ended or quiet, newest first. When git answers in time and such a
  checkout holds no such work, the load removes the record if it ended or is past 24 hours. It is
  inside the frame of stored notes, because the text came from an agent. A load for `compact` or
  `reload` puts the records of its own session first, says "started by this session" on their
  lines, and does not add its session to their `told`, so its next stop does not end them. The load
  of a helper (`subagent-start`) leaves out the records of its own session, which are its siblings.
  A helper that holds an open card starts its line with `card c-xxxxxx`, before its quoted
  `about`. When the card's title is that `about`, as for a card that the helper call made,
  `## Board` names that card with `(title under Live work)` in place of its title; else it prints
  the card's title.
- The load adds ``## Board (open cards; `memory board` shows all)`` inside the frame, after
  `## Live work` (or first in the frame), when a card is open. It has at most 6 lines with the
  heading, and at most 120 words: the `blocked` cards (newest move first), then the `doing` cards
  (those of this session first), then one line with the first 2 cards of `next`, then one line
  with the count of the `backlog` and of the open cards not shown. A line is left out when it
  would pass a limit. Done and dropped cards do not load. Each line has the state (and what a
  blocked card waits on), the short id, the quoted title (cut at 200 characters), who holds it
  and where, and the badges
  "helper ended" (the newest hook line says so) and "no agent at work" (a `doing` card of another
  session that has no marker in `.sessions/live/`). "maybe finished 3d ago" stands in place of
  these two (section 2, Cards), and the card keeps its place. Before it adds the section, the load makes the
  one move of the tool (section 2, Cards). A cut (`hookrun.CUT_ORDER`) drops `## Board` after
  `## Short-term` and before `## Pinned`.
- `prompt` and `after-shell` also write the marker in `.sessions/live/` for this session and
  checkout. `stop` removes the markers of its session, except for the stop of a subagent. Before
  it removes them, it adds each other checkout that they name to `helpers` in
  `.sessions/<session>.json`: a map from the checkout path to a hash of the work seen there at the
  last capture check, empty before the first. A Claude Code subagent with its own worktree writes
  such a marker. The capture check reads at most 8 of these checkouts that still exist.
- `memory board` reads the open cards in `board/`, the newest done cards in `board/done/`,
  `.sessions/helpers/open.json`, the markers in
  `.sessions/live/` and `notes/status.md`, and writes no file. Each card is a row of the group of
  its state; done and dropped cards are in Done. A card that holds a helper takes the row of that
  helper, with the card's title and the helper's checkout, branch and work. Next and Backlog list
  the cards (by `rank`) before the lines of the status note. Done shows the cards that moved to
  done or dropped since the newest session started (the largest `clock` in
  `.sessions/<session>.json`), and at most 5 more, newest first, and says how many it left out;
  `--all` shows all. The row of a session at work takes the title and the short id of the `doing`
  card that this session holds (the card then has no row of its own); with no such card it has no
  title, only its holder line. It leaves out a marker older than 30 minutes, and does not
  remove it. It shows a record that ended, or whose `started_at` is older than 24 hours, only while
  git says that its own checkout holds commits since `base` that no landing ref holds, or
  uncommitted changes, or while git gives no answer, or while its folder is there but is not a
  checkout that `git worktree list` names. It runs no git in such a folder. It reads the checkouts
  of at most 12 records, newest first. The whole command, with the search for the project and its
  checkouts, has a budget of 5 seconds (`deadline.COMMAND_BUDGET`). The first 8 lines of the status
  note that the load would show (no title, no blank line, no line that starts with `<!--`) are
  Next, and the other lines are Backlog. Each stored text (an id, a type, a title, a line of the
  note, a branch) is masked and made one line, and is cut at 200 characters with `...`. A marker
  whose text holds a NUL is left out. `--agent WHO` keeps the helper rows whose id starts with WHO
  or whose type is WHO; only `--agent lead` keeps the session rows, and an empty WHO is refused.
  `--agent TOOL` (a name of `memory hook --agent`) keeps the rows whose card names that tool.
  `--session ID` keeps the rows whose card or helper record names that session, and the row of a
  session at work whose marker is that session's. `--json` prints an object with `project`, `memory`, `filters` (`agent`, `session`, `here`, `all`), `groups` (`key` and
  `title`, in print order: `doing`, `blocked`, `next`, `backlog`, `done`), `counts` (the rows of
  each group before the filters), `complete` (false when a checkout or a helper was not read, or
  when git gave no answer before the board began) and `rows`. Each row has `group`, `holder`
  (`helper`, `session`, `none`, or `""` for a line of the status note or a free card), `agent`
  (the helper id, the session id of a card, or the session key of the marker), `kind`, `title`,
  `checkout` (the resolved real path, the same form for a helper and a checkout, or `""`),
  `branch`, `badges` (a list of text for a person, not a contract), `card` (the short id, or
  `""`), `commits` (the helper's commits that no landing ref holds, or null when they were not
  counted; always null for a `session` or `none` row), `files` (the changed file names, or null
  when git did not read them), `work_known` (true when git read the checkout and, for a helper,
  counted its commits), `tool` (the tool that the card names, or `""`), `session` (the session id
  of the card's holder or of the helper's parent, or `""`) and `state` (the stored state of the
  card, or `""`).
- `pre-compact`: holds a load for the next tool result or stop. Cursor and Grok Build run it.
- `pre-commit`: exits 1 only when a staged path is `memory-bank`, `.memory-path`
  or inside the memory folder. Else it prints each stored trap (up to 3) that matches
  the staged files on stderr, each on one line labelled as data, and exits 0. A problem in the
  memory never stops a commit.
- `post-checkout`: makes the `memory-bank` link and the adapter files in a new worktree.
- `pre-push` and `post-merge`: run the same auto-tidy step as `session-start`.
  `post-commit` does the same, for a hook that 0.3.1 wrote.
  They do not count as a session start. The tidy command prints nothing
  (including when the interpreter lacks cairnkit). They always exit 0. With no
  memory folder the tidy does nothing. The tidy
  command's shell bounds hung process start to 3 seconds when
  `timeout`, `gtimeout`, or `perl` is on `PATH` (stock macOS has `perl`).
  The perl command runs in a group that discards output, so the shell's
  alarm line is not printed. Without any of those the start is unbounded.
  Once cairnkit is running, an in-process budget of 3 seconds stops a
  slow tidy and leaves the memory as it is. A held tidy lock can add up to about
  three seconds to a push or a merge before that budget stops the wait.
  `git push --no-verify` skips the pre-push hook, as git does for every
  pre-push hook. Before the gate they only report. After the gate they retire.
  The same lock, and the same retire id, keep one retire when a session start
  runs at the same time.

### Loop breaker

`<memory>/.loop-breaker.json` stores `command` and `streak`. It is safe to
delete. A pass or a different command resets the streak. The third identical failure
makes `after-shell` add the nudge when an adapter can see the failure, and `stop`
shows it while the streak stands. The nudge says to stop retrying, find the cause,
search the memory, or ask the person.

| Agent | Sees a command failure |
|---|---|
| Claude Code | Yes. `PostToolUseFailure` runs `memory hook after-shell`. `PostToolUse` fires only on a success. |
| Codex | Yes. `PostToolUse` fires for each result. The exit code is in the session log that the hook names. With no record there, the outcome is unknown. |
| Cursor | Yes. `postToolUseFailure` and `postToolUse` run `memory hook after-shell`. |
| Grok Build | The same events as Claude Code. Not checked in a real run. |
| Pi | Yes, for `bash`, from `tool_result`. Not checked in a real run. |
| OpenCode | Yes, for `bash`, from `tool.execute.after`. Not checked in a real run. |
| Generic | No per-command hook, so it cannot report a command. `stop` still shows the nudge when a failure was recorded another way. |

## 8. Install record and update receipt

These files are in the uv tool environment (`uv tool dir`/`cairnkit`), not in
the memory folder.

- `uv-receipt.toml`: written by uv. The tool reads
  `tool.requirements[]` for the entry whose `name` is `cairnkit` (or the old
  `project-memory`). Its `editable`, `directory` or `git` value is the source.
  `tool.entrypoints[]` with `name = "memory"` gives the installed command.
- `cairnkit-install.json`: written by `memory update` after each install. An
  older install has `project-memory-install.json`; it is read when the new
  file is missing.

```json
{"source": "git+https://github.com/matthewpergolski/cairnkit@v0.2.0", "commit": "<40 hex>", "version": "0.2.0", "installed_at": "2026-10-25T09:00:00+00:00"}
```

It keeps the URL as given, also a user name or token in it, because `memory update`
fetches with it. When the update found a release tag, `source` is `git+<url>@<tag>`. When the
remote has no release tag, `source` is `git+<url>` with no tag. The record
counts only when its source is the current source and its version is the
running version. Parsing the record and parsing the current source give the
same source. A pin on the uv receipt does not make them different.

The channel is in `$XDG_CONFIG_HOME/cairnkit/channel`, else
`~/.config/cairnkit/channel`. It holds `stable` or `dev`. `memory update --channel`
writes it. With no file, an install pinned to `@dev` is on `dev`, and any other
install is on `stable`.

The user cache is `$XDG_CACHE_HOME/cairnkit`, else `~/.cache/cairnkit`:

- `update-check.json`: the last update check (`checked`, `source`,
  `installed`, `newer`, `from`, `to`, and `failed` after a failure). It is
  fresh for one day, or one hour after a failure. With `failed`, `newer` does not
  count. In `source`, the user name
  and password of a URL are replaced by `***`.
- `update-notice.json`: the last update notice that a load showed. It holds
  the notice to once per version pair. It holds no user name or password.
- `build-compare/<16 hex of the repo path>.json`: the last answer of the
  compare with another build of the same version (`key`: the repo, the memory
  folder, the recorded commit, the running commit, the guard patterns and
  the scope of the comparison; `differs`). A different key compares again.
  If Git cannot list all worktrees in time, a load can still compare the
  current checkout and shared Git hooks. If the root lookup or the local
  comparison times out, the load skips the refresh notice and saves no answer.
  `memory check` and `memory status` need the full list. They ask you to retry
  if discovery, the hook or build lookup, or the comparison times out.
  A timeout in the separate history search does not affect this comparison.
  Other comparison errors show the line and save no answer.
- `not-landed/<16 hex of the git folder path>.json`: answers of auto-tidy, so that the next run
  does not ask Git again (`repo`: the git folder; `pairs`: a list of `"<commit> <commit>"`).
  A pair says that the work of the first commit is not in the second one, which is the tip of a
  main line. Both are full commit ids, so a branch or a main line that moves is asked again.
  Only this "no" is kept. An answer is not kept when Git failed or ran out of time.
  All worktrees of a repo share the file. When two programs save at the same moment, one of them
  can lose its answers, and the next run asks again. The file holds at most 1000 pairs. When it
  is full, the pairs that the saving run did not use go first. A file that cannot be read, or that
  names another repo, holds no answers. An entry of the list that is not a pair is left out.
  In a shallow clone, or with a grafts file, no answer is kept or used, because a later fetch can
  show more history for the same commits. Other Git changes can also turn a "no" into a yes with
  the same commits: merge, diff or attribute settings, replaced commits, or a newer Git. Then the
  tidy can see a landed branch as open until the branch or that main line moves. To ask at once,
  delete the file.
- `wheels/<12 hex of the environment path>/install-*/<wheel>`: the wheel that
  the uv receipt points to after `memory update`.
- `wheels/update.lock`: the lock that one update holds from the check to the
  end.
- `cursor-plugins/` and `pstack-latest.json`: the pstack skills check.
- `pstack-catalog.json`: how many pstack skills the last-seen source had
  (`count`, optional `skills` names, `checked`). Written by
  `memory skills install pstack`. `memory skills status` uses it for the
  installed/available skill counts per tool.

User-level skill markers (not in the memory folder; under
`~/.codex/skills/.pstack/`, `~/.cursor/skills/.pstack/`,
`~/.config/opencode/skills/.pstack/` (or `$OPENCODE_CONFIG_DIR/skills/.pstack/`),
`~/.pi/agent/skills/.pstack/` (or `$PI_CODING_AGENT_DIR/skills/.pstack/`), or
`~/.grok/skills/.pstack/` (or `$GROK_HOME/skills/.pstack/`)):

- `install.json`: written by a Codex/Cursor/OpenCode/Pi/Grok Build copy
  install. Fields include `name`, `version`, `commit`, `source`, `skills`
  (every skill folder this install owns), `catalog` (how many skills the
  source had), and `installed_at`. A Codex or OpenCode install also records
  `agents` (the agent names it owns) and `harness` (`codex.md` or
  `opencode.md`). A same-named folder that was skipped stays
  off `skills` until `memory skills install pstack --adopt` (or `--all`)
  replaces it. These flags never replace an agent file outside the install.
- `LICENSE`: a copy of the pstack license from the source.
- `codex.md` or `opencode.md`: the translation doc for Codex or OpenCode.
  Agents for those tools live in `~/.codex/agents/` or the OpenCode config
  `agents/` folder. Codex uses `$CODEX_HOME` in place of `~/.codex` when set.

## 9. Checks

`memory check` reports:

- a line that is not valid JSON, a missing field, or a value that is not allowed;
- a duplicate fact id;
- text longer than 2000 characters (400 for `kind` `rule`);
- text that looks like a secret (keys, tokens, passwords, private keys, payment keys,
  bearer tokens, named secrets such as `CRON_SECRET=`, secrets in URLs) in any field, a damaged
  line or `config.toml`. Each read masks it as `[secret: NAME]`. It stays on disk until a purge,
  and `memory repair` does not settle it;
- a change to an unknown fact;
- `superseded_by` or a link to an unknown fact;
- the current `held_by` of a promoted fact, when it does not exist here or in the history of any
  branch. `memory change ID --status active` clears it;
- a missing, broken or wrong `memory-bank` link, or a real folder in its place, in any checkout.

A file in `board/` or `board/done/` that is no card (section 2, Cards), with the reason, is a
warning: the board and the load skip it, and nothing else reads it. A hook's check reads only
`board/`. A `board/` or `board/done/` that is a link, or that a link leads to, is a warning too:
the tool reads and writes no card through a link, so the board shows no card.

A writer name that differs from the file name is a warning, not an error.
So is an active rule fact that `AGENTS.md`, `CLAUDE.md` or `CLAUDE.local.md`
already says in the same words. So is a line with a secret shape in `notes/`, `branches/`, the `.memory-old` copy or `proposals/`,
and a fact that holds a plain word from a `.env` file. One distinct line is one warning, at the note,
and the warning names its copies. In these files, one plain word under a label or from a `.env` file
is a `note:` line, with no exit code. A worklist row is read by its strings, not its JSON.
`--strict` makes each warning an error. If a note in `notes/` triggers only the `assigned secret`
warning, change any real secret where it was issued and remove it from the note. If the line
only describes a setting, put the name alone on one line and the sentence on the next.
A value in git history or in
Claude Code's own memory is a note and sets no exit code, because this tool does not change
either one.
