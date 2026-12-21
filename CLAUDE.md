# Agent sessions

A local page (port 7340) for Claude Code, Codex and Antigravity chats from the last 24 hours.

| File | What it holds |
|---|---|
| `sessions.py` | Entry point: starts the watcher threads and the server, restarts on code changes |
| `common.py` | Shared constants and helpers |
| `harness.py` | Reading each harness's files (transcripts, Antigravity summaries, desktop-app records) |
| `repos.py` | Git: unpushed work, files two chats edited, worktrees, GitHub remotes |
| `github.py` | Pull requests through `gh` |
| `state.py` | What each chat is doing, the snapshot, which notices go out, watcher loops |
| `alerts.py` | Where a notice goes (Mac, phone, pages, the menu bar app), Mac and phone settings |
| `startup.py` | Start at login and the menu bar icon (LaunchAgents, building Agent Sessions.app) |
| `memc.py` | Optional local connection to MemConstruct. It reads Git repository identities. |
| `web.py` | Pages, Markdown, the HTTP handler; CSS and JavaScript in `static/` |

Dependencies run one way: `common` ← `harness`, `repos`, `github`, `alerts`, `startup` ← `state` ← `web` ← `sessions`. `tests/test_architecture.py` enforces it; a new module needs a layer there. Layers:

- `sessions`: entry point and wiring.
- `web`: interface. Thin handlers and rendering.
- `state`: application logic.
- `harness`, `repos`, `github`: adapters to files, `git` and `gh`. They do not import each other.
- `alerts`, `startup`: notification delivery and settings; LaunchAgents and the menu bar app. Beside the adapters: they know nothing of chats.
- `common`: cross-cutting helpers only.

Read `state._open_prs` through the module: the PR thread replaces it.

- Python 3.12 or later, standard library only. External commands: `git`, `gh`, `osascript`, `open`, `launchctl`, `swiftc` and `codesign` to build the menu bar app (`tray/AgentSessionsTray.swift`, AppKit only).
- Test: `python3 -m unittest discover tests`; GitHub Actions (`.github/workflows/tests.yml`) runs them on every push. Pipe the output only after checking the exit status: `cmd | tail` hides a failure from `&&`.
- `tests/test_pages.py` renders every tab, a chat and a sub-agent on sample data and checks the HTML is balanced.
- `tests/test_real_cases.py` runs the whole scan on a fake home folder: `tests/fixtures/home` holds one file per case found in real use, in the harness's own format with made-up content (`@-N@` = N seconds before the test runs), and the test builds an Antigravity database. When a harness's format surprises the page, add the case there with the expected status before fixing it.
- Run: `python3 sessions.py`, or `bin/sessions-start` / `bin/sessions-stop`, which `./install.sh` links into `~/.local/bin`.
- The server restarts itself (same process, `os.execv`) within a second of a change to any `*.py` file or `static/`, once the new code imports; until then the old code keeps serving. `server.log` says which.

## Architecture and code rules

- Put each piece of logic in the module that owns it (table above). `common` holds only truly cross-cutting constants and helpers, not harness, git or page logic.
- Keep the web layer thin: `web.py` renders pages and translates requests and responses; it does not own workflows such as notifications or archiving. Put new file, database, `git` or `gh` reads in `harness`, `repos`, `github` or `state`, and call them from `web.py`.
- An adapter (`harness`, `repos`, `github`) reads one source. It holds no policy such as when a chat waits or which alert goes out: that belongs in `state`.
- Split code when it has more than one reason to change, not because it is long.
- Name functions `<verb>_<subject>` for one specific operation (`mark_reviewed`, not `handle_chat`); do not add `*_service` / `*_manager` modules or catch-all helpers.
- Validate external data where it enters: harness files, the Antigravity database, `git`/`gh` output, request parameters, browser storage. Past that point, trust the shapes this code produces; do not add duplicate shape checks or defaults for fields that are always set.
- Keep error handling that has a purpose. Remove a guard only after you trace its producer and consumers. Do not add fallbacks that hide failures; record failed reads in `common.FAILED` / `common.PROBLEMS`. A read that fails must not look like an empty result; a real empty result still works.
- Page JavaScript in `static/` trusts the responses of this server's own endpoints (`/version`, `/notices`). Do not add shape checks there; fix the producer instead. Browser storage is outside data: read it through `stored()` (`static/stored.js`).
- Keep queries and commands apart. A query (`snapshot`, `find`, `recent`, `version`) does not change state; caching its result is fine. A command uses a mutation verb (`archive`, `mark_reviewed`, `save_mac_settings`) and owns the change. It may return its outcome.
- Make best-effort steps explicit: when a failure is ignored on purpose (a notification that does not send), say so in a comment and record it where it matters.
- Prefer one state value (a string such as `"waiting"`, `"review"`) over several boolean flags.
- Prefer small, explicit functions. Accept local duplication when it keeps the code clear; add an abstraction only for a second real caller.
- Do not change the JSON file formats (`archived.json`, `reviewed.json`, `mac.json`, `phone.json`) or page URLs unless the change asks for it.

