---
id: architecture
title: "Package architecture"
kind: service
status: implemented
summary: "The areas of the package, the imports between them, and the commands."
parent: cairnkit
sources:
  - src/cairnkit/adapters.py
  - src/cairnkit/autotidy.py
  - src/cairnkit/beforeshell.py
  - src/cairnkit/board.py
  - src/cairnkit/branchgate.py
  - src/cairnkit/candidates.py
  - src/cairnkit/cards.py
  - src/cairnkit/check.py
  - src/cairnkit/cli.py
  - src/cairnkit/clock.py
  - src/cairnkit/config.py
  - src/cairnkit/deadline.py
  - src/cairnkit/detect.py
  - src/cairnkit/discover.py
  - src/cairnkit/docs_asks.py
  - src/cairnkit/docs_cmd.py
  - src/cairnkit/docs_inventory.py
  - src/cairnkit/docs_maps.py
  - src/cairnkit/docs_pages_behavior.py
  - src/cairnkit/docs_pages_cairnkit.py
  - src/cairnkit/docs_pages_generic.py
  - src/cairnkit/docs_python.py
  - src/cairnkit/docs_script.py
  - src/cairnkit/docs_shape.py
  - src/cairnkit/docs_stop.py
  - src/cairnkit/docs_story.py
  - src/cairnkit/docs_story_page.py
  - src/cairnkit/docs_subjects.py
  - src/cairnkit/docs_view.py
  - src/cairnkit/enforcement.py
  - src/cairnkit/envsecrets.py
  - src/cairnkit/followups.py
  - src/cairnkit/forgery.py
  - src/cairnkit/githook.py
  - src/cairnkit/harness_local.py
  - src/cairnkit/helpers.py
  - src/cairnkit/hookrun.py
  - src/cairnkit/hooks_cmd.py
  - src/cairnkit/hygiene.py
  - src/cairnkit/ignore.py
  - src/cairnkit/init.py
  - src/cairnkit/install_source.py
  - src/cairnkit/instruction_files.py
  - src/cairnkit/instructions.py
  - src/cairnkit/landed.py
  - src/cairnkit/legacy.py
  - src/cairnkit/live.py
  - src/cairnkit/load.py
  - src/cairnkit/loopbreak.py
  - src/cairnkit/markers.py
  - src/cairnkit/mcp_server.py
  - src/cairnkit/memory.py
  - src/cairnkit/migrate.py
  - src/cairnkit/migrate_refs.py
  - src/cairnkit/native.py
  - src/cairnkit/not_landed.py
  - src/cairnkit/owner_evidence.py
  - src/cairnkit/paths.py
  - src/cairnkit/pending_asks.py
  - src/cairnkit/plainfile.py
  - src/cairnkit/presets.py
  - src/cairnkit/progress.py
  - src/cairnkit/project_adrs.py
  - src/cairnkit/pstack_bundle.py
  - src/cairnkit/ranking.py
  - src/cairnkit/reading.py
  - src/cairnkit/reads.py
  - src/cairnkit/refresh.py
  - src/cairnkit/repair.py
  - src/cairnkit/rule_notices.py
  - src/cairnkit/rules.py
  - src/cairnkit/rules_target.py
  - src/cairnkit/schema.py
  - src/cairnkit/scrum.py
  - src/cairnkit/secretscan.py
  - src/cairnkit/selection.py
  - src/cairnkit/session.py
  - src/cairnkit/signals.py
  - src/cairnkit/similar.py
  - src/cairnkit/skills.py
  - src/cairnkit/state.py
  - src/cairnkit/store.py
  - src/cairnkit/tidy.py
  - src/cairnkit/told_match.py
  - src/cairnkit/transcripts.py
  - src/cairnkit/transfer.py
  - src/cairnkit/update.py
  - src/cairnkit/usage.py
  - src/cairnkit/watched.py
  - src/cairnkit/writing.py
diagramLinks:
  a_cli: area-cli
  a_docs: area-docs
  a_hooks: area-hooks
  a_guards: area-guards
  a_load: area-load
  a_facts: area-facts
  a_tidy: area-tidy
  a_board: area-board
  a_rules: area-rules
  a_trust: area-trust
  a_setup: area-setup
  a_core: area-core
---

# Package architecture

Each box is an area of modules, named in `AREAS` in `src/cairnkit/docs_pages_cairnkit.py`. An arrow means that a module of one area imports a module of the other, at any depth in the file. A box opens a page that lists its modules.

