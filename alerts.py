"""Alerts: where each notice goes (this Mac, the phone through ntfy, open
pages and Agent Sessions.app), and the Mac and phone settings."""
import json
import os
import re
import subprocess
import threading
import time
import urllib.request
from datetime import datetime

from common import _read_json, read_switch


def notify(title, message, brief="", kind=None, url="/", chat=None):
    """A notification on this Mac, on your phone when phone.json says so, and
    in open pages that turned browser notifications on (they read recent())."""
    mac_alert(title, message, kind, url, chat)
    send_phone(title, message, brief, kind)


_recent = []  # the latest notices, for open pages and the menu bar app: {id, at, title, message, kind, url, chat, mac, sound}


def remember(title, message, kind, url, chat=None, mac=False, sound=False):
    """Keep a notice for the pages and the app that read recent(). chat:
    {"tool", "id"} when it is about one; mac and sound: whether this Mac shows it, with a sound."""
    _recent.append({"id": (_recent[-1]["id"] + 1) if _recent else int(time.time() * 1000), "at": time.time(),
                    "title": title, "message": message, "kind": kind, "url": url, "chat": chat, "mac": mac, "sound": sound})
    del _recent[:-50]


_mac_app = {"seen": 0.0, "allowed": False}  # Agent Sessions.app's last fetch of notices, and whether macOS lets it notify


def note_mac_app(allowed):
    """Agent Sessions.app fetched notices. While it keeps coming and may
    notify, it shows Mac notifications instead of osascript, so a click can open the chat."""
    _mac_app.update(seen=time.time(), allowed=allowed)


def mac_app_status(now=None):
    """Who shows this Mac's notifications: "app" (Agent Sessions.app), "not_allowed"
    (it runs, but macOS does not let it notify: osascript does) or "not_running" (osascript does)."""
    if (now or time.time()) - _mac_app["seen"] > 15:  # it asks every 3 s
        return "not_running"
    return "app" if _mac_app["allowed"] else "not_allowed"


def recent(after):
    """Notices newer than the id after; with no after, none, but the latest id to count from."""
    latest = _recent[-1]["id"] if _recent else 0
    return {"latest": latest, "notices": [n for n in _recent if after is not None and n["id"] > after]}


PHONE_KINDS = {"wait": "A chat waits for you", "review": "A chat is ready for review", "stalled": "A chat stalled",
               "overlap": "Two chats edited the same files", "shared": "Two active chats share a folder",
               "pr": "A pull request fails its checks or gets changes requested", "health": "The page cannot read a harness's data"}


def save_phone_settings(form):
    """Write phone.json from the Settings form, or remove it when the topic is
    empty (phone notifications off). form: field -> list of values.
    Returns an error to show, or "" when saved."""
    one = lambda name: (form.get(name) or [""])[0].strip()
    topic, server = one("topic"), one("server") or "https://ntfy.sh"
    if not topic:
        if os.path.exists(PHONE_FILE):
            os.remove(PHONE_FILE)
        return ""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", topic):
        return "A topic is 1 to 64 letters, digits, - or _."
    if not re.match(r"https://|http://(127\.0\.0\.1|localhost)[:/]", server):
        return "The server must be an https:// address (or http:// on this Mac)."
    config = {"topic": topic, "server": server.rstrip("/")}
    old = _read_json(PHONE_FILE) or {}
    token = one("token") or ("" if one("clear_token") else old.get("token", ""))
    if token:
        config["token"] = token
    if one("detail") == "full":
        config["full"] = True
    kinds = [k for k in form.get("phone_kinds", []) if k in PHONE_KINDS]
    if len(kinds) != len(PHONE_KINDS):
        config["kinds"] = kinds
    if one("quiet_on"):
        start, end = one("quiet_start"), one("quiet_end")
        if not all(re.fullmatch(r"[0-2]\d:[0-5]\d", t) for t in (start, end)):
            return "Quiet hours need a start and an end, such as 22:00 and 08:00."
        config["quiet"] = [start, end]
    with open(PHONE_FILE + ".new", "w") as f:
        json.dump(config, f, indent=1)
    os.replace(PHONE_FILE + ".new", PHONE_FILE)
    return ""


def _quiet(config, now=None):
    """Whether now falls in phone.json's quiet hours, e.g. ["22:00", "08:00"] (may cross midnight)."""
    span = config.get("quiet")
    if not (isinstance(span, list) and len(span) == 2):
        return False
    at = (now or datetime.now()).strftime("%H:%M")
    start, end = span
    return start <= at < end if start <= end else at >= start or at < end