## External review

Use commit IDs and read-only Git access. Keep full patches out of the prompt and standard input.
The external model processes the code it reads. Check transfer permissions before you start.

- Resolve the agreed base and tip to commit IDs for each project. Check ancestry, the commit list and the changed files.
- For a joint review, provide both ranges and ask the reviewer to check the contract between the projects.
- Check staged, unstaged and untracked changes locally. Exclude them from a review of specific commits.
- For a full review, expose in-scope local edits through an authorized read-only snapshot. Report missing coverage.
- Restrict reads to the agreed changes and necessary source lines at the pinned revisions. Exclude secrets, transcripts and local settings.
- Run Claude from an empty directory with `--restricted --tools "" --permission-mode dontAsk --strict-mcp-config`.
- Use `--mcp-config` for one read-only Git adapter. Allow only its change and source readers with `--allowedTools`.
- Disable shell access, writes, hooks, unrelated integrations, delegation and session persistence.
- Check that the reader accepts approved paths and refuses unrelated paths. If access fails, report the gap.
- Require confirmation that the reviewer read every change in each range. Report incomplete coverage and unresolved findings.
- Check each finding against the source. Report severity, project, file and line, impact and the smallest safe fix.

## Where the data comes from

| Harness | Source | Notes |
|---|---|---|
| Claude Code | `~/.claude/projects/<project>/<session>.jsonl` | `isSidechain` lines are sub-agents; each one's `<session>/subagents/agent-*.meta.json` (`agentType`, `description`, `finished`) lists it under its chat. `/agent?tool=…&id=…&agent=…` shows a Claude Code or Codex sub-agent's transcript with its tool calls. The `*wrap_up` tool's `ask` is a question for the user. `api-request-blob` lines repeat tool calls without a time: tool calls count only on `user` and `assistant` lines. A prompt or task notification that arrives while the agent works has no `user` line, only an `attachment` one (`queued_command`), which is read as one. |
| Claude desktop app | `~/Library/Application Support/Claude/claude-code-sessions/*/*/local_*.json` | Keyed by `cliSessionId`. Uses `postTurnSummary.status_category` (`blocked`, `review_ready`), and only when `postTurnSummaryFor == lastAssistantUuid`. `blocked` is the app's own reading of the turn: it counts as waiting only until you open the chat (`lastFocusedAt` after `lastActivityAt`); a `wrap_up` question or a question tool waits until you answer. Also `interruptedAwaitingPerson` and `isArchived`. A side session's record has `spawnedFrom.sessionId`: its parent is not Ready for review while it is active; nor is any chat while one of its sub-agents runs. |
| Codex | `~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl` | `session_meta.parent_thread_id` marks a sub-agent thread: `thread_source` `subagent` ones (nickname, role, `agent_path`) are listed under their chat; their file starts with a copy of the parent's history (and its `session_meta`), up to the developer note "You are now a newly spawned child agent", after which comes their task, others (`guardian_review` approval checks) left out. Edits come from `*** Update/Add/Delete File:` lines in patches. `request_user_input_async` gets `{"accepted":true}` at once while the agent works on: it waits until a user message names its `call_id` (`<send_user_message_question_reply>`) or a new prompt comes. |
| Antigravity | `~/.gemini/antigravity{,-cli}/conversation_summaries.db` | Summaries only: transcripts are protobuf. It cannot tell which files a chat edited. A step waiting for the user (command or MCP tool) is in `raw_summary` (protobuf) at 8 → 1: 5.4.2 the tool, 140.1 its arguments, 5.34.5 the reason when there is one; status stays `RUNNING` meanwhile. Nested rows (`nesting_depth` > 0, `parent_conversation_id`, `agent_name`) are sub-agents, listed under their chat. `not_fully_idle` is 1 while the chat or a sub-agent it started (a nested row, `parent_conversation_id`) works; the chat's own status can be `IDLE` then. One-shot `agy -p` runs (`source` `CORTEX_TRAJECTORY_SOURCE_CLI`, `last_user_input_step_index` −1; the CLI's own database lists them too, without the source; start time in `raw_summary` 7.1) are review runs, not chats. |

## How it works

