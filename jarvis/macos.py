"""Thin wrappers around osascript / system tools. Every call is bounded by a timeout
so a missing Automation permission can never hang the daemon."""
from __future__ import annotations

import logging
import re
import subprocess
from datetime import datetime, date

log = logging.getLogger(__name__)


def osascript(script: str, timeout: float = 5.0) -> str | None:
    try:
        r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        log.warning("osascript timed out (grant Automation permission in System Settings > Privacy & Security)")
        return None
    if r.returncode != 0:
        log.debug("osascript error: %s", r.stderr.strip())
        return None
    return r.stdout.strip()


def frontmost_app() -> str | None:
    return osascript('tell application "System Events" to get name of first application process whose frontmost is true')


def frontmost_window_title(app: str) -> str | None:
    safe = app.replace('"', '\\"')
    return osascript(f'tell application "System Events" to tell process "{safe}" to get name of front window')


def chrome_active_tab() -> tuple[str | None, str | None]:
    """(url, title) of Chrome's active tab in the front window, or (None, None)."""
    out = osascript(
        'tell application "Google Chrome"\n'
        ' if (count of windows) = 0 then return ""\n'
        ' set t to active tab of front window\n'
        ' return (URL of t) & "\\n" & (title of t)\n'
        'end tell')
    if not out:
        return None, None
    parts = out.split("\n", 1)
    return parts[0] or None, (parts[1] if len(parts) > 1 else None)


def chrome_tabs() -> list[tuple[str, str]]:
    """All open Chrome tabs as (url, title)."""
    out = osascript(
        'set outList to {}\n'
        'tell application "Google Chrome"\n'
        ' repeat with w in windows\n'
        '  repeat with t in tabs of w\n'
        '   set end of outList to (URL of t) & "\\t" & (title of t)\n'
        '  end repeat\n'
        ' end repeat\n'
        'end tell\n'
        'set AppleScript\'s text item delimiters to "\\n"\n'
        'return outList as text', timeout=8)
    tabs = []
    for line in (out or "").splitlines():
        if "\t" in line:
            u, t = line.split("\t", 1)
            tabs.append((u, t))
    return tabs


def chrome_tab_text(url_substring: str, max_chars: int = 20000) -> str | None:
    """innerText of the first tab whose URL contains url_substring.
    Needs Chrome > View > Developer > Allow JavaScript from Apple Events."""
    safe = url_substring.replace('"', '\\"')
    js = "document.body.innerText"
    out = osascript(
        'tell application "Google Chrome"\n'
        ' repeat with w in windows\n'
        '  repeat with t in tabs of w\n'
        f'   if (URL of t) contains "{safe}" then\n'
        f'    return execute t javascript "{js}"\n'
        '   end if\n'
        '  end repeat\n'
        ' end repeat\n'
        'end tell\n'
        'return ""', timeout=15)
    if not out:
        return None
    return out[-max_chars:]


def idle_seconds() -> float:
    """Seconds since last keyboard/mouse input (HIDIdleTime)."""
    try:
        r = subprocess.run(["ioreg", "-c", "IOHIDSystem", "-d", "4"], capture_output=True, text=True, timeout=5)
        m = re.search(r'"HIDIdleTime" = (\d+)', r.stdout)
        return int(m.group(1)) / 1e9 if m else 0.0
    except Exception:
        return 0.0


def wake_time_today(earliest_hour: int = 4) -> str | None:
    """First boot/wake today (at or after earliest_hour) from pmset's power log."""
    try:
        r = subprocess.run(["pmset", "-g", "log"], capture_output=True, text=True, timeout=20)
    except Exception:
        return None
    today = date.today().isoformat()
    for line in r.stdout.splitlines():
        if not line.startswith(today) or "DarkWake" in line or "Maintenance" in line:
            continue
        if "Wake from" not in line and " Start " not in line:
            continue
        try:
            ts = datetime.strptime(line[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        if ts.hour >= earliest_hour:
            return ts.strftime("%H:%M")
    return None


def battery_and_power() -> str:
    try:
        return subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True, timeout=5).stdout.strip()
    except Exception:
        return ""
