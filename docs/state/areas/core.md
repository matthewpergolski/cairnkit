---
id: area-core
title: "Area: core"
kind: service
status: implemented
summary: "The modules of the core area and the areas each one imports from."
parent: architecture
sources:
  - src/cairnkit/clock.py
  - src/cairnkit/config.py
  - src/cairnkit/deadline.py
  - src/cairnkit/ignore.py
  - src/cairnkit/markers.py
  - src/cairnkit/memory.py
  - src/cairnkit/paths.py
  - src/cairnkit/plainfile.py
  - src/cairnkit/schema.py
  - src/cairnkit/state.py
  - src/cairnkit/store.py
diagramLinks: {}
---

# Area: core

| Module | Imports from other areas |
|---|---|
| `clock` | none |
| `config` | hooks, trust |
| `deadline` | none |
| `ignore` | load |
| `markers` | load |
| `memory` | load, trust, setup |
| `paths` | load, tidy |
| `plainfile` | none |
| `schema` | none |
| `state` | none |
| `store` | none |
