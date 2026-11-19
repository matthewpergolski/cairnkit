---
id: fact-lifecycle
title: "Fact lifecycle"
kind: statechart
status: implemented
summary: "A fact starts active, can be superseded, expired, wrong, or promoted, and can be made active again."
parent: cairnkit
sources:
  - src/cairnkit/schema.py
  - src/cairnkit/state.py
diagramLinks: {}
---

# Fact lifecycle

New facts are active. Later change records move them to another status. No status is final: `memory change ID --status STATUS` sets any status from any other, and `--status active` brings an ended fact back. A short-term fact past its end date or merged branch reads as expired until `memory keep ID` makes it long-term. Nothing is deleted except a purge for secrets.

```mermaid
stateDiagram-v2
    [*] --> Active: memory add
    Active --> Superseded: replaced by a newer fact
    Active --> Expired: short-term end date or merged branch
    Active --> Wrong: marked wrong
    Active --> Promoted: held by a tracked file
    Superseded --> Active: memory change --status active
    Expired --> Active: memory change --status active, or memory keep
    Wrong --> Active: memory change --status active
    Promoted --> Active: memory change --status active
```