```mermaid
flowchart TB
    a_cli["cli"]
    a_docs["docs"]
    a_hooks["hooks"]
    a_guards["guards"]
    a_load["load"]
    a_facts["facts"]
    a_tidy["tidy"]
    a_board["board"]
    a_rules["rules"]
    a_trust["trust"]
    a_setup["setup"]
    a_core["core"]
    a_board --> a_cli
    a_board --> a_core
    a_board --> a_facts
    a_board --> a_hooks
    a_board --> a_load
    a_board --> a_setup
    a_board --> a_trust
    a_cli --> a_board
    a_cli --> a_core
    a_cli --> a_docs
    a_cli --> a_facts
    a_cli --> a_hooks
    a_cli --> a_load
    a_cli --> a_rules
    a_cli --> a_setup
    a_cli --> a_tidy
    a_core --> a_hooks
    a_core --> a_load
    a_core --> a_setup
    a_core --> a_tidy
    a_core --> a_trust
    a_docs --> a_board
    a_docs --> a_core
    a_docs --> a_facts
    a_docs --> a_hooks
    a_docs --> a_load
    a_docs --> a_setup
    a_facts --> a_board
    a_facts --> a_core
    a_facts --> a_guards
    a_facts --> a_hooks
    a_facts --> a_load
    a_facts --> a_rules
    a_facts --> a_setup
    a_facts --> a_tidy
    a_facts --> a_trust
    a_guards --> a_core
    a_guards --> a_hooks
    a_guards --> a_load
    a_guards --> a_setup
    a_guards --> a_trust
    a_hooks --> a_board
    a_hooks --> a_core
    a_hooks --> a_docs
    a_hooks --> a_facts
    a_hooks --> a_guards
    a_hooks --> a_load
    a_hooks --> a_rules
    a_hooks --> a_setup
    a_hooks --> a_tidy
    a_hooks --> a_trust
    a_load --> a_board
    a_load --> a_core
    a_load --> a_facts
    a_load --> a_guards
    a_load --> a_hooks
    a_load --> a_rules
    a_load --> a_setup
    a_load --> a_tidy
    a_load --> a_trust
    a_rules --> a_core
    a_rules --> a_hooks
    a_rules --> a_load
    a_rules --> a_setup
    a_rules --> a_tidy
    a_rules --> a_trust
    a_setup --> a_core
    a_setup --> a_docs
    a_setup --> a_facts
    a_setup --> a_hooks
    a_setup --> a_load
    a_setup --> a_rules
    a_setup --> a_tidy
    a_setup --> a_trust
    a_tidy --> a_core
    a_tidy --> a_facts
    a_tidy --> a_load
    a_tidy --> a_rules
    a_tidy --> a_setup
    a_tidy --> a_trust
    a_trust --> a_core
    a_trust --> a_facts
    a_trust --> a_hooks
    a_trust --> a_load
    a_trust --> a_rules
    a_trust --> a_setup
```

## Commands

| Command | What it does |
|---|---|
| `memory init` | make the memory folder and link it into each checkout |
| `memory migrate` | fold a prose memory folder (memory-bank) into the memory |
| `memory preset` | list, show or add rule presets |
| `memory preset list` | list the presets |
| `memory preset show` | print the rules of a preset |
| `memory preset add` | add the missing rules of presets to this memory |
| `memory skills` | check pstack or install skills for your agent tools |
| `memory skills status` | say which tools have pstack, and which version |
| `memory skills install` | install pstack or scrum at user level (plan without --yes) |
| `memory update` | install the newest memory from its source |
| `memory status` | say the version, the source, and what needs an update |
| `memory instructions` | print or write the rules block for agents |
| `memory add` | write a new fact |
| `memory change` | change the status or links of one or more facts |
| `memory keep` | make a short-term fact long-term |
| `memory purge` | remove a fact for good (secrets only) |
| `memory repair` | settle bad lines and a bad config that `memory check` names; deletes no fact |
| `memory check` | check facts, links and secrets |
| `memory hooks` | connect memory to agent tools and git |
| `memory hooks install` | install the hooks |
| `memory hooks uninstall` | remove the hooks |
| `memory mcp` | serve read-only project memory over MCP on stdio |
| `memory load` | print the facts for this session |
| `memory board` | show what the agent and its helpers work on, what waits and what is left |
| `memory card` | list the board, add a card or move one |
| `memory card list` | show the default board |
| `memory card add` | write a new card (default: in next) |
| `memory card start` | doing now, held by you and this checkout |
| `memory card next` | first in next, and free |
| `memory card backlog` | back to the backlog, and free |
| `memory card show` | print one card and its history |
| `memory card block` | the card waits for something |
| `memory card done` | the work is done |
| `memory card drop` | the work will not be done |
| `memory show` | print one fact and its history |
| `memory tidy` | list clean-up changes that need a decision |
| `memory search` | find facts, then note lines, by words |
| `memory export` | print this project's facts as dated lines, to paste into another assistant |
| `memory import` | add facts from an export, another assistant's answer, or Claude Code's notes |
| `memory docs` | write a Nessa Docs atlas (docs/state) for this project |
| `memory docs story` | list the subjects and their stories, or print one subject's shape and a brief |
| `memory docs save` | check a story against the shape and record its fingerprint |
| `memory docs forget` | drop the saved record of one story; the story file stays |
