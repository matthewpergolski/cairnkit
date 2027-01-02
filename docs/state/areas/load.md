---
id: area-load
title: "Area: load"
kind: service
status: implemented
summary: "The modules of the load area and the areas each one imports from."
parent: architecture
sources:
  - src/cairnkit/discover.py
  - src/cairnkit/hygiene.py
  - src/cairnkit/live.py
  - src/cairnkit/load.py
  - src/cairnkit/native.py
  - src/cairnkit/project_adrs.py
  - src/cairnkit/selection.py
  - src/cairnkit/signals.py
diagramLinks: {}
---

# Area: load

| Module | Imports from other areas |
|---|---|
| `discover` | none |
| `hygiene` | core |
| `live` | hooks, guards, board, trust, core |
| `load` | guards, facts, tidy, board, rules, trust, setup, core |
| `native` | trust, core |
| `project_adrs` | core |
| `selection` | trust, core |
| `signals` | hooks, guards, facts, tidy, trust, core |
