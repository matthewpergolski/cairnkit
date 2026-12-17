---
id: area-setup
title: "Area: setup"
kind: service
status: implemented
summary: "The modules of the setup area and the areas each one imports from."
parent: architecture
sources:
  - src/cairnkit/candidates.py
  - src/cairnkit/harness_local.py
  - src/cairnkit/init.py
  - src/cairnkit/install_source.py
  - src/cairnkit/migrate.py
  - src/cairnkit/migrate_refs.py
  - src/cairnkit/progress.py
  - src/cairnkit/pstack_bundle.py
  - src/cairnkit/refresh.py
  - src/cairnkit/scrum.py
  - src/cairnkit/skills.py
  - src/cairnkit/update.py
diagramLinks: {}
---

# Area: setup

| Module | Imports from other areas |
|---|---|
| `candidates` | facts, core |
| `harness_local` | rules |
| `init` | load, rules, core |
| `install_source` | core |
| `migrate` | hooks, load, facts, rules, trust, core |
| `migrate_refs` | load, core |
| `progress` | none |
| `pstack_bundle` | core |
| `refresh` | hooks, load, tidy, rules, core |
| `scrum` | load, core |
| `skills` | hooks, load, core |
| `update` | docs, hooks, load, facts, core |
