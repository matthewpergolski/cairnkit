# pstack in Codex

pstack skills use Cursor names. In Codex, read this file once per session, then map each Cursor name in a skill with the tables below. `<pstack>` means the folder that holds `skills/` and `.pstack/`. If a Cursor field has no row, drop it and say so. Never pass a field or value the tool schema rejects.

Docs checked on 2026-12-13: [subagents](https://learn.chatgpt.com/docs/agent-configuration/subagents), [skills](https://learn.chatgpt.com/docs/build-skills.md), [AGENTS.md](https://learn.chatgpt.com/docs/agent-configuration/agents-md), [config reference](https://learn.chatgpt.com/docs/config-file/config-reference), [troubleshooting](https://learn.chatgpt.com/docs/reference/troubleshooting.md), [app server](https://learn.chatgpt.com/docs/app-server).

## Tools

| Cursor | Codex |
| --- | --- |
| `Task` | Spawn a Codex subagent. Ask for it by name. Built-in agents are `default`, `worker`, and `explorer`. Custom agents live in `~/.codex/agents/`. |
| `AskQuestion` | Ask in the reply. Codex app-server documents experimental `tool/requestUserInput`. The CLI tool name is not in the Codex CLI pages checked here, so treat a missing ask tool as plain text. |
| Open a todolist, or copy steps into the todolist tool | Codex app-server streams `turn/plan/updated` and plan-mode `/plan`. There is no documented CLI todolist tool in the pages checked here. Keep the list in the reply and update it at each phase. |
| Run another pstack skill (`/name` or "the **name** skill") | Invoke `$name`, or read the skill `SKILL.md` and follow it. |
| `Grep`, `Glob` | Use the shell with `rg` when those tools are absent. |

## Subagent fields

| Cursor | Codex |
| --- | --- |
| `subagent_type: generalPurpose` | `default`, or omit the custom agent name. |
| `poteto-agent`, `comment-sicko` | The custom agents `poteto-agent` and `comment-sicko` from `~/.codex/agents/`. |
| The `model:` line in `poteto-agent`'s file | It holds a Cursor slug. Do not pass that slug. Omit `model` so the agent uses the session model. A panel that names several models also falls back to the session model unless each slug is a Codex model the spawn accepts. |
| `readonly: true` | `explorer`. The brief also says "do not edit files". A custom agent file cannot set a read-only sandbox. |
| `readonly: false` | `default` or `worker`. |
| `environment: "cloud"` | Codex cloud chats are a separate product surface. For a local Codex session, use a git worktree and name the branch the worker checks out. |
| `environment: "local"` | Omit. |
| `cloud_base_branch: <b>` | Tell the worker to check out `<b>` first. |
| `run_in_background: true` | Omit. Codex collects subagent results into the parent reply. |
| `resume` | Spawn a new agent and paste the earlier result into its brief. |
| `file_attachments` | List the paths in the brief. |

## Models

| Cursor | Codex |
| --- | --- |
| A Cursor model slug | Omit `model`. The subagent inherits the parent session model. Say so. |
| `auto` or `inherit-parent` | Omit `model`. |
| A Codex model name the session can use, plus an effort | Pass `model` and `model_reasoning_effort` only when those values are Codex values from the model picker or `~/.codex/config.toml`. |
| The `pstack-models.mdc` rule | Codex does not load `.mdc` files. Read `~/.codex/AGENTS.md` if setup-pstack wrote role lines there. If the file or the role's line is missing, use the skill default and then map it with the rows above. |
| A panel of mixed vendors | Fall back to the session model for every seat. |

## setup-pstack

Follow its steps with these changes:

- Detect. The models you may write are the names `/model` or `config.toml` `model` accepts in this session.
- Defaults. A Cursor default slug becomes `inherit-parent`, which means the session model.
- Write. Do not write `~/.cursor/rules/pstack-models.mdc`. Put the role lines in `~/.codex/AGENTS.md` only when the user asks to keep them. Codex loads that file at session start.

## Paths

| Cursor | Codex |
| --- | --- |
| `.cursor/skills/`, `~/.cursor/skills/` | cairnkit installs user skills in `~/.codex/skills`, the folder this installer already used. The skills page checked here lists `$HOME/.agents/skills` for user skills and does not list `~/.codex/skills`. Repo skills live in `.agents/skills`. This install does not follow `CODEX_HOME`. |
| `~/.cursor/plugins/` | Codex plugins are a different package format. This install does not use them. |
| `.cursor/rules/*.mdc`, always-applied rules | `AGENTS.md`, and `~/.codex/AGENTS.md` for global guidance. Codex never reads `.mdc` files. |
| Transcripts in `~/.cursor/projects/<slug>/agent-transcripts/` | `$CODEX_HOME/sessions` (default `~/.codex/sessions`). Skill and agent install still write `~/.codex`, even when `CODEX_HOME` is set. cairnkit reads `YYYY/MM/DD/rollout-*.jsonl` under the sessions folder. The date layout is what cairnkit already reads. The official troubleshooting page names the `sessions` folder and does not spell the date layout. |

## Cursor-only features

Codex has no Cursor Automations, Bugbot, or built-in Cursor PR tool. When a step needs one, put one line in your reply, `Skipped in Codex: <step>. <reason>.`, then go on to the next step.

| Cursor | Codex |
| --- | --- |
| Cursor Automations | Skip with the line. |
| Bugbot | Triage GitHub review comments with the forge command the step gives. Skip a step that starts or configures Bugbot. |
| Cursor cloud agents | Use a local worktree when the step only needs isolation. Skip a step that needs the cloud agent dashboard. |
| A built-in PR tool | Use the forge command the step gives, such as `gh pr create`. |
