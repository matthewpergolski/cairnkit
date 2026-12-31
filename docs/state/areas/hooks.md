---
id: area-hooks
title: "Area: hooks"
kind: service
status: implemented
summary: "The modules of the hooks area and the areas each one imports from."
parent: architecture
sources:
  - src/cairnkit/adapters.py
  - src/cairnkit/githook.py
  - src/cairnkit/helpers.py
  - src/cairnkit/hookrun.py
  - src/cairnkit/hooks_cmd.py
  - src/cairnkit/reads.py
  - src/cairnkit/session.py
  - src/cairnkit/watched.py
diagramLinks: {}
---

# Area: hooks

| Module | Imports from other areas |
|---|---|
| `adapters` | setup, core |
| `githook` | load, core |
| `helpers` | load, trust, core |
| `hookrun` | docs, guards, load, facts, tidy, board, rules, trust, setup, core |
| `hooks_cmd` | guards, load, rules, setup, core |
| `reads` | guards, core |
| `session` | docs, guards, load, facts, tidy, trust, setup, core |
| `watched` | trust, core |
