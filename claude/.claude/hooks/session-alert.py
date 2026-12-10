#!/usr/bin/env python3
"""Stop, StopFailure, and Notification: sends a desktop alert through the
terminal when a Claude session is done, failed, or needs the user.

"Done" means the turn ended with nothing in flight or scheduled, so Claude
won't resume on its own. "Needs input" is a permission prompt (which includes
Claude asking the user a question), an MCP form, or an agent's question. The
alert is an escape sequence written to the session's terminal, so iTerm2
posts it and a click opens that tab. No alert is sent when the session's pane
is the one in front, since the user can already see it.
Claude Code's own alerts are off (preferredNotifChannel), so this is the only
source. Any failure exits quietly: an alert is never worth blocking a session.
"""
import base64
import json
import os
import subprocess
import sys

NEEDS_INPUT = {"permission_prompt", "elicitation_dialog", "elicitation_url_dialog",
               "agent_needs_input"}


def session_tty():
    # The hook itself has no terminal; the claude process above it does.
    pid = os.getpid()
    for _ in range(8):
        out = subprocess.run(["ps", "-o", "ppid=,tty=", "-p", str(pid)],
                             capture_output=True, text=True).stdout.split()
        if len(out) < 2:
            return None
        ppid, tty = out
        if tty not in ("??", "-"):
            return "/dev/" + tty
        pid = int(ppid)
    return None


def session_name(transcript_path):
    """Return the session's /rename title, else its generated title, else None.

    Hook input carries no session name, so this reads the transcript, which
    records a "custom-title" entry for /rename and "ai-title" entries for the
    generated title. The latest entry of each kind wins.
    """
    custom = generated = None
    with open(transcript_path, "rb") as fh:
        for line in fh:
            if b'"custom-title"' in line or b'"ai-title"' in line:
                entry = json.loads(line)
                if entry.get("type") == "custom-title":
                    custom = entry.get("customTitle") or custom
                elif entry.get("type") == "ai-title":
                    generated = entry.get("aiTitle") or generated
    return custom or generated


def alert(event):
    """Return (dot, state, detail) for an event that warrants an alert, else None."""
    name = event.get("hook_event_name")
    if name == "Stop":
        tasks, crons = event.get("background_tasks"), event.get("session_crons")
        # Missing arrays mean the task registry was unreachable, not idle.
        if tasks is None or crons is None or tasks or crons:
            return None
        first = (event.get("last_assistant_message") or "").strip().splitlines()
        return "\U0001F7E2", "done", first[0] if first else ""
    if name == "StopFailure":
        return "\U0001F534", "error", (event.get("last_assistant_message")
                                          or event.get("error") or "")
    if name == "Notification":
        if event.get("notification_type") not in NEEDS_INPUT:
            return None
        return "\U0001F535", "needs input", event.get("message") or ""
    return None


def pane_in_front():
    """Return True when iTerm2 is the frontmost app and this session's pane is
    its current pane.

    Fails open: any missing ID, error, or timeout returns False, so the alert
    goes out.
    """
    pane = os.environ.get("ITERM_SESSION_ID", "").partition(":")[2]
    if not pane:
        return False
    try:
        front = subprocess.run(["lsappinfo", "front"], capture_output=True,
                               text=True, timeout=1).stdout.strip()
        info = subprocess.run(["lsappinfo", "info", "-only", "bundleid", front],
                              capture_output=True, text=True, timeout=1).stdout
        if "com.googlecode.iterm2" not in info:
            return False
        out = subprocess.run(
            ["osascript", "-e", 'tell application "iTerm2" to get unique id'
             " of current session of current window"],
            capture_output=True, text=True, timeout=1)
        return out.returncode == 0 and out.stdout.strip() == pane
    except Exception:
        return False


def b64(text):
    return base64.b64encode(text.encode()).decode()


def main():
    event = json.load(sys.stdin)
    found = alert(event)
    if not found or pane_in_front():
        return
    dot, state, detail = found
    project = os.path.basename(event.get("cwd") or "") or "Claude"
    try:
        name = session_name(event["transcript_path"])
    except Exception:
        name = None
    title = "%s %s: %s" % (dot, name or project, state)
    fields = [("title", title), ("message", detail[:200] or " ")]
    if name:
        fields.append(("subtitle", project))
    tty = session_tty()
    if tty:
        # OSC 1337 Notification sets the title; plain OSC 9 lets iTerm2 pick one.
        with open(tty, "w") as fh:
            fh.write("\x1b]1337;Notification=%s\a"
                     % ";".join("%s=%s" % (k, b64(v)) for k, v in fields))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
