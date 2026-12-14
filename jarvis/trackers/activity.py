"""Samples the frontmost app / window / Chrome tab and records activity blocks.
Also records the wake time for the day."""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime
from urllib.parse import urlparse

from .. import db
from ..config import cfg
from .. import macos

log = logging.getLogger(__name__)


class ActivityTracker(threading.Thread):
    def __init__(self, stop: threading.Event):
        super().__init__(name="activity", daemon=True)
        self.stop = stop
        self.cur: tuple[str, str | None, str | None] | None = None
        self.cur_start: datetime | None = None
        self.wake_recorded_for: str | None = None

    def sample(self) -> tuple[str, str | None, str | None] | None:
        app = macos.frontmost_app()
        if not app or app in cfg().tracking.get("ignore_apps", []):
            return None
        title, url = None, None
        if app == "Google Chrome":
            url, title = macos.chrome_active_tab()
            if url:
                url = url.split("#")[0][:500]
        else:
            title = macos.frontmost_window_title(app)
        return app, (title or "")[:300] or None, url

    def flush(self, end: datetime) -> None:
        if self.cur and self.cur_start:
            secs = int((end - self.cur_start).total_seconds())
            app, title, url = self.cur
            db.add_activity(self.cur_start.isoformat(timespec="seconds"), end.isoformat(timespec="seconds"),
                            app, title, url, secs)
        self.cur, self.cur_start = None, None

    def record_wake(self) -> None:
        today = datetime.now().date().isoformat()
        if self.wake_recorded_for == today:
            return
        d = db.day(today)
        if d and d.get("wake_time"):
            self.wake_recorded_for = today
            return
        wt = macos.wake_time_today(cfg().wake.get("earliest_hour", 4)) or datetime.now().strftime("%H:%M")
        db.set_wake(today, wt)
        self.wake_recorded_for = today
        log.info("wake time for %s recorded as %s", today, wt)

    def run(self) -> None:
        poll = int(cfg().tracking.get("poll_seconds", 15))
        idle_after = int(cfg().tracking.get("idle_after_seconds", 300))
        log.info("activity tracker started (poll %ss)", poll)
        while not self.stop.is_set():
            now = datetime.now()
            try:
                self.record_wake()
                if macos.idle_seconds() > idle_after:
                    self.flush(now)
                else:
                    s = self.sample()
                    if s != self.cur:
                        self.flush(now)
                        if s:
                            self.cur, self.cur_start = s, now
            except Exception as e:  # never die
                log.exception("activity sample failed: %s", e)
            self.stop.wait(poll)
        self.flush(datetime.now())


def host_of(url: str | None) -> str:
    try:
        return urlparse(url or "").hostname or ""
    except Exception:
        return ""
