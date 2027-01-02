---
id: area-facts
title: "Area: facts"
kind: service
status: implemented
summary: "The modules of the facts area and the areas each one imports from."
parent: architecture
sources:
  - src/cairnkit/check.py
  - src/cairnkit/ranking.py
  - src/cairnkit/reading.py
  - src/cairnkit/similar.py
  - src/cairnkit/transfer.py
  - src/cairnkit/usage.py
  - src/cairnkit/writing.py
diagramLinks: {}
---

# Area: facts

| Module | Imports from other areas |
|---|---|
| `check` | hooks, load, tidy, board, rules, trust, setup, core |
| `ranking` | none |
| `reading` | load, tidy, trust, setup, core |
| `similar` | core |
| `transfer` | load, tidy, rules, trust, core |
| `usage` | core |
| `writing` | guards, load, tidy, trust, setup, core |