_held = []  # brief lines held during quiet hours


def flush_phone(now=None):
    """Once quiet hours end, send what they held as one summary, e.g. "While quiet: 2 Waiting for you, 1 Ready for review"."""
    config = _read_json(PHONE_FILE) or {}
    if not _held or _quiet(config, now):
        return None
    counts = {}
    for brief in _held:
        label = brief.split(" · ")[0]
        counts[label] = counts.get(label, 0) + 1
    _held.clear()
    summary = "While quiet: " + ", ".join(f"{n} {label}" for label, n in counts.items())
    return _post_phone(config, "Agent sessions", summary)


MAC_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mac.json")


def mac_alert(title, message, kind=None, url="/", chat=None):
    """A notification on this Mac, unless mac.json turns them off or leaves
    this kind out: {"off": true, "kinds": ["wait", "pr"], "sound": false}
    (absent: all kinds, with a sound). Agent Sessions.app shows it while it
    listens, so a click opens the chat; otherwise osascript does. Either way
    the notice is kept for recent(). Returns whether this Mac shows it."""
    config = _read_json(MAC_FILE) or {}
    show = config.get("off") is not True and not (isinstance(config.get("kinds"), list) and kind and kind not in config["kinds"])
    sound = config.get("sound") is not False
    remember(title, message, kind, url, chat, mac=show, sound=sound)
    if show and mac_app_status() != "app":
        script = f"display notification {json.dumps(message)} with title {json.dumps(title)}{' sound name \"Glass\"' if sound else ''}"
        subprocess.run(["osascript", "-e", script], check=False)  # best effort: a notification macOS refuses is not worth stopping for
    return show


def save_mac_settings(form):
    """Write mac.json from the Settings form; with everything at its default, remove it."""
    config = {}
    if not read_switch(form, "mac_on"):
        config["off"] = True
    if not read_switch(form, "mac_sound"):
        config["sound"] = False
    kinds = [k for k in form.get("mac_kinds", []) if k in PHONE_KINDS]
    if len(kinds) != len(PHONE_KINDS):
        config["kinds"] = kinds
    if not config:
        if os.path.exists(MAC_FILE):
            os.remove(MAC_FILE)
        return ""
    with open(MAC_FILE + ".new", "w") as f:
        json.dump(config, f, indent=1)
    os.replace(MAC_FILE + ".new", MAC_FILE)
    return ""


PHONE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "phone.json")


def send_phone(title, message, brief, kind=None):
    """Send a notification through ntfy when phone.json names a topic:
    {"topic": "…", "server": "https://ntfy.sh", "token": "…", "full": false,
    "kinds": ["wait", "pr"], "quiet": ["22:00", "08:00"]}. "kinds" picks
    which notices go to the phone (all by default); during "quiet" hours they
    are held and sent as one summary when the hours end.
    Off without the file. By default only the brief line goes out (the kind
    of notice and the project or repository), no prompt, question or PR title;
    "full": true sends what the Mac shows. Sent from a thread of its own, so
    a slow network never holds the scan up. Returns that thread, or None."""
    config = _read_json(PHONE_FILE) or {}
    if not config.get("topic"):
        return None
    if isinstance(config.get("kinds"), list) and kind and kind not in config["kinds"]:
        return None  # a kind you keep on the Mac
    if _quiet(config):
        _held.append(brief or title)
        return None
    full = config.get("full") is True
    return _post_phone(config, title if full else "Agent sessions", message if full else brief or title)


def _post_phone(config, title, message):
    """Post one notification to the ntfy topic, from a thread of its own; returns the thread."""
    if not config.get("topic"):
        return None
    data = json.dumps({"topic": config["topic"], "title": title, "message": message}).encode()
    headers = {"Content-Type": "application/json", **({"Authorization": f"Bearer {config['token']}"} if config.get("token") else {})}
    request = urllib.request.Request(config.get("server", "https://ntfy.sh").rstrip("/"), data=data, headers=headers)

    def post():
        try:
            urllib.request.urlopen(request, timeout=10).close()
        except OSError as error:  # best effort: the network may be down; server.log keeps the reason
            print("phone notification:", error, flush=True)

    thread = threading.Thread(target=post, daemon=True)
    thread.start()
    return thread


def read_mac_settings():
    return _read_json(MAC_FILE) or {}


def read_phone_settings():
    return _read_json(PHONE_FILE) or {}
