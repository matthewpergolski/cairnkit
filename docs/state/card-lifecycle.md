---
id: card-lifecycle
title: "Card lifecycle"
kind: statechart
status: implemented
summary: "Each value of `cards.STATES` and the code that moves a record between them."
parent: cairnkit
sources:
  - src/cairnkit/cards.py
  - src/cairnkit/docs_stop.py
  - src/cairnkit/docs_pages_cairnkit.py
diagramLinks: {}
---

# Card lifecycle

The states are the values of `cards.STATES`. Each arrow is a row of a table in `src/cairnkit/docs_pages_cairnkit.py`, and a repo test fails when a row and the code disagree. An arrow from Any state starts at each state that its writer accepts.

```mermaid
stateDiagram-v2
    state "backlog" as s_backlog
    state "next" as s_next
    state "doing" as s_doing
    state "blocked" as s_blocked
    state "done" as s_done
    state "dropped" as s_dropped
    state "Any state" as Any
    [*] --> s_next: memory card add
    [*] --> s_backlog: memory card add --backlog
    [*] --> s_doing: memory card add --start
    [*] --> s_doing: a helper call with no open card
    Any --> s_doing: a helper call names an open card
    Any --> s_doing: memory card start
    Any --> s_next: memory card next
    Any --> s_backlog: memory card backlog
    Any --> s_blocked: memory card block
    Any --> s_dropped: memory card drop
    Any --> s_done: memory card done
    s_doing --> s_done: its helper ended with proof
    Any --> s_done: an open story card matches the code
```

| From | To | How | Writer |
|---|---|---|---|
| (new) | `next` | memory card add | `cards._add` |
| (new) | `backlog` | memory card add --backlog | `cards._add` |
| (new) | `doing` | memory card add --start | `cards._add` |
| (new) | `doing` | a helper call with no open card | `cards.on_call` |
| Any state | `doing` | a helper call names an open card | `cards.on_call` |
| Any state | `doing` | memory card start | `cards._start` |
| Any state | `next` | memory card next | `cards._run` |
| Any state | `backlog` | memory card backlog | `cards._run` |
| Any state | `blocked` | memory card block | `cards._run` |
| Any state | `dropped` | memory card drop | `cards._run` |
| Any state | `done` | memory card done | `cards.run_done` |
| `doing` | `done` | its helper ended with proof | `cards._done` |
| Any state | `done` | an open story card matches the code | `docs_stop.close_cards` |
