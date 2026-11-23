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