- The server listens on 127.0.0.1 and answers only requests whose `Host` is `127.0.0.1` or `localhost` with its port (`Handler._refuse_foreign_host`, against DNS rebinding: the pages hold transcripts); a POST also needs the page's own `Origin`.
- A watcher thread rebuilds `snapshot()` every 5 s and sends notifications; another refreshes pull requests every 30 s, so slow `gh` calls never hold the chats up. Pages read the snapshot and do not rescan; an open page polls `/version` (a digest of what it shows; `?tool=…&id=…` for one chat's page) every 2 s and reloads only when it changes.
- `gh` runs from `~`: inside a repository it takes its host from the git remote, and SSH host aliases break it. Each of the user's `gh` accounts is tried in turn.
- Pull requests: every open PR any account authored (`gh search prs --author @me`, cached 2 min), plus PRs the chats mention; the PR tab is not limited to 24 hours.
- Unpushed work: Claude Code edits and Codex `apply_patch` calls name their files; for shell commands (Claude Bash, Codex `exec`/`exec_command`) `harness.shell_writes` reads the files from the command text (Python `Path…write_text`, `sed -i`, `>`/`>>`, `tee`). Codex keeps no other record of them. A change no chat claims (Antigravity, Codex shell scripts) goes to the chat in that repository whose last activity came first at or after it (file mtime, or the latest unpushed commit's time): `state.assign_unclaimed`. `repos` only reads git; which files are whose is decided in `state`.
- Tokens: Claude Code `message.usage` (counted once per message id: a split message repeats it), Codex `token_count` events' `last_token_usage`; summed per local day, sub-agents included. Antigravity records none. Tokens stay out of `/version`, or pages would reload nonstop.
- Review runs: one-shot `codex exec` (Codex `originator` `codex_exec`) and `agy -p` runs are listed under the Claude chat whose Bash command started them (`state.link_review_runs`: the run's prompt in the command, else a call at most 2 min before it); unmatched ones stay hidden. `codex exec --ephemeral` writes no file; its background command is all there is.
- Background commands: a Claude Code Bash call with `run_in_background` (tests, a review) counts as running until a `<task-notification>` names its tool call (`<tool-use-id>`) or `TaskStop` names its task (`toolUseResult.backgroundTaskId`), at most `state.BACKGROUND_LIMIT` (30 min: a dev server never ends), and holds Ready for review meanwhile.
- Chat status: `s["status"]` is one of `state.STATUSES` (waiting, stalled, active, review, idle; the first that applies wins) with `s["detail"]` the waiting reason or review note (`state.chat_status`). Later passes may only move review to idle (Reviewed marks, working side sessions or sub-agents) or idle to review (Antigravity's changed files).
- Waiting from text: with no tool or app signal, a finished turn waits when its final message's first or last paragraph (code blocks left out, and a message drafted for someone else: "Hi Sam…" to its sign-off, `state._drop_draft`) asks something: a request such as "please confirm", "should I", "want me to", a request to act ("please sign in", "return control", "once you…"; not "please note/see"), or a line ending in "?" (`state.asks`).
- Codex app approvals: Codex writes no record of a request to use an app (the desktop app logs only your answer), so an unfinished computer-use call (`js` with `cua.getApp(…)`, `s["app_request"]`) older than `state.APP_APPROVAL` (15 s) counts as waiting. Other Codex approvals cannot be seen.
- Health: a failed read is recorded per source: `common.FAILED` for files read through `_cached(path, parse, source)` (counted when read in the current scan, `common.READ`), `repos.GIT_FAILURES` for git commands (`_git(..., expected=True)` when failing is an answer: not a repository, no upstream, no email, no commits), and `common.PROBLEMS` for the Antigravity database, GitHub searches and this page's own JSON files (`_read_json`: absent means defaults; unreadable is recorded). One that lasts a minute shows in the header as "Cannot read …" and sends a notification. A Codex file without `session_meta` counts as failed: the format changed.
- Today tab: per project, today's chats, your commits (`repos.commits_today`: `git log --all` by `user.email`, stashes and merges left out, marked when on no remote branch) and your PRs opened or merged today (`github.prs_today`, `gh search prs --created/--merged-at`, refreshed by the PR thread), plus tokens.
- Worktrees tab: each project's extra git worktrees (`repos.worktrees`), with one status from `state.list_worktrees` (gone, safe, kept with reasons): "safe to remove" when no chat works in one and nothing is uncommitted or unpushed; the page shows the `git worktree remove` / `prune` command and never runs it.
- Shared folders: chats active at once in one working tree (`git rev-parse --show-toplevel`; each worktree is its own) get a "Same folder as" warning and a notification.
- `archived.json` holds chats hidden on this page (Claude Code and Antigravity have no archive command). It is git-ignored. Old entries in it and in `reviewed.json` are removed by `state.prune_marks`, which the watcher runs after each scan; building the snapshot writes nothing.
- Settings page (`/settings`, in the sidebar, same shell as the tabs: `web.settings_html` inside `index_page`, outside `#results` so live updates leave the form alone): one form. A "Where alerts go" grid (alert kinds × Mac / Browser / Phone, fields `mac_kinds`, `phone_kinds`; browser column in `localStorage`), then a card per channel. Switches are `<input type=checkbox switch>` (native in Safari; `static/settings.js` adds `role=switch` and CSS draws one elsewhere). A save bar appears on change. It edits `mac.json` and `phone.json` through `alerts.save_mac_settings` / `alerts.save_phone_settings`: topic (empty removes the file: off), server (https, or http on this Mac), token (never shown again), detail, kinds, quiet hours; "Save and send a test" sends one.
- Mac notifications: `alerts.mac_alert` reads `mac.json` (git-ignored; absent: on, all kinds, with a sound): `{"off": true, "kinds": [...], "sound": false}`, set from Settings. Every notice is kept by `alerts.remember` with `mac`/`sound` flags and the chat (`{tool, id}`). Agent Sessions.app, once allowed to notify, fetches `/notices?mac=1` every 3 s (`mac=0` while macOS does not let it notify; `alerts.note_mac_app`, `alerts.mac_app_status`, shown on Settings) and posts them itself, so a click opens the chat in its app (`POST /open`), a PR or the page; a chat's notification has Open page, and Mark reviewed when ready for review; each chat keeps only its latest notification, and one that no longer applies (`/summary` `statuses`: the chat stopped waiting, stalling or being ready) leaves Notification Center; while it keeps asking (15 s), the server skips `osascript`, which takes over again when the app stops.
- Browser notifications: `alerts.remember` keeps the last 50 notices; `/notices?after=<id>` serves the newer ones (no `after`: just the latest id). `static/notify.js`, on every page, polls it every 3 s when this browser turned them on in Settings (`localStorage`: `notify`, `notify-kinds`, `notify-last`, shared by tabs so a notice shows once); a click opens the chat or PR. No service worker: only while a tab is open.
- `phone.json` (git-ignored, absent by default) sends notifications through ntfy too: `{"topic": …, "server": …, "token": …, "full": false}`. By default only the brief line goes out (kind of notice and project or repository); `"full": true` sends the prompt or PR title as well. `"kinds"` (wait, review, stalled, overlap, shared, pr, health) picks what reaches the phone; during `"quiet": ["22:00", "08:00"]` alerts are held and sent as one summary when the hours end.
- App icon: `tray/AppIcon.icns`, drawn by `swift tray/make_icon.swift <dir>.iconset` and packed with `iconutil -c icns`; change the script, not the image.
- Startup (Settings, Startup card): `startup.set_login_start` writes the LaunchAgent `~/Library/LaunchAgents/local.agent-sessions.server.plist` (start at login, restart after a crash: `KeepAlive.SuccessfulExit` false; `sessions.py` exits 0 on SIGTERM so `sessions-stop` sticks; it applies from the next login). `startup.set_menu_bar_icon` builds `/Applications/Agent Sessions.app` (`startup.build_menu_bar_app`: Info.plist with `LSUIElement`, the icon `tray/AppIcon.icns`, `swiftc`, ad-hoc `codesign`) when its source is newer, writes `local.agent-sessions.tray.plist` and starts it. A full menu bar hides new items behind the notch, so the icon asks for a place near the right edge (`NSStatusItem` autosave); ⌘-drag moves it. The icon polls `/summary` (`state.summarize_status`: counts by status, chats to look at with tool and id, problems) every 5 s and badges the icon: amber with the count while chats wait, else a red dot (stalled) or a green one (ready for review). A chat in its menu opens in its own app through `POST /open` (marked reviewed, Terminal as fallback; the app sends the page's Origin), holding ⌥ swaps it for Open page, ⌘ for Mark reviewed (ready ones; `POST /reviewed`); opening the app yourself, or again while it runs, opens the page.
- Open in app (`state.open_in_app`): Claude and Codex open the chat by link. Antigravity has no link to one conversation: `antigravity://show` only brings its window forward (`open -a` does not leave a full-screen browser's Space; `antigravity://open` would replace its view with a new chat).
- `reviewed.json` holds chats you marked Reviewed or opened from the page: "tool:id" → the chat's last activity then. Ready for review stays cleared until the chat has newer activity. Git-ignored.
