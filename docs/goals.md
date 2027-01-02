# The goal

Read this page first. It is the standard for each feature, review and
proposal. The README describes what the tool does today. When the README
disagrees with this page, that is a gap. It is not a reason to change the goal.

cairnkit must just work with any coding agent, and it must be pleasant for the
agent and the developer. The developer talks to the agent and uses their
skills, such as pstack. The tool brings the memory and makes the agent use it.
Things are remembered, forgotten and tidied with no work from the developer.
If the developer must do this work, there is no reason to use the tool.

The memory is personal. It belongs to one developer, and each project has its
own memory, which the developer can move wherever they want. The tool does not
share a memory, or an enforcement of a memory, with other contributors. The tool
does not write either one to a tracked file.

## How memory must work

1. **Capture.** The agent writes a fact with `memory add` when something
   significant happens: a decision, a mistake, a correction, a surprise, or a
   failure and what fixed it. It does not capture routine steps or text that git
   or the code already holds. Each fact stays in the history. The tool sees
   events, such as a failed command or a revert, and names the event to the
   agent. The tool writes no text that loads.
2. **Load.** Rules and pinned facts always load. All other facts compete for a
   word budget. A fact about the work in progress ranks higher, and a newer fact
   ranks before an older one. With no signal about the work, one third of the
   budget keeps one place for each area. The oldest fact of the area holds that
   place, so a busy area cannot crowd it out. It can still miss the load when there
   are many areas (the places run out, and they go in rank order, newest first) or when
   the area has a trap (the trap holds the place). A fact that
   does not fit is not forgotten. It stays searchable, and it comes back when its
   area is in use.
3. **Refine.** The agent replaces, ends, links or pins a fact when it learns more.
   This is never a required step. A fact that nobody refines stays eligible.
4. **Forget.** A fact stops loading only because of a recorded event, or because it
   loses its place in the word budget. These are the events: a newer fact replaced
   it, the agent marked it wrong or ended it, its end date passed because the agent
   set one, its branch is confirmed merged, or it is a short-term note and its source
   file is gone. A long-term fact whose source file is gone does not end. The load
   names it to the agent, and the agent decides. The clock alone ends nothing, and
   neither does silence from the agent, so a vacation changes nothing. The archive
   keeps each ended fact. Only `memory purge` deletes data.

Each step must also work inside a long session, because good memory makes
sessions longer. Do not assume a session start or a session end comes soon. The
agent writes and refines during the session. Memory survives a compaction, and
the agent hears what changed in the memory since it last loaded.

