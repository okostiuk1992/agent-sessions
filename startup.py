"""Startup: the page at login, and the menu bar icon (Agent Sessions.app),
through LaunchAgents."""
import os
import plistlib
import shutil
import subprocess
import sys

from common import HOME


HERE = os.path.dirname(os.path.abspath(__file__))
SERVER_LABEL, TRAY_LABEL = "local.agent-sessions.server", "local.agent-sessions.tray"
TRAY_SOURCE = os.path.join(HERE, "tray", "AgentSessionsTray.swift")
TRAY_ICON = os.path.join(HERE, "tray", "AppIcon.icns")  # drawn by tray/make_icon.swift
TRAY_BUNDLE = "/Applications/Agent Sessions.app"  # an app, so it shows in Applications and in System Settings → Menu Bar
TRAY_APP = os.path.join(TRAY_BUNDLE, "Contents", "MacOS", "AgentSessions")


def _launch_agent(label):
    return os.path.join(HOME, "Library", "LaunchAgents", f"{label}.plist")


def read_startup():
    """Whether the page starts at login and the menu bar icon shows: their LaunchAgents exist."""
    return {"login": os.path.exists(_launch_agent(SERVER_LABEL)), "tray": os.path.exists(_launch_agent(TRAY_LABEL))}


def _write_launch_agent(label, settings):
    os.makedirs(os.path.dirname(_launch_agent(label)), exist_ok=True)
    with open(_launch_agent(label), "wb") as f:
        plistlib.dump({"Label": label, "RunAtLoad": True, **settings}, f)


def set_login_start(on):
    """Start the page when you log in, through a LaunchAgent, or stop doing
    so. macOS restarts it if it crashes, not when sessions-stop ends it (exit
    status 0). It takes effect at the next login: the page running now keeps running."""
    if not on:
        if os.path.exists(_launch_agent(SERVER_LABEL)):
            os.remove(_launch_agent(SERVER_LABEL))
        return ""
    log = os.path.join(HERE, "server.log")
    _write_launch_agent(SERVER_LABEL, {"ProgramArguments": [sys.executable, os.path.join(HERE, "sessions.py")], "WorkingDirectory": HERE,
                                       "KeepAlive": {"SuccessfulExit": False}, "ThrottleInterval": 10, "StandardOutPath": log,
                                       "StandardErrorPath": log, "EnvironmentVariables": {"PATH": os.environ.get("PATH", "/usr/bin:/bin")}})
    return ""


def set_menu_bar_icon(on):
    """Show the menu bar icon now and at each login, building it first when
    its source changed; or quit it and stop starting it. Returns what went wrong, or ""."""
    domain = f"gui/{os.getuid()}"
    # Best effort: an icon that is not running has nothing to stop.
    subprocess.run(["launchctl", "bootout", f"{domain}/{TRAY_LABEL}"], capture_output=True)
    if not on:
        if os.path.exists(_launch_agent(TRAY_LABEL)):
            os.remove(_launch_agent(TRAY_LABEL))
        return ""
    if not os.path.exists(TRAY_APP) or os.path.getmtime(TRAY_APP) < max(os.path.getmtime(TRAY_SOURCE), os.path.getmtime(TRAY_ICON)):
        error = build_menu_bar_app()
        if error:
            return error
    _write_launch_agent(TRAY_LABEL, {"ProgramArguments": [TRAY_APP], "ProcessType": "Interactive",
                                     "StandardErrorPath": os.path.join(HERE, "tray.log")})
    started = subprocess.run(["launchctl", "bootstrap", domain, _launch_agent(TRAY_LABEL)], capture_output=True, text=True)
    return "" if started.returncode == 0 else f"Saved for the next login, but it did not start now: {started.stderr.strip()}"


def build_menu_bar_app():
    """Build Agent Sessions.app in /Applications from tray/AgentSessionsTray.swift:
    an Info.plist that keeps it out of the Dock (LSUIElement), its icon, the
    compiled program, and an ad-hoc signature. Returns what went wrong, or ""."""
    os.makedirs(os.path.dirname(TRAY_APP), exist_ok=True)
    os.makedirs(os.path.join(TRAY_BUNDLE, "Contents", "Resources"), exist_ok=True)
    shutil.copyfile(TRAY_ICON, os.path.join(TRAY_BUNDLE, "Contents", "Resources", "AppIcon.icns"))
    with open(os.path.join(TRAY_BUNDLE, "Contents", "Info.plist"), "wb") as f:
        plistlib.dump({"CFBundleIdentifier": TRAY_LABEL, "CFBundleName": "Agent Sessions", "CFBundleDisplayName": "Agent Sessions",
                       "CFBundleExecutable": "AgentSessions", "CFBundlePackageType": "APPL", "CFBundleShortVersionString": "1.0",
                       "CFBundleVersion": "1", "CFBundleIconFile": "AppIcon", "LSUIElement": True, "LSMinimumSystemVersion": "13.0"}, f)
    for step in (["swiftc", "-O", TRAY_SOURCE, "-o", TRAY_APP], ["codesign", "--force", "--sign", "-", TRAY_BUNDLE]):
        done = subprocess.run(step, capture_output=True, text=True, timeout=600)
        if done.returncode:
            return f"Could not build the menu bar app ({step[0]}): {(done.stderr.strip().splitlines() or ['failed'])[-1]}"
    return ""


def save_startup_settings(form):
    """Apply the Settings form's Startup switches, changing only what changed. Returns what went wrong, or ""."""
    now = read_startup()
    errors = []
    if bool(form.get("login_start")) != now["login"]:
        errors.append(set_login_start(bool(form.get("login_start"))))
    if bool(form.get("menu_bar")) != now["tray"]:
        errors.append(set_menu_bar_icon(bool(form.get("menu_bar"))))
    return " ".join(e for e in errors if e)
