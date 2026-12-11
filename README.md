# Agent sessions

One local page for every Claude Code, Codex and Antigravity chat on this Mac from the last 24 hours, made for running many agents at once.

```sh
./install.sh     # once: links bin/sessions-start and bin/sessions-stop into ~/.local/bin, starts the page, opens Settings
sessions-start   # http://127.0.0.1:7340
sessions-stop
```

In Settings, turn on start at login and the menu bar icon. Or run `python3 sessions.py`. Python standard library only; it uses `git`, `gh` (pull requests), `osascript` (notifications) and `open`.

## Tabs

| Tab | Shows |
|---|---|
| Active | Chats waiting for you (with the question and how long they have waited), stalled ones, and the ones working now |
| All | Every chat from the last 24 hours |
| Waiting | Chats that need an answer or an approval, longest waiting first |
| Ready for review | Chats whose finished work you have not looked at; **Reviewed** or **Open** clears one until it does more |
| Not pushed | Uncommitted and unpushed files, per chat |
| Pull requests | All your open PRs across your `gh` accounts, by repository, with CI checks and review state |
| Today | Per project: today's chats, your commits, PRs opened or merged, tokens |
| Worktrees | Leftover git worktrees, and the command to remove the ones that are safe to remove |

Each row shows your latest prompt (the first one under it), the project, tokens used today, and the chat's sub-agents. Click a chat or a sub-agent for its history, newest first and formatted. **Open** resumes a chat in its own app, **Terminal** in a terminal.

The page also warns when two chats edited the same files, when two active chats share one working folder, and when it cannot read a harness's data.

## Start at login and the menu bar

In **Settings → Startup**: start the page when you log in (macOS restarts it after a crash), and show an icon in the menu bar with how many chats wait for you and the chats to look at. The icon is a small native app, **Agent Sessions** in Applications, built on this Mac the first time (it needs the Xcode Command Line Tools). ⌘-drag it in the menu bar to move it; System Settings → Menu Bar can show or hide it.

## Notifications

macOS notifications when a chat starts waiting, stalls, is ready for review or overlaps another, when a PR's checks fail or a reviewer asks for changes, and when a data source breaks.

To get them on your phone too, open **Settings** (⚙ in the header), set an ntfy topic (or make a random one) and subscribe to it in the [ntfy](https://ntfy.sh) app. The settings live in `phone.json` (git-ignored):

```json
{"topic": "a-long-random-name", "server": "https://ntfy.sh", "kinds": ["wait", "pr"], "quiet": ["22:00", "08:00"]}
```

Only the kind of alert and the project go out, unless you add `"full": true`. `kinds` and `quiet` are optional.

Settings can also turn on **browser notifications**: while a tab of the page is open, the browser shows each alert, and a click opens its chat or pull request.

## Working on it

See `CLAUDE.md`: where each harness keeps its data, the module layout, and the rules the page uses. Tests: `python3 -m unittest discover tests` (also run on every push). The server reloads itself when code changes.
