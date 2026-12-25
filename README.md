# Agent sessions

One local page for every Claude Code, Codex and Antigravity chat on this Mac from the last 24 hours, made for running many agents at once.

![The overview page with sample sessions](docs/overview.png)

This is a personal tool with best-effort support. It reads files that Claude Code, Codex and Antigravity keep for themselves.
Their formats are not documented, so an update to one of them can break a page. The header then shows "Cannot read …".

## Install

You need macOS 13 or later and Python 3.12 or later as `python3` (the one that comes with macOS is older).
`gh`, signed in, adds pull requests. The menu bar icon needs the Xcode Command Line Tools.

```sh
git clone https://github.com/okostiuk1992/agent-sessions.git
cd agent-sessions
./install.sh     # once: links bin/sessions-start and bin/sessions-stop into ~/.local/bin, starts the page, opens Settings
sessions-start   # http://127.0.0.1:7340
sessions-stop
```

In Settings, turn on start at login and the menu bar icon. Or run `python3 sessions.py`. Python standard library only; it uses `git`, `gh` (pull requests), `osascript` (notifications) and `open`.

## Privacy

The page listens on `127.0.0.1` only and refuses requests addressed to another host name, and actions sent by another site.
It has no password: any program or user on this Mac can open it and read your chats.
Your chats stay on this Mac. `gh` asks GitHub for your pull requests, and phone alerts, off by default, go through ntfy.

## Find a session

**Overview** shows pending decisions, failed checks, work in progress, and today's totals.
Select a count to open the corresponding list. Select a project in the header to limit the results.
Use **Navigation** to collapse the sidebar or open the menu on a small screen.

| Page | What it shows |
|---|---|
| In progress | Sessions that need an answer, have stalled, or are running |
| Working | Sessions with an active turn |
| Favorites | Starred sessions in the selected project, including archived sessions |
| All | Sessions from the last 24 hours, excluding archived sessions |
| Waiting | Decision requests with expandable conversation context, sorted by longest wait |
| Ready for review | Finished work that you have not reviewed |
| Stalled | Unfinished turns with no updates for ten minutes |
| Not pushed | Uncommitted and unpushed files for each session |
| File overlaps | Sessions that changed the same unpushed files |
| Pull requests | Open pull requests across your GitHub accounts, with filters for checks and reviews |
| Worktrees | Extra Git worktrees and cleanup commands that you can copy |
| Today | Sessions, commits, pull requests, and tokens for each project |
| Activity | Up to 200 recent prompts and replies from the last 24 hours |
| Usage | Today's tokens by agent, project, and session model, plus daily and weekly totals |

Press **⌘K** or **Ctrl+K** to find a page, project, or session. Session results follow the project selection.
Use the arrow keys to select a result. Press Enter to open it.
Use **Filters** to select a status or show file overlaps.
Select **Save view** to save search text, filters, sorting, and row density in this browser.
For compact rows alone, use **Saved views** and select **Save current layout**.
**Saved views** lists views for the selected project or **All projects**.
Select a name to apply the view. The browser remembers the last applied view for that project selection.
Use the menu beside a name to rename, update, or delete a view. Select **Reset** to stop applying it.

Select a prompt to inspect its messages, subagents, and Git changes.
Use **Full transcript** to open the session page. Press Escape to close the preview.
**Open** resumes the session in its app. The **More actions** menu includes **Terminal**.
In **Ready for review**, select **View changed files** to see the files the agent edited since your last message.
Use J and K to select a session. Press Shift+R to mark it reviewed. Press Shift+L to review it later.
**Mark all reviewed** applies to visible sessions in expanded groups. **Undo** reverses the last queue action until you leave the page or the session changes.

Opening a session leaves its review pending. Select **Mark reviewed** to clear the request until the agent does more work.
Select **Review later** to move the session to the deferred list. Use **Reopen review** in All to restore a request.
**Hide locally** hides a session only in Agent Sessions. **Archive in Codex** requests a Codex archive.
If the Codex command fails, Agent Sessions hides the session locally.

The page also warns when two chats edited the same files, when two active chats share one working folder, and when it cannot read a harness's data.

## Start at login and the menu bar

In **Settings → Startup**: start the page when you log in (macOS restarts it after a crash), and show an icon in the menu bar with how many chats wait for you and the chats to look at. The icon is a small native app, **Agent Sessions** in Applications, built on this Mac the first time (it needs the Xcode Command Line Tools). ⌘-drag it in the menu bar to move it; System Settings → Menu Bar can show or hide it.

## Notifications

macOS notifications when a chat starts waiting, stalls, is ready for review or overlaps another, when a PR's checks fail or a reviewer asks for changes, and when a data source breaks.

To get them on your phone too, open **Settings** at the top right, set an ntfy topic (or make a random one) and subscribe to it in the [ntfy](https://ntfy.sh) app. The settings live in `phone.json` (git-ignored):

```json
{"topic": "a-long-random-name", "server": "https://ntfy.sh", "kinds": ["wait", "pr"], "quiet": ["22:00", "08:00"]}
```

Only the kind of alert and the project go out, unless you add `"full": true`. `kinds` and `quiet` are optional.

Settings can also turn on **browser notifications**: while a tab of the page is open, the browser shows each alert, and a click opens its chat or pull request.

## Working on it

See `CLAUDE.md` for the module layout and the code rules, [docs/data-sources.md](docs/data-sources.md) for where each harness keeps its data, and [docs/how-it-works.md](docs/how-it-works.md) for how the page works. Tests: `python3 -m unittest discover tests` (also run on every push). The server reloads itself when code changes.

## Review a session with MemConstruct

[MemConstruct](https://github.com/okostiuk1992/mem-construct) keeps verified project memory for coding agents.
Start `memc ui` under the same local account. The connection is optional.
In MemConstruct, open **Overview** and select **Connect Agent Sessions**.
The new tab redeems a single-use ticket through the private socket. The ticket expires after 60 seconds.
Open a new connection after you close that tab or restart Agent Sessions.
Opening a chat from MemConstruct also authorizes the new tab. Direct visits still work without memory access.
The watcher saves the last observed daily token totals for 28 days in `~/Library/Application Support/Agent Sessions/usage.json`.
This file contains dates, totals, and project path hashes. It excludes prompts and session IDs.
Days can be incomplete when the watcher stops or an agent cannot report usage.

**Overview** shows project review queues. **Usage** shows tokens and memory counts for linked chats.
Select a session to see counts for delivered, created, verified and pending memories.
The apps match Git worktrees by their common directory. A task link requires a matching agent and recorded session ID.

For file overlaps, MemConstruct matches file names to project domains.
A preview can show up to three active memory excerpts. Check the changes before you assume a conflict.

Open a session in **Ready for review**. Use **Finish session** to review proposed memories and sharing options.
**Mark session reviewed** only clears the local review notice. Each memory decision and export needs a separate action.

The apps use a private local socket. Agent Sessions sends repository hashes, session identifiers, statuses, token totals and up to 30 relative overlap paths per chat.
MemConstruct returns counts, task identifiers, navigation keys and short verified claims.
The connection excludes prompts, transcripts, proofs and the MemConstruct UI token.
Set `MEMC_SESSION_LINK=0` before you start either app to disable the connection.

## License

[MIT](LICENSE)
