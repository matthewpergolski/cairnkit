# pstack in OpenCode

pstack skills use Cursor names. In OpenCode, read this file once per session, then map each Cursor name in a skill with the tables below. `<pstack>` means the folder that holds `skills/` and `.pstack/`. If a Cursor field has no row, drop it and say so. Never pass a field or value the tool schema rejects.

Docs checked on 2026-12-13: [skills](https://opencode.ai/docs/skills/), [agents](https://opencode.ai/docs/agents/), [permissions](https://opencode.ai/docs/permissions/), [instructions](https://opencode.ai/docs/instructions/), [config](https://opencode.ai/docs/config), [troubleshooting](https://opencode.ai/docs/troubleshooting/), [CLI](https://opencode.ai/docs/cli).

## Tools

| Cursor | OpenCode |
| --- | --- |
| `Task` | The `subagent` tool. Built-in subagents include `general` and `explore`. Custom subagents are Markdown files in the global `agents/` folder. |
| `AskQuestion` | The `question` action. The `build` and `plan` agents allow questions. `general` and `explore` deny them, so a subagent asks in its report and the parent asks the user. |
| Open a todolist, or copy steps into the todolist tool | Use `todowrite` only when `experimental.todo` is true. The default is false. Otherwise keep the list in the reply and update it at each phase. |
| Run another pstack skill (`/name` or "the **name** skill") | Call the `skill` tool with the skill ID, or read `SKILL.md` and follow it. |
| `Grep`, `Glob` | OpenCode has `grep` and `glob`. |

## Subagent fields

| Cursor | OpenCode |
| --- | --- |
| `subagent_type: generalPurpose` | `general` |
| `poteto-agent`, `comment-sicko` | The custom subagents `poteto-agent` and `comment-sicko`. |
| The `model:` line in `poteto-agent`'s file | It holds a Cursor slug. Do not pass that slug. Omit `model` so the subagent inherits the parent session model. |
| `readonly: true` | `explore`. It does not edit files. |
| `readonly: false` | `general`. |
| `environment: "cloud"` | Use a git worktree. OpenCode worktrees are configured with `worktree.directory`. Name the branch the worker checks out. |
| `environment: "local"` | Omit. |
| `cloud_base_branch: <b>` | Tell the worker to check out `<b>` first. |
| `run_in_background: true` | Omit. OpenCode subagents always run in the background and report when idle. |
| `resume` | Spawn a new subagent and paste the earlier result into its brief. |
| `file_attachments` | List the paths in the brief. |

## Models

| Cursor | OpenCode |
| --- | --- |
| A Cursor model slug | Omit `model`. The subagent inherits the parent session model. Say so. |
| `auto` or `inherit-parent` | Omit `model`. |
| An OpenCode model | `provider/model` with an optional `#variant`, such as the form in the agents guide. |
| The `pstack-models.mdc` rule | OpenCode does not load `.mdc` files. Read `~/.config/opencode/AGENTS.md` if setup-pstack wrote role lines there. If cairnkit's config-dir variable is set, that file is `$OPENCODE_CONFIG_DIR/AGENTS.md`. If the file or the role's line is missing, use the skill default and then map it with the rows above. |
| A panel of mixed vendors | Use a configured OpenCode model per seat only when that model is available. Otherwise fall back to the session model. |

## setup-pstack

Follow its steps with these changes:

- Detect. The models you may write are the `provider/model` values this session can use.
- Defaults. A Cursor default slug becomes `inherit-parent`, which means the session model.
- Write. Do not write `~/.cursor/rules/pstack-models.mdc`. Put the role lines in the global OpenCode `AGENTS.md` only when the user asks to keep them.

## Paths

| Cursor | OpenCode |
| --- | --- |
| `.cursor/skills/`, `~/.cursor/skills/` | Global skills live in `~/.config/opencode/skills`. OpenCode also reads `~/.claude/skills` and `~/.agents/skills`. cairnkit writes only that native skills folder, or `$OPENCODE_CONFIG_DIR/skills` when cairnkit's existing config-dir variable is set. The OpenCode pages checked here do not name `OPENCODE_CONFIG_DIR`. |
| `~/.cursor/plugins/` | OpenCode plugins are a different format. This install does not use them. |
| `.cursor/rules/*.mdc`, always-applied rules | `AGENTS.md`. The global file is `~/.config/opencode/AGENTS.md`. OpenCode also reads project `AGENTS.md` files. When cairnkit's config-dir variable is set, the global file is under that folder. |
| Custom agents | `~/.config/opencode/agents/<name>.md`. When cairnkit's config-dir variable is set, agents go in `$OPENCODE_CONFIG_DIR/agents/<name>.md`. |
| Transcripts in `~/.cursor/projects/<slug>/agent-transcripts/` | Sessions live in `~/.local/share/opencode/opencode.db`. `OPENCODE_DB` can override the path. `opencode debug paths db` prints the path. `opencode session export` writes a transcript. A child session has a parent id. |

## Cursor-only features

OpenCode has no Cursor Automations, Bugbot, or built-in Cursor PR tool. When a step needs one, put one line in your reply, `Skipped in OpenCode: <step>. <reason>.`, then go on to the next step.

| Cursor | OpenCode |
| --- | --- |
| Cursor Automations | Skip with the line. |
| Bugbot | Triage GitHub review comments with the forge command the step gives. Skip a step that starts or configures Bugbot. |
| Cursor cloud agents | Use a local worktree when the step only needs isolation. Skip a step that needs the cloud agent dashboard. |
| A built-in PR tool | Use the forge command the step gives, such as `gh pr create`. |
