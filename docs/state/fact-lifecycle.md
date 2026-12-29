---
id: fact-lifecycle
title: "Fact lifecycle"
kind: statechart
status: implemented
summary: "Each value of `schema.STATUSES` and the code that moves a record between them."
parent: cairnkit
sources:
  - src/cairnkit/schema.py
  - src/cairnkit/autotidy.py
  - src/cairnkit/legacy.py
  - src/cairnkit/presets.py
  - src/cairnkit/state.py
  - src/cairnkit/tidy.py
  - src/cairnkit/writing.py
  - src/cairnkit/docs_pages_cairnkit.py
diagramLinks: {}
---

# Fact lifecycle

The states are the values of `schema.STATUSES`, and `purged`. Each arrow is a row of a table in `src/cairnkit/docs_pages_cairnkit.py`, and a repo test fails when a row and the code disagree. Any state but purged is each value of `schema.STATUSES`: `active`, `superseded`, `expired`, `wrong`, `promoted`. A read time arrow is worked out each time a record is read, and not stored.

```mermaid
stateDiagram-v2
    state "active" as s_active
    state "superseded" as s_superseded
    state "expired" as s_expired
    state "wrong" as s_wrong
    state "promoted" as s_promoted
    state "purged" as s_purged
    state "Any state but purged" as g_schema_STATUSES
    [*] --> s_active: memory add
    [*] --> s_active: a preset rule
    s_active --> s_superseded: memory add --supersedes
    [*] --> s_active: the owner approves an agent rule
    s_active --> s_superseded: its told copy replaces it
    s_active --> s_superseded: tidy: duplicate
    s_active --> s_superseded: tidy: replaced in words
    s_superseded --> s_superseded: tidy: chain to the newest
    s_active --> s_expired: tidy: one-time approval landed
    s_active --> s_expired: tidy: pinned and ended
    s_active --> s_expired: auto retire: ended or file gone
    s_active --> s_superseded: auto retire: exact repeat
    s_active --> s_expired: a fact the 0.3.1 gate wrote
    s_active --> s_expired: purge of a damaged line that ended it
    s_active --> s_expired: read time: end date or merged branch
    s_expired --> s_active: memory keep (read-time expiry only)
    g_schema_STATUSES --> s_active: memory change --status
    g_schema_STATUSES --> s_superseded: memory change --status
    g_schema_STATUSES --> s_expired: memory change --status
    g_schema_STATUSES --> s_wrong: memory change --status
    g_schema_STATUSES --> s_promoted: memory change --status
    g_schema_STATUSES --> s_purged: memory purge
```

| From | To | How | Writer |
|---|---|---|---|
| (new) | `active` | memory add | `writing.add_fact` |
| (new) | `active` | a preset rule | `presets._record` |
| `active` | `superseded` | memory add --supersedes | `writing.add_fact` |
| (new) | `active` | the owner approves an agent rule | `writing._told_copy` |
| `active` | `superseded` | its told copy replaces it | `writing._copied` |
| `active` | `superseded` | tidy: duplicate | `tidy._duplicates` |
| `active` | `superseded` | tidy: replaced in words | `tidy._replaced_in_words` |
| `superseded` | `superseded` | tidy: chain to the newest | `tidy._chains` |
| `active` | `expired` | tidy: one-time approval landed | `tidy._landed` |
| `active` | `expired` | tidy: pinned and ended | `tidy.build_proposals` |
| `active` | `expired` | auto retire: ended or file gone | `autotidy.find` |
| `active` | `superseded` | auto retire: exact repeat | `autotidy.find` |
| `active` | `expired` | a fact the 0.3.1 gate wrote | `legacy.clean` |
| `active` | `expired` | purge of a damaged line that ended it | `writing._whole_end` |
| `active` | `expired` | read time: end date or merged branch | `state.effective_status` |
| `expired` | `active` | memory keep (read-time expiry only) | `writing.keep_fact` |
| Any state but purged | `active` | memory change --status | `writing._one_change` |
| Any state but purged | `superseded` | memory change --status | `writing._one_change` |
| Any state but purged | `expired` | memory change --status | `writing._one_change` |
| Any state but purged | `wrong` | memory change --status | `writing._one_change` |
| Any state but purged | `promoted` | memory change --status | `writing._one_change` |
| Any state but purged | `purged` | memory purge | `writing.purge_fact` |
