---
id: architecture
title: "Package architecture"
kind: service
status: implemented
summary: "CLI entry points and the main cairnkit modules."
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
  - src/cairnkit/memory.py
  - src/cairnkit/migrate.py
  - src/cairnkit/migrate_refs.py
  - src/cairnkit/native.py
  - src/cairnkit/owner_evidence.py
  - src/cairnkit/paths.py
  - src/cairnkit/plainfile.py
  - src/cairnkit/presets.py
  - src/cairnkit/progress.py
  - src/cairnkit/ranking.py
  - src/cairnkit/reading.py
  - src/cairnkit/refresh.py
  - src/cairnkit/repair.py
  - src/cairnkit/rule_notices.py
  - src/cairnkit/rules.py
  - src/cairnkit/rules_target.py
  - src/cairnkit/schema.py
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
  - src/cairnkit/writing.py
diagramLinks: {}
---

# Package architecture

The `memory` / `cairnkit` CLI dispatches into command modules. Shared helpers sit under library modules. Facts live outside the repo and are linked in as `memory-bank`.

```mermaid
flowchart TB
    CLI[cli] --> Commands[command modules]
    CLI --> Library[library modules]
    Commands --> autotidy[autotidy]
    Commands --> board[board]
    Commands --> check[check]
    Commands --> docs_cmd[docs_cmd]
    Commands --> followups[followups]
    Commands --> hookrun[hookrun]
    Commands --> hooks_cmd[hooks_cmd]
    Commands --> init[init]
    Commands --> instructions[instructions]
    Commands --> load[load]
    Commands --> migrate[migrate]
    Commands --> migrate_refs[migrate_refs]
    Commands --> presets[presets]
    Commands --> reading[reading]
    Commands --> refresh[refresh]
    Commands --> skills[skills]
    Commands --> tidy[tidy]
    Commands --> update[update]
    Commands --> writing[writing]
    Library --> adapters[adapters]
    Library --> beforeshell[beforeshell]
    Library --> branchgate[branchgate]
    Library --> candidates[candidates]
    Library --> cards[cards]
    Library --> clock[clock]
    Library --> config[config]
    Library --> deadline[deadline]
    Library --> detect[detect]
    Library --> discover[discover]
    Library --> docs_asks[docs_asks]
    Library --> docs_inventory[docs_inventory]
    Library --> docs_maps[docs_maps]
    Library --> docs_pages_behavior[docs_pages_behavior]
    Library --> docs_pages_cairnkit[docs_pages_cairnkit]
    Library --> docs_pages_generic[docs_pages_generic]
    Library --> docs_python[docs_python]
    Library --> docs_script[docs_script]
    Library --> docs_shape[docs_shape]
    Library --> docs_stop[docs_stop]
    Library --> docs_story[docs_story]
    Library --> docs_story_page[docs_story_page]
    Library --> docs_subjects[docs_subjects]
    Library --> docs_view[docs_view]
    Library --> enforcement[enforcement]
    Library --> envsecrets[envsecrets]
    Library --> forgery[forgery]
    Library --> githook[githook]
    Library --> harness_local[harness_local]
    Library --> helpers[helpers]
    Library --> hygiene[hygiene]
    Library --> ignore[ignore]
    Library --> install_source[install_source]
    Library --> instruction_files[instruction_files]
    Library --> landed[landed]
    Library --> legacy[legacy]
    Library --> live[live]
    Library --> loopbreak[loopbreak]
    Library --> markers[markers]
    Library --> memory[memory]
    Library --> native[native]
    Library --> owner_evidence[owner_evidence]
    Library --> paths[paths]
    Library --> plainfile[plainfile]
    Library --> progress[progress]
    Library --> ranking[ranking]
    Library --> repair[repair]
    Library --> rule_notices[rule_notices]
    Library --> rules[rules]
    Library --> rules_target[rules_target]
    Library --> schema[schema]
    Library --> secretscan[secretscan]
    Library --> selection[selection]
    Library --> session[session]
    Library --> signals[signals]
    Library --> similar[similar]
    Library --> state[state]
    Library --> store[store]
    Library --> told_match[told_match]
    Library --> transcripts[transcripts]
    Library --> transfer[transfer]
    Library --> usage[usage]
    memory --> store
    load --> memory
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
| `memory skills` | check or install the pstack skills for your agent tools |
| `memory skills status` | say which tools have pstack, and which version |
| `memory skills install` | install or update pstack at user level (shows the plan without --yes) |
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
| `memory load` | print the facts for this session |
| `memory board` | show what the agent and its helpers work on, what waits and what is left |
| `memory card` | add a card to the board, or move one |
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
