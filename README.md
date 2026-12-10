# Agent sessions

One local page for your Claude Code, Codex and Antigravity chats from the last 24 hours:
an **All** tab (search by prompt, project, harness or model), a **Waiting for you** group with macOS notifications, open pull requests
by project, and **Open** buttons that resume a chat in its own app (or Terminal).

```sh
sessions-start   # http://127.0.0.1:7340
sessions-stop
```

`sessions-start` / `sessions-stop` live in `~/.local/bin`. Or run `python3 sessions.py` directly.
Python standard library only; uses `gh` (pull requests), `osascript` and `open`.
