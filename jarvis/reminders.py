"""Proactive nudges: tomorrow's tasks check, morning brief, due reminders."""
from __future__ import annotations

import glob
import logging
from datetime import datetime, timedelta

from . import db, notify
from .config import cfg, expand
from .llm import complete, dumps
from .macos import osascript

log = logging.getLogger(__name__)


def tomorrow_notes_exist() -> tuple[bool, str]:
    """Check whether a note for tomorrow exists, by app. Returns (exists, description)."""
    r = cfg().reminders
    tomorrow = (datetime.now() + timedelta(days=1)).date().isoformat()
    app = r.get("notes_app", "file")
    if app == "apple_notes":
        out = osascript(
            f'tell application "Notes" to return count of (notes whose name contains "{tomorrow}")', timeout=15)
        n = int(out) if out and out.isdigit() else 0
        return n > 0, f"Apple Notes titled with {tomorrow}: {n}"
    pattern = str(expand(r.get("notes_glob", "~/Documents/Notes/{date}*.md")).as_posix()).replace("{date}", tomorrow)
    hits = glob.glob(pattern)
    hits = [h for h in hits if len(open(h, errors="ignore").read().strip()) > 20]
    return bool(hits), f"files matching {pattern}: {len(hits)}"


def evening_check() -> None:
    exists, desc = tomorrow_notes_exist()
    log.info("evening check: %s", desc)
    if exists:
        notify.notify("Jarvis", "Tomorrow's tasks are written. Good night prep done.", sound=False)
        return
    ctx = {"open_reminders": db.open_reminders()[:8], "today_top": db.activity_summary(top=6),
           "focus": db.kv_get("current_focus", "")}
    msg = complete(
        "Write ONE friendly sentence (max 25 words) reminding the user they haven't written tomorrow's task list yet, "
        "and suggest the single most important carry-over from today based on the context. No preamble.\n" + dumps(ctx),
        max_tokens=200) or "You haven't written tomorrow's tasks yet."
    notify.notify("Jarvis · tomorrow", msg)


def morning_brief() -> None:
    d = db.day() or {}
    rems = db.open_reminders()[:10]
    learning = db.learning_topics(days=7)[:5]
    yesterday = (datetime.now() - timedelta(days=1)).date().isoformat()
    y_apps = db.app_totals(yesterday)[:6]
    brief = complete(
        f"Good-morning brief for {cfg().get('user_name','the user')}, {datetime.now():%A %d %B}. Under 90 words. "
        "Mention wake time if present, open reminders, what they were learning, and one suggested focus.\n"
        f"TODAY: {dumps(d)}\nREMINDERS: {dumps(rems)}\nLEARNING: {dumps(learning)}\nYESTERDAY APPS: {dumps(y_apps)}",
        max_tokens=400)
    if brief:
        notify.notify("Jarvis · morning", brief, speak=cfg().reminders.get("speak", False))


def fire_due_reminders() -> None:
    for r in db.due_reminders():
        notify.notify("Jarvis · reminder", r["text"])
        db.mark_reminder(r["id"], fired=True)


def nudge_long_focus(max_minutes: int = 90) -> None:
    """If the same window has been in front for a long time, suggest a break."""
    cur = db.current_activity()
    if cur and cur["seconds"] > max_minutes * 60:
        last = db.kv_get("last_break_nudge", "")
        if last != cur["started_at"]:
            notify.notify("Jarvis", f"You've been in {cur['app']} for {cur['seconds']//60} min. Stretch?", sound=False)
            db.kv_set("last_break_nudge", cur["started_at"])
