#!/usr/bin/env python3
"""One local page for every Claude Code, Codex and Antigravity session on this Mac.

Run: python3 sessions.py   then open http://127.0.0.1:7340
"Open" starts the session again in Terminal with its own tool, in its folder.
"""
import io
import os
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime
from http.server import ThreadingHTTPServer

from common import PORT
import memc
from state import snapshot, watch_for_waiting, watch_prs
from web import Handler, STATIC


class StampedLog(io.TextIOBase):
    """Starts each line with the local time: what is printed, and the tracebacks Python writes itself."""

    def __init__(self, stream):
        self.stream, self.partial = stream, threading.local()  # each thread's unfinished line
        self.writing = threading.Lock()  # text streams are not safe to share between threads

    def write(self, text):
        *lines, self.partial.text = (getattr(self.partial, "text", "") + text).split("\n")
        if lines:
            with self.writing:
                self.stream.write("".join(f"{datetime.now():%Y-%m-%d %H:%M:%S} {line}\n" for line in lines))
                self.stream.flush()  # server.log is a file: unflushed lines would come late and out of order
        return len(text)


def reload_on_change():
    """Restart this server when one of its .py files or static/ changes, once
    the new code imports; until then the old code keeps serving."""
    def stamp():
        # listdir raises when it cannot read a folder; glob would show it as empty, which looks like a change.
        here = os.path.dirname(os.path.abspath(__file__))
        files = [os.path.join(here, f) for f in os.listdir(here) if f.endswith(".py")] + [os.path.join(STATIC, f) for f in os.listdir(STATIC)]
        return {f: os.path.getmtime(f) for f in files if not os.path.basename(f).startswith(".")}
    try:
        last = stamp()
    except OSError:
        last = None  # what changes meanwhile is unknown: the first readable stamp counts as a change
    while True:
        time.sleep(1)
        try:
            now = stamp()
        except OSError:  # a file mid-save
            continue
        if now == last:
            continue
        try:
            check = subprocess.run([sys.executable, "-c", "import sessions"], cwd=os.path.dirname(STATIC), capture_output=True, text=True)
            if not check.returncode:
                print("code changed: restarting", flush=True)
                os.execv(sys.executable, [sys.executable, *sys.argv])
        except OSError as error:  # such as too many open files: the change still waits, so try again
            print("reload failed, trying again:", error, flush=True)
            continue
        last = now
        print("reload skipped:", (check.stderr.strip().splitlines() or ["?"])[-1], flush=True)


if __name__ == "__main__":
    sys.stdout = sys.stderr = StampedLog(sys.stderr)
    # A stop (sessions-stop, or logging out) exits with status 0, so the login LaunchAgent restarts the page only after a crash.
    signal.signal(signal.SIGTERM, lambda *_: os._exit(0))
    threading.Thread(target=watch_for_waiting, daemon=True).start()
    threading.Thread(target=watch_prs, daemon=True).start()
    threading.Thread(target=reload_on_change, daemon=True).start()
    threading.Thread(target=memc.watch, args=(snapshot,), daemon=True).start()
    print(f"Agent sessions on http://127.0.0.1:{PORT}")
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
