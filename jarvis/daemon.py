"""The always-on process: starts trackers and runs the schedule."""
from __future__ import annotations

import logging
import signal
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from . import db, reminders, quiz
from .analyzers import extract_memories, analyze_learning
from .config import cfg
from .trackers.activity import ActivityTracker
from .trackers.chrome_ai import ChromeAITracker
from .trackers.audio import AudioListener

log = logging.getLogger("jarvis")


def setup_logging(verbose: bool = False) -> None:
    logdir = Path(cfg().data_dir) / "logs"
    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        handlers=[logging.StreamHandler(), logging.FileHandler(logdir / "jarvis.log")])
    for noisy in ("httpx", "httpx2", "httpcore", "httpcore2", "anthropic"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


class Schedule:
    """Minimal scheduler: interval jobs + daily at-time jobs, persisted so restarts don't re-fire."""

    def __init__(self):
        self.jobs: list[tuple[str, callable, callable]] = []  # name, due(now)->bool, fn

    def every(self, name: str, minutes: int, fn):
        def due(now: datetime) -> bool:
            last = db.kv_get(f"last:{name}")
            return not last or datetime.fromisoformat(last) <= now - timedelta(minutes=minutes)
        self.jobs.append((name, due, fn))

    def daily(self, name: str, hhmm: str, fn):
        def due(now: datetime) -> bool:
            h, m = map(int, hhmm.split(":"))
            target = now.replace(hour=h, minute=m, second=0, microsecond=0)
            if now < target:
                return False
            last = db.kv_get(f"last:{name}")
            return not last or datetime.fromisoformat(last) < target
        self.jobs.append((name, due, fn))

    def tick(self) -> None:
        now = datetime.now()
        for name, due, fn in self.jobs:
            try:
                if due(now):
                    db.kv_set(f"last:{name}", now.isoformat(timespec="seconds"))
                    log.info("job %s", name)
                    fn()
            except Exception as e:
                log.exception("job %s failed: %s", name, e)


def build_schedule() -> Schedule:
    c = cfg()
    s = Schedule()
    s.every("extract_memories", int(c.memory.get("extract_every_minutes", 10)), extract_memories)
    if c.chrome_ai.get("enabled", True):
        s.every("analyze_learning", int(c.chrome_ai.get("analyze_every_minutes", 20)), analyze_learning)
    s.every("due_reminders", 1, reminders.fire_due_reminders)
    s.every("focus_nudge", 5, reminders.nudge_long_focus)
    s.daily("evening_check", c.reminders.get("evening_check_time", "21:00"), reminders.evening_check)
    s.daily("morning_brief", c.reminders.get("morning_brief_time", "08:30"), reminders.morning_brief)
    if c.quiz.get("enabled", True):
        for i, t in enumerate(c.quiz.get("times", [])):
            s.daily(f"quiz_{i}", t, lambda: quiz.run_session(interactive=True))
    return s


def run(verbose: bool = False) -> None:
    setup_logging(verbose)
    c = cfg()
    stop = threading.Event()
    threads: list[threading.Thread] = []
    if c.tracking.get("enabled", True):
        threads.append(ActivityTracker(stop))
    if c.chrome_ai.get("enabled", True):
        threads.append(ChromeAITracker(stop))
    if c.audio.get("enabled", False):
        threads.append(AudioListener(stop))
    for t in threads:
        t.start()

    def _stop(*_):
        log.info("stopping")
        stop.set()
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    sched = build_schedule()
    log.info("jarvis daemon up: %s | model %s | data %s", ", ".join(t.name for t in threads), c.llm.model, c.data_dir)
    while not stop.is_set():
        sched.tick()
        stop.wait(30)
    for t in threads:
        t.join(timeout=10)
