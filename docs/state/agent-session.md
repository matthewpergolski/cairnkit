---
id: agent-session
title: "Hook flow"
kind: flow
status: implemented
summary: "Which hookrun function each memory hook event runs."
parent: cairnkit
sources:
  - src/cairnkit/hookrun.py
  - src/cairnkit/cli.py
  - src/cairnkit/docs_pages_cairnkit.py
diagramLinks: {}
---

# Hook flow

Each `memory hook` event and the function that runs it, from `hookrun.run_hook` and the `memory hook` choices in `cli.build_parser`. A git hook runs before the hook reads a payload. The page shows which handler runs, not what it does.

```mermaid
flowchart LR
    subgraph Git["Git hooks (no payload)"]
        e_pre_push["pre-push"]
        e_post_merge["post-merge"]
        e_post_commit["post-commit"]
        e_pre_push_note["pre-push-note"]
        e_pre_commit["pre-commit"]
        e_post_checkout["post-checkout"]
    end
    subgraph Agent["Agent hooks"]
        e_session_start["session-start"]
        e_before_shell["before-shell"]
        e_after_shell["after-shell"]
        e_post_tool["post-tool"]
        e_prompt["prompt"]
        e_subagent_start["subagent-start"]
        e_helper_call["helper-call"]
        e_subagent_stop["subagent-stop"]
        e_pre_compact["pre-compact"]
        e_stop["stop"]
        e_pre_invocation["pre-invocation"]
    end
    h_hookrun_git_event["hookrun.git_event"]
    e_pre_push --> h_hookrun_git_event
    e_post_merge --> h_hookrun_git_event
    e_post_commit --> h_hookrun_git_event
    h_hookrun_pre_push_note["hookrun.pre_push_note"]
    e_pre_push_note --> h_hookrun_pre_push_note
    h_hookrun_pre_commit["hookrun.pre_commit"]
    e_pre_commit --> h_hookrun_pre_commit
    h_hookrun_post_checkout["hookrun.post_checkout"]
    e_post_checkout --> h_hookrun_post_checkout
    h_hookrun_session_start["hookrun.session_start"]
    e_session_start --> h_hookrun_session_start
    h_hookrun_before_shell["hookrun.before_shell"]
    e_before_shell --> h_hookrun_before_shell
    h_hookrun_after_shell["hookrun.after_shell"]
    e_after_shell --> h_hookrun_after_shell
    e_post_tool --> h_hookrun_after_shell
    h_hookrun_prompt["hookrun.prompt"]
    e_prompt --> h_hookrun_prompt
    h_hookrun_subagent_start["hookrun.subagent_start"]
    e_subagent_start --> h_hookrun_subagent_start
    h_hookrun_helper_event["hookrun.helper_event"]
    e_helper_call --> h_hookrun_helper_event
    e_subagent_stop --> h_hookrun_helper_event
    h_hookrun_pre_compact["hookrun.pre_compact"]
    e_pre_compact --> h_hookrun_pre_compact
    h_hookrun_stop["hookrun.stop"]
    e_stop --> h_hookrun_stop
    e_pre_invocation --> h_hookrun_stop
```

| Event | Handler |
|---|---|
| `pre-push` | `hookrun.git_event` |
| `post-merge` | `hookrun.git_event` |
| `post-commit` | `hookrun.git_event` |
| `pre-push-note` | `hookrun.pre_push_note` |
| `pre-commit` | `hookrun.pre_commit` |
| `post-checkout` | `hookrun.post_checkout` |
| `session-start` | `hookrun.session_start` |
| `before-shell` | `hookrun.before_shell` |
| `after-shell` | `hookrun.after_shell` |
| `post-tool` | `hookrun.after_shell` |
| `prompt` | `hookrun.prompt` |
| `subagent-start` | `hookrun.subagent_start` |
| `helper-call` | `hookrun.helper_event` |
| `subagent-stop` | `hookrun.helper_event` |
| `pre-compact` | `hookrun.pre_compact` |
| `stop` | `hookrun.stop` |
| `pre-invocation` | `hookrun.stop` |
