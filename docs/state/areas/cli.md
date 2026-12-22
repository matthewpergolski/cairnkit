---
id: area-cli
title: "Area: cli"
kind: service
status: implemented
summary: "The modules of the cli area and the areas each one imports from."
parent: architecture
sources:
  - src/cairnkit/cli.py
  - src/cairnkit/mcp_server.py
diagramLinks: {}
---

# Area: cli

| Module | Imports from other areas |
|---|---|
| `cli` | docs, hooks, load, facts, tidy, board, rules, setup, core |
| `mcp_server` | load, facts, core |
