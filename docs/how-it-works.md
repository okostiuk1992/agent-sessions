# How it works

What the page does and why. Update the section when the behavior changes.

## Server and refresh

- The server listens on 127.0.0.1 and answers only requests whose `Host` is `127.0.0.1` or `localhost` with its port (`Handler._refuse_foreign_host`, against DNS rebinding: the pages hold transcripts); a POST also needs the page's own `Origin`.
- A watcher thread rebuilds `snapshot()` every 5 s and sends notifications; another refreshes pull requests every 30 s, so slow `gh` calls never hold the chats up. Pages read the snapshot and do not rescan; an open page polls `/version` (a digest of what it shows; `?tool=…&id=…` for one chat's page) every 2 s and reloads only when it changes.
- One scan runs at a time (`state.snapshot`): requests that arrive before the first scan ends share it, and a refresh starts its own after the running one. `repos.repo_state` keeps git status for 60 s (`GIT_TTL`) per repository, and one thread reads it at a time. Overlapping scans once used up the server's 256 open files.
- Each line the running server writes to `server.log`, tracebacks included, starts with the local time (`sessions.StampedLog`). Commands it starts and errors before it starts write plain lines.

## Chat status

- Chat status: `s["status"]` is one of `state.STATUSES` (waiting, stalled, active, review, idle; the first that applies wins) with `s["detail"]` the waiting reason or review note (`state.chat_status`). Later passes may only move review to idle (Reviewed marks, working side sessions or sub-agents) or idle to review (Antigravity's changed files).
- Waiting from text: with no tool or app signal, a finished turn waits when its final message's first or last paragraph (code blocks left out, and a message drafted for someone else: "Hi Sam…" to its sign-off, `state._drop_draft`) asks something: a request such as "please confirm", "should I", "want me to", a request to act ("please sign in", "return control", "once you…"; not "please note/see"), or a line ending in "?" (`state.asks`).
- Codex app approvals: Codex writes no record of a request to use an app (the desktop app logs only your answer), so an unfinished computer-use call (`js` with `cua.getApp(…)`, `s["app_request"]`) older than `state.APP_APPROVAL` (15 s) counts as waiting. Other Codex approvals cannot be seen.
- `archived.json` holds chats hidden on this page (Claude Code and Antigravity have no archive command). It is git-ignored. Old entries in it and in `reviewed.json` are removed by `state.prune_marks`, which the watcher runs after each scan; building the snapshot writes nothing.
- `reviewed.json` holds chats you marked Reviewed ("tool:id") or Review later ("later:tool:id") → the chat's last activity then. Ready for review stays cleared until the chat has newer activity. `state.review_batch` checks and saves every decision. Opening a chat leaves its review pending. Git-ignored.

## Health

- Health: a failed read is recorded per source: `common.FAILED` for files read through `_cached(path, parse, source)` (counted when read in the current scan, `common.READ`), `repos.GIT_FAILURES` for git commands (`_git(..., expected=True)` when failing is an answer: not a repository, no upstream, no email, no commits), and `common.PROBLEMS` for the Antigravity database, GitHub searches and this page's own JSON files (`_read_json`: absent means defaults; unreadable is recorded). One that lasts a minute shows in the header as "Cannot read …" and sends a notification. A Codex file without `session_meta` counts as failed: the format changed.

## Pull requests

- `gh` runs from `~`: inside a repository it takes its host from the git remote, and SSH host aliases break it. Each of the user's `gh` accounts is tried in turn.
- Pull requests: every open PR any account authored (`gh search prs --author @me`, cached 2 min), plus PRs the chats mention; the PR tab is not limited to 24 hours.

## Tabs

- Today tab: per project, today's chats, your commits (`repos.commits_today`: `git log --all` by `user.email`, stashes and merges left out, marked when on no remote branch) and your PRs opened or merged today (`github.prs_today`, `gh search prs --created/--merged-at`, refreshed by the PR thread), plus tokens.
- Worktrees tab: each project's extra git worktrees (`repos.worktrees`), with one status from `state.list_worktrees` (gone, safe, kept with reasons): "safe to remove" when no chat works in one and nothing is uncommitted or unpushed; the page shows the `git worktree remove` / `prune` command and never runs it.
- Shared folders: chats active at once in one working tree (`git rev-parse --show-toplevel`; each worktree is its own) get a "Same folder as" warning and a notification.

## Notifications

- Mac notifications: `alerts.mac_alert` reads `mac.json` (git-ignored; absent: on, all kinds, with a sound): `{"off": true, "kinds": [...], "sound": false}`, set from Settings. Every notice is kept by `alerts.remember` with `mac`/`sound` flags and the chat (`{tool, id}`). Agent Sessions.app, once allowed to notify, fetches `/notices?mac=1` every 3 s (`mac=0` while macOS does not let it notify; `alerts.note_mac_app`, `alerts.mac_app_status`, shown on Settings) and posts them itself, so a click opens the chat in its app (`POST /open`), a PR or the page; a chat's notification has Open page, and Mark reviewed when ready for review; each chat keeps only its latest notification, and one that no longer applies (`/summary` `statuses`: the chat stopped waiting, stalling or being ready) leaves Notification Center; while it keeps asking (15 s), the server skips `osascript`, which takes over again when the app stops.
- Browser notifications: `alerts.remember` keeps the last 50 notices; `/notices?after=<id>` serves the newer ones (no `after`: just the latest id). `static/notify.js`, on every page, polls it every 3 s when this browser turned them on in Settings (`localStorage`: `notify`, `notify-kinds`, `notify-last`, shared by tabs so a notice shows once); a click opens the chat or PR. No service worker: only while a tab is open.
- `phone.json` (git-ignored, absent by default) sends notifications through ntfy too: `{"topic": …, "server": …, "token": …, "full": false}`. By default only the brief line goes out (kind of notice and project or repository); `"full": true` sends the prompt or PR title as well. `"kinds"` (wait, review, stalled, overlap, shared, pr, health) picks what reaches the phone; during `"quiet": ["22:00", "08:00"]` alerts are held and sent as one summary when the hours end.

## Settings

- Settings page (`/settings`, a link at the right of the header, same shell as the tabs: `web.settings_html` inside `index_page`, outside `#results` so live updates leave the form alone): one form. One section shows at a time: the links at the top are tabs, the address picks the section (`/settings#phone`), and `sessionStorage` (`settings-section`) returns a save to the section it left. The Mac, startup and phone sections stay in the form, so one save covers all of them; a tab is marked while its section has an unsaved change. The Browser and Appearance sections are outside the form: their choices are kept in this browser (`localStorage`: `notify`, `notify-kinds`, `theme`) and apply at once. Each section is a list of rows (`web._setting_row`): the name of the setting and one line of help on the left, its control on the right, or below on a narrow screen. "Where alerts go" has a row per alert kind with Mac / Browser / Phone buttons (checkboxes, fields `mac_kinds`, `phone_kinds`; the browser choice in `localStorage`), then a section per channel. An on/off or other small fixed choice is a segmented control (`web._segments`: radio inputs drawn as buttons); Off has an empty value, and `common.read_switch` reads an empty or absent value as off. A save bar appears on change. It edits `mac.json` and `phone.json` through `alerts.save_mac_settings` / `alerts.save_phone_settings`: topic (empty removes the file: off), server (https, or http on this Mac), token (never shown again), detail, kinds, quiet hours; "Save and send a test" sends one.

## Startup and the menu bar app

- Startup (Settings, Startup card): `startup.set_login_start` writes the LaunchAgent `~/Library/LaunchAgents/local.agent-sessions.server.plist` (start at login, restart after a crash: `KeepAlive.SuccessfulExit` false; `sessions.py` exits 0 on SIGTERM so `sessions-stop` sticks; it applies from the next login). `startup.set_menu_bar_icon` builds `/Applications/Agent Sessions.app` (`startup.build_menu_bar_app`: Info.plist with `LSUIElement`, the icon `tray/AppIcon.icns`, `swiftc`, ad-hoc `codesign`) when its source is newer, writes `local.agent-sessions.tray.plist` and starts it. A full menu bar hides new items behind the notch, so the icon asks for a place near the right edge (`NSStatusItem` autosave); ⌘-drag moves it. The icon polls `/summary` (`state.summarize_status`: counts by status, chats to look at with tool and id, problems) every 5 s and badges the icon: amber with the count while chats wait, else a red dot (stalled) or a green one (ready for review). A chat in its menu opens in its own app through `POST /open` (Terminal as fallback; the app sends the page's Origin), holding ⌥ swaps it for Open page, ⌘ for Mark reviewed (ready ones; `POST /reviewed`); opening the app yourself, or again while it runs, opens the page.
- Open in app (`state.open_in_app`): Claude and Codex open the chat by link. Antigravity has no link to one conversation: `antigravity://show` only brings its window forward (`open -a` does not leave a full-screen browser's Space; `antigravity://open` would replace its view with a new chat).
- App icon: `tray/AppIcon.icns`, drawn by `swift tray/make_icon.swift <dir>.iconset` and packed with `iconutil -c icns`; change the script, not the image.

## MemConstruct

- Optional (`memc.py`): `memc.watch` sends metadata about chats and sub-agents in Git repositories every 12 s to MemConstruct over a private Unix socket (`~/.memconstruct-links/mc-*.sock`; only folders and sockets this account owns with no group or other access) and replaces the last reply, which expires after 35 s. `MEMC_SESSION_LINK=0` turns it off. The README says what is sent and what is not: prompts and transcripts never are.
- `/memory/connect` exchanges a single-use ticket from MemConstruct for an access key (`static/companion.js`). With that key, `/integration` returns the project data and `/memory/open` opens an item in MemConstruct and returns whether it opened. Without it the page works, but shows no memory data. A page with no key and no ticket does not ask `/integration`.
