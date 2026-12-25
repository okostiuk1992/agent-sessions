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

Dependencies run one way: `common` ← `harness`, `repos`, `github`, `alerts`, `startup` ← `state`, `memc` ← `web` ← `sessions`. `tests/test_architecture.py` enforces it; a new module needs a layer there. Layers:

- `sessions`: entry point and wiring.
- `web`: interface. Thin handlers and rendering.
- `state`: application logic.
- `memc`: adapter to MemConstruct. It uses `repos`; it and `state` do not import each other.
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

- Put each piece of logic in the module that owns it (table above).
- Keep the web layer thin: `web.py` renders pages and translates requests and responses; it does not own workflows such as notifications or archiving. Put new file, database, `git` or `gh` reads in `harness`, `repos`, `github` or `state`, and call them from `web.py`.
- An adapter (`harness`, `repos`, `github`) reads one source. It holds no policy such as when a chat waits or which alert goes out: that belongs in `state`.
- Name functions `<verb>_<subject>` for one specific operation (`prune_marks`, not `handle_chat`); do not add `*_service` / `*_manager` modules or catch-all helpers.
- Validate external data where it enters: harness files, the Antigravity database, `git`/`gh` output, the MemConstruct socket, request parameters, browser storage. Past that point, trust the shapes this code produces: no duplicate shape checks or defaults for fields that are always set.
- Do not add fallbacks that hide failures. Record failed reads in `common.FAILED` / `common.PROBLEMS`. A read that fails must not look like an empty result; a real empty result still works.
- Page JavaScript in `static/` trusts the responses of this server's own endpoints (`/version`, `/notices`). Do not add shape checks there; fix the producer instead. Browser storage is outside data: read it through `stored()` (`static/stored.js`).
- Keep queries and commands apart. A query (`snapshot`, `find`, `recent`, `version`) does not change state; caching its result is fine. A command uses a mutation verb (`archive`, `prune_marks`, `save_mac_settings`) and owns the change. It may return its outcome.
- Make best-effort steps explicit: when a failure is ignored on purpose (a notification that does not send), say so in a comment and record it where it matters.
- Prefer small, explicit functions. Accept local duplication when it keeps the code clear. Add an abstraction only for a second real caller. Do not split code only because it is long.
- Prefer one state value (a string such as `"waiting"`, `"review"`) over several boolean flags.
- Do not change the JSON file formats (`archived.json`, `reviewed.json`, `mac.json`, `phone.json`, `usage.json`) or page URLs unless the change asks for it.
- The pages hold transcripts. Keep the `Host` check on every request and the `Origin` check on every POST. The page shows `git worktree remove` commands; it never runs them.

## Read before you change

Read only the section for the task, and update it in the same change.

| Change | Section |
|---|---|
| Reading a harness's files, sub-agents and their transcripts | [Claude Code](docs/data-sources.md#claude-code), [desktop app](docs/data-sources.md#claude-desktop-app), [Codex](docs/data-sources.md#codex), [Antigravity](docs/data-sources.md#antigravity) |
| Which chat edited a file, unpushed work, file overlaps | [Edited files](docs/data-sources.md#edited-files) |
| Token counts, usage history | [Tokens](docs/data-sources.md#tokens) |
| `codex exec` and `agy -p` runs, background commands | [Review runs](docs/data-sources.md#review-runs-and-background-commands) |
| Requests, scans, caching, live updates | [Server and refresh](docs/how-it-works.md#server-and-refresh) |
| When a chat waits or is ready; Reviewed, Review later and archived marks | [Chat status](docs/how-it-works.md#chat-status) |
| "Cannot read …" warnings | [Health](docs/how-it-works.md#health) |
| `gh` calls, the PR tab | [Pull requests](docs/how-it-works.md#pull-requests) |
| Today, Worktrees, shared folders | [Tabs](docs/how-it-works.md#tabs) |
| Mac, browser and phone alerts | [Notifications](docs/how-it-works.md#notifications) |
| The settings form | [Settings](docs/how-it-works.md#settings) |
| Login start, menu bar app, opening a chat, app icon | [Startup](docs/how-it-works.md#startup-and-the-menu-bar-app) |
| `memc.py`, `/integration`, `/memory/*` | [MemConstruct](docs/how-it-works.md#memconstruct) |
