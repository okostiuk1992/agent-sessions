# Where the data comes from

How each harness stores its chats and how the page reads them: `state.all_sessions` finds the Claude Code and Codex transcripts, `harness.py` parses them and finds the other sources, `repos.py` reads git. Update the section when a format or its reading changes.

## Claude Code

Source: `~/.claude/projects/<project>/<session>.jsonl`

`isSidechain` lines are sub-agents; each one's `<session>/subagents/agent-*.meta.json` (`agentType`, `description`, `finished`) lists it under its chat. `/agent?tool=…&id=…&agent=…` shows a Claude Code or Codex sub-agent's transcript with its tool calls. The `*wrap_up` tool's `ask` is a question for the user. `api-request-blob` lines repeat tool calls without a time: tool calls count only on `user` and `assistant` lines. A prompt or task notification that arrives while the agent works has no `user` line, only an `attachment` one (`queued_command`), which is read as one.

## Claude desktop app

Source: `~/Library/Application Support/Claude/claude-code-sessions/*/*/local_*.json`

Keyed by `cliSessionId`. Uses `postTurnSummary.status_category` (`blocked`, `review_ready`), and only when `postTurnSummaryFor == lastAssistantUuid`. `blocked` is the app's own reading of the turn: it counts as waiting only until you open the chat (`lastFocusedAt` after `lastActivityAt`); a `wrap_up` question or a question tool waits until you answer. Also `interruptedAwaitingPerson` and `isArchived`. A side session's record has `spawnedFrom.sessionId`: its parent is not Ready for review while it is active; nor is any chat while one of its sub-agents runs.

## Codex

Source: `~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl`

`session_meta.parent_thread_id` marks a sub-agent thread: `thread_source` `subagent` ones (nickname, role, `agent_path`) are listed under their chat; their file starts with a copy of the parent's history (and its `session_meta`), up to the developer note "You are now a newly spawned child agent", after which comes their task, others (`guardian_review` approval checks) left out. Edits come from `*** Update/Add/Delete File:` lines in patches. `request_user_input_async` gets `{"accepted":true}` at once while the agent works on: it waits until a user message names its `call_id` (`<send_user_message_question_reply>`) or a new prompt comes.

## Antigravity

Source: `~/.gemini/antigravity{,-cli}/conversation_summaries.db`

Summaries only: transcripts are protobuf. It cannot tell which files a chat edited. A step waiting for the user (command or MCP tool) is in `raw_summary` (protobuf) at 8 → 1: 5.4.2 the tool, 140.1 its arguments, 5.34.5 the reason when there is one; status stays `RUNNING` meanwhile. Nested rows (`nesting_depth` > 0, `parent_conversation_id`, `agent_name`) are sub-agents, listed under their chat. `not_fully_idle` is 1 while the chat or a sub-agent it started (a nested row, `parent_conversation_id`) works; the chat's own status can be `IDLE` then. One-shot `agy -p` runs (`source` `CORTEX_TRAJECTORY_SOURCE_CLI`, `last_user_input_step_index` −1; the CLI's own database lists them too, without the source; start time in `raw_summary` 7.1) are review runs, not chats.

## Edited files

- Unpushed work: Claude Code edits and Codex `apply_patch` calls name their files; for shell commands (Claude Bash, Codex `exec`/`exec_command`) `harness.shell_writes` reads the files from the command text (Python `Path…write_text`, `sed -i`, `>`/`>>`, `tee`). Codex keeps no other record of them. A change no chat claims (Antigravity, Codex shell scripts) goes to the chat in that repository whose last activity came first at or after it (file mtime, or the latest unpushed commit's time): `state.assign_unclaimed`. `repos` only reads git; which files are whose is decided in `state`.
- File overlaps (`state.mark_overlaps`): files that two chats both edited and that are still uncommitted or unpushed. The same edit time in both is one edit copied into a forked chat, not an overlap.

## Tokens

- Tokens: Claude Code `message.usage` (counted once per message id: a split message repeats it), Codex `token_count` events' `last_token_usage`; summed per local day, sub-agents included. Antigravity records none. Today's tokens are part of the main page's `/version` digest, so it reloads when they change; a chat's own digest leaves them out.
- Usage history: `state.record_usage` keeps the last observed daily totals for 28 days in `~/Library/Application Support/Agent Sessions/usage.json`, keyed by a hash of the project path (`all` for the sum). The Usage tab reads it.

## Review runs and background commands

- Review runs: one-shot `codex exec` (Codex `originator` `codex_exec`) and `agy -p` runs are listed under the Claude chat whose Bash command started them (`state.link_review_runs`: the run's prompt in the command, else a call at most 2 min before it); unmatched ones stay hidden. `codex exec --ephemeral` writes no file; its background command is all there is.
- Background commands: a Claude Code Bash call with `run_in_background` (tests, a review) counts as running until a `<task-notification>` names its tool call (`<tool-use-id>`) or `TaskStop` names its task (`toolUseResult.backgroundTaskId`), at most `state.BACKGROUND_LIMIT` (30 min: a dev server never ends), and holds Ready for review meanwhile.
