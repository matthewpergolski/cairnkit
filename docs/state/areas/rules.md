---
id: area-rules
title: "Area: rules"
kind: service
status: implemented
summary: "The modules of the rules area and the areas each one imports from."
parent: architecture
sources:
  - src/cairnkit/detect.py
  - src/cairnkit/enforcement.py
  - src/cairnkit/instruction_files.py
  - src/cairnkit/instructions.py
  - src/cairnkit/presets.py
  - src/cairnkit/rules.py
  - src/cairnkit/rules_target.py
diagramLinks: {}
---

# Area: rules

| Module | Imports from other areas |
|---|---|
| `detect` | core |
| `enforcement` | hooks, core |
| `instruction_files` | setup, core |
| `instructions` | load, setup, core |
| `presets` | hooks, load, tidy, trust, setup, core |
| `rules` | hooks, core |
| `rules_target` | setup, core |