[The test record](forgetting-tests.md) holds the evidence for these steps and
its limits. The tool supports each type of memory in
[Memory types](../README.md#memory-types): archive, long-term, short-term, episodic and
semantic.

## How to judge a change

**If the developer must act, the feature is not finished.** Also:

- Setup is one step, once per project.
- The agent decides the judgment cases. A queue that a person must review is not
  a fix.
- Capture must be selective, and it must not lose what is important. Do not fix
  bad memory by turning capture off. Fix what the agent is prompted to capture,
  or fix what loads.
- Do not end a fact because of its age. Do not add a clock in another form, such
  as active days or a count of loads.
- Each agent gets the same result. A feature for only some agents is not
  finished.
- A problem in the memory must not stop unrelated work, such as a commit.
- Look for secrets at capture, because only `memory purge` can remove one.
- A rule in memory can only ask. A behavior that must never happen needs a
  check that fails, such as a git hook.

Forgetting needs no approval, because a retired fact stays in the archive and
can come back. A value that looks secret is masked at each read, and the rest of
the fact stays readable. The agent can replace that fact and purge the old record
by itself. The agent asks the developer only when a decision is consequential: a
purge of anything else,
because it deletes data for good, or overruling a stated fact in a way that
changes what an agent does. A new fact that only disagrees stays beside the
old one.

The tool cannot force a model to obey. It has four controls:

- It puts the memory in the session at the start.
- It adds news during the session, where the agent tool allows this.
- It can send the agent back once at the end.
- A git hook can refuse what a script can check.

## Where it falls short today

Each row is a defect, not a design choice. Do not use a section below to argue
that a manual step is intended. This list holds the known gaps and may not be
complete. Remove a row in the change that fixes it.

| Goal | What happens today |
|---|---|
| Setup is one step | Codex asks for its own trust step. The developer approves the hooks once with `/hooks`. `memory init` and `memory status` say so only after Codex has run a session. Codex does not record the approval in a place the tool reads, so `memory status` keeps the line while Codex is in use. |
| Setup is one step | When git tracks an adapter file, the tool writes nothing there and prints the hooks to add by hand. When `core.hooksPath` names a folder outside the repo's git folder and git is older than 2.54, the git hooks do not run, and `memory check` says so. An older git ignores `hook.*` config, so a repo connected under a newer git also runs no memory hook when an older git makes the commit, and the tool cannot see that. |
| Any agent | A tool with no adapter gets the memory only when someone connects it by hand with the commands of `memory hooks install --agent generic`, or tells the agent to run `memory load`. |
| Any agent | Real-agent behavior is not tested beyond this: a real Claude Code run answered from memory, and its failure hook fired. A live Grok Build CLI test worked. Hooks were checked against Grok Build 1.0.104. Claude Code, Codex, Cursor CLI, Grok Build, Pi and OpenCode 2 showed a [Thoughts](thoughts.md#where-it-was-tested) reminder in the real tools with a scripted model. That does not show what a real model does with it. On Grok Build 1.0.104, `grok -p` exits with "Not signed in" before a hook runs when nobody is signed in. In OpenCode 1.18.32, the load, the hooks and the stop check ran with a real model, but Thoughts did not run there. The Cursor desktop app had no real run. See [Supported agents](../README.md#supported-agents). |
| Each agent gets the same result | Grok Build reads only `systemMessage` from `SessionStart`, so a hook cannot add the memory to the context there. The memory reaches the model at the first tool result. A reply before the first tool has no memory. |
| Each agent gets the same result | Cursor adds no text at a prompt. News waits for its next `Shell`, `Write`, `Delete` or `Read` tool result. The load after a compaction waits for that result or its next stop. This comes from its public docs. No real Cursor run tested it. |
| Each agent gets the same result | A subagent gets a load at its start on Claude Code and Codex. The hook is also written for Grok Build, but nobody tested it. These stay unwired, so a subagent misses the memory unless its brief says to run `memory load`: Cursor, because its docs let `subagentStart` only allow or deny; Pi, because it has no built-in subagents; OpenCode, because its docs name child sessions and no plugin event for them. |
| Each agent gets the same result | The prompt that names new native memory notes reads only Claude Code's store. OpenCode has no per-prompt news. It hears news after a `bash` tool. |
| Each agent gets the same result | On a tool whose transcript memory cannot read (Cursor), a yes to "Promote ID to DRAFT?" approves nothing. The owner types `promote ID to DRAFT` instead, and the pending ask names those words. |
| Stored text is data | The tool knows that an agent wrote a rule only from the agent tool's environment markers. An agent tool with no marker still writes a rule that prints as an instruction. An agent's `told` claim binds when it is a near-verbatim copy of one sentence the owner typed, the label the owner picked (with the last sentence of its question), or an ask the owner approved in that session; for Claude Code, Codex, Grok Build, OpenCode and Pi the session's transcript must hold that evidence. Text that the owner pastes confirms a plain fact, so text that someone planted in the paste confirms a fact too; a rule from a paste needs one yes. A paste of the owner's own input (`❯ yes`) can approve an ask. A yes to a numbered list of asks approves each item, also an item that injected text put in the agent's message, up to 9 items. A change that waits for the owner's yes shows in each session of the memory until the owner answers it, for at most 14 days. A declined promotion stays declined for 365 days. The before-shell hook refuses an agent shell command that runs a hook by hand, changes an agent marker before `memory`, or writes into `facts/` or `.sessions/`. A same-user process, the agent's Edit or Write tool, or a command built to hide its shape can still forge the evidence, and an owner who says yes to a closing question that quotes injected text still gets a rule that binds. A `told` rule from an agent names that agent. An agent can end or replace a rule that binds, because the tool cannot prove what the owner said in the session. The tool prints a line at once and names the rule once in the next load, and the agent must tell the owner. A hand-edited fact file can claim anything. |
| Capture | A fact that the agent never writes is lost. A stop can make the agent answer, and it cannot make the agent write: "nothing is worth a fact" ends the check. This is an accepted risk in [the test record](forgetting-tests.md#accepted-risks). Pi in print mode has no later turn, so its check waits for the next run of that session. Grok Build 1.0.104 docs say a `Stop` block reaches the model. No signed-in run has shown that, so the check also waits for its next tool result. A session that ends first never hears it. |
| Capture | The check for what the owner stated reads English words in a prompt: Claude Code, Codex, Cursor, Pi and OpenCode. On a labelled set of 182 ordinary prompts and 60 statements, it gave 2 false fires and 1 miss. One author wrote the set. Grok Build 1.0.104's hook guide names no prompt text on `UserPromptSubmit`. No signed-in run has shown one. Grok Build and the generic adapter get only the check for changed work, once in a session. A statement after 600 characters of a prompt is not read. |
| Hands-off | A stop that carries no event can still block once, to give the load to Grok Build when no tool ran, or to Cursor after a compaction when no tool ran. These tools have no other way to add it. The generic adapter has only stop, so its news also arrives there. A health warning blocks like a health error, once, because `--strict` fails on it. A secret warning about a file that the session did not write does not block. The file time says which file the session wrote, so a file copied with its old time counts as old. A secret in a stored fact blocks once, also an old one, because a new shape can catch it. |
| Capture | Stop names a correction only when a hook sees the prompt: Claude Code, Codex, Cursor, Pi and OpenCode. Grok Build 1.0.104's hook guide names no prompt text on `UserPromptSubmit`, so it hears only about a lost file, and a file that the owner asked to remove costs it one block. The test reads English words in the prompt. It reads a request to remove a file from one clause, and the words must match the path: `remove scratch files` covers `scratch.txt` and not `.env.local`. A request in other words, such as `remove temp files` for `tmp.txt`, costs one block. A lost file is found by comparing the disk with the session start, so each agent hears it. A file inside a folder that git does not know at all is not seen, and neither is that whole folder, because it is most often build output. |
| Forget correctly | A wrong trap that nobody corrects keeps loading. An old trap with no signal can stay out of the load. Both are accepted risks in [the test record](forgetting-tests.md#accepted-risks). |
| Forget correctly | A rebase-merged or fetched branch with a local copy reads as open until that copy is deleted. A rebased or fast-forwarded branch with no local copy and a remote copy reads as open until the remote copy is gone. A squash that the base changed later reads as open too when it differs from a merge of the branch, such as after a conflict that somebody solved by hand, when it is older than the last 30 commits on those files, or with a Git before 2.38. A branch in another integration branch than the default branch, `dev` or `develop` reads as open. The tool does not ask the forge: a load has no network. A branch that came after its note and left before tidy saw it reads as unknown, and tidy names the note. So does a branch deleted with work that did not land. So does an old fact whose branch is already gone. A stale note on such a branch stays. A false end would be worse. False ends remain for a note written before the branch had a commit of its own: a branch deleted with work that did not land, and a memory moved to a new clone where the branch was never pushed. |
| No clock in another form | `auto_tidy = "auto"` only reports for the first 3 session starts and 7 days, the later of the two. This is a time gate on tidy. It does not read the age of a fact. A short-term note past its end date, or with a merged branch, leaves the load at once, because a reader computes that. A repeat of the same text and a short-term note whose source file is gone keep loading until the gate opens, because only tidy ends them. |
| A repo with notes before the tool | A tracked file that teaches the old layout keeps teaching it until an agent edits it, and a hook keeps running the old checker. The tool names each line and never edits it. A session start names a line in `AGENTS.md`, `CLAUDE.md` or `CLAUDE.local.md` once and says which one wins, so an agent that reads only the load still hears it. It reads no other file for this, and it knows the old paths and the old checker, not an old habit in other words. The worklist marks a repeat only when the words match. It does not mark the same rule in other words. |
| Forget correctly | A repeat in other words, in another case or with a plural loads twice until an agent settles the pair, because auto-tidy retires only the same text byte for byte. On the labelled set it catches 3 of 29 repeats with 0 false retires of 51, and 62 pairs go to the agent task, 24 of them repeats. The task lists at most 20 at a time and leaves out a pair with one swapped word or a change in numbers alone, so 1 labelled repeat of the 25 is not shown. A scan of a large memory gives each fact an equal share of 30000 comparisons, so it can miss a pair whose shared words are all common. See [the test record](forgetting-tests.md#results-near-repeats). |
| Forget correctly | A fact that the 0.3.1 miner wrote and that a later gate run accepted stays, because nothing proves who accepted it. |
| Load | Rules past 1000 words do not load, against "rules always load". The limit fills with rules that a person stands behind, then with agent data rules, so an owner rule is never held while a data rule prints. Inside a class, a rule with no check goes first, and then the newest. The load names up to 5 held ids and the command that prints them all (`memory load --budget 0`). `memory check` warns at 500 words, and all the presets together hold 368. The limit stops a pile of rules from filling each session. |
| The load never blocks | Under a git that does not answer, a load reads the branch from the git folder. With a HEAD that names no branch, it holds back the notes of other writers and says how many. Merged state and changed files are not read, so an ended note can still show and the rank has no signal about the work. A write stays under 5 seconds. Its similar and conflict checks are skipped, and it says so. |
| The load never blocks | With `skills_auto_update = true`, an update of pstack runs inside the session start and can pass the budget. A disk that hangs on a read is not covered: the budget limits git and locks. |
| Look for secrets | A bare word after `password is`, with no quote and no digit, reads as English, so it is stored unless a `.env*` file holds it. A phrase with spaces after a label has only its first word masked, unless it is in quotes. The tool reads `.env*` files only near the checkout root. A value that only a `.env*` file makes secret prints in clear in a clone with no such file, or after the file is removed, because the tool keeps no record of a value: a stored hash of a secret is a new risk. A value with a hard catch ends at the first load that sees it, if the agent follows the load's line: write a clean fact with `--supersedes`, then purge the old one. A plain word stays, and it prints in clear there too. Under a name such as `AWS_REGION`, `APP_VERSION` or `CLIENT_ID` that says what the value is, no value counts. A secret stays on disk until `memory purge` removes it, and `memory check` says so. A plain `.env` word in a fact is a warning, because no shape tells a secret from a word, and the fact can stay masked. A hit in `notes/`, `branches/`, `<repo>.memory-old` or `proposals/` is a warning too, and these files have no purge. One plain word under a label or from a `.env*` file is only a `note:` line in these files, so a real password that is one plain word in a note does not fail `--strict`. Git history keeps what was committed: `memory check` says so, and the tool does not rewrite history. The tool names a value in Claude Code's own memory and never edits that store. A token cut short by a torn line matches no shape, so `memory repair` prints only plain words from a torn line. |
| Enforce what must never happen | A standing wish, such as "Every PR must attach a demo video", has no "did this still happen" check. `--enforced-by githook:pre-push` reads as enforced because of the tool's own block, which never looks at the wish. `--enforced-by test:PATH` looks only for the file, and nothing runs it. `memory check` looks for the check of a `ci:`, `lint:`, `test:` or `githook:` rule by name. It does not prove that the check fails when the rule is broken. Another type of `enforced_by` stays as written. With a Python that is gone, the hooks do nothing else, and a memory folder inside the repo at a custom path is not refused. The attribution guard installs only when the memory holds a rule against AI attribution. Plain `memory init` adds no such rule. A git hook cannot see a pull request body, so a pull request footer has no check here. `git commit --no-verify` and `git push --no-verify` skip the guard, as git does for each hook. An AI commit from before the guard goes out with a count, and a trailer that another person committed is named, because the guard must not trap a person. The tool lists known names, so a new tool passes until it has a known shape, such as a dotted version. |
| No work for the developer | A memory moved away from both the project and its old place needs `memory init --path NEW_PLACE`, because the tool does not search the disk. A memory renamed to a name that is not its recorded name or the project's name needs the same command, and so do several copies with its id, because a copy can be an old backup. The load names each one for the agent. A memory or project moved before the first load of this version has no record, so the tool can only name a likely folder beside the project. The same holds for a plain folder with no git. |
| Each project has its own memory | A copied repo uses the first repo's memory until it takes a memory of its own. It hears this once, at its first load or add, and `memory check` says it each time. With the owner's old path gone, a move and a copy look alike, so a load gives the memory to neither. Each repo that sees the other on its record hears the memory's name, and `memory init` in one of them takes it. A copy moved away from both parent folders is not seen, so such a pair hears nothing and both write there. A new clone at the owner's old path reads as the owner. |
| Each project has its own memory | A project with no record and no `origin` that names an earlier place has no proof of an earlier name, so a memory left beside it under that name is not named. |
| A personal tool the owner can roll back | Under 0.3.1 a torn line stops each commit, also after a dev repair, because a repair keeps the bytes. So does a `repair` record or a `branch_tip`-only change that an earlier dev build wrote. The owner removes the line by hand. See [update.md](update.md#after-a-roll-back-to-031). |
| A repo with notes before the tool | `memory migrate --yes --untrack` stages the removal only in the checkout where it runs, and all checkouts share one memory, so the move changes each. From a worktree, the main checkout shows ` D memory-bank/status.md` until you run the printed `git -C MAIN rm -r --cached memory-bank`. The plan and the run print that command. |
| No work for the developer | When a newer tool exists, the load says "Tell the owner" once per version pair, and `memory status` always says it. Nothing installs the update by itself. |
