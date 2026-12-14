"""Captures the text of the user's conversations with AI chatbots open in Chrome.
Snapshots are diffed so only new text is stored."""
from __future__ import annotations

import hashlib
import logging
import threading

from .. import db, macos
from ..config import cfg
from .activity import host_of

log = logging.getLogger(__name__)


def ai_tabs() -> list[tuple[str, str]]:
    hosts = cfg().chrome_ai.get("ai_hosts", [])
    out = []
    for url, title in macos.chrome_tabs():
        h = host_of(url)
        if any(h == a or h.endswith("." + a) for a in hosts):
            out.append((url, title))
    return out


def capture_once() -> int:
    """Store new text from every AI tab. Returns number of snapshots stored."""
    stored = 0
    read_text = cfg().chrome_ai.get("read_page_text", True)
    for url, title in ai_tabs():
        key = "snap:" + hashlib.sha1(url.split("?")[0].encode()).hexdigest()[:16]
        prev = db.kv_get(key, "")
        text = macos.chrome_tab_text(url.split("?")[0]) if read_text else None
        if not text:
            # JS blocked: fall back to title only (still useful for learning estimation)
            text = f"(tab title) {title}"
        if text.startswith(prev or "\0") and prev:
            new = text[len(prev):]
        else:
            new = text
        if len(new.strip()) < 40:
            continue
        db.add_transcript("chrome_ai", new.strip(), {"url": url, "title": title, "host": host_of(url)})
        db.kv_set(key, text[-60000:])
        stored += 1
    return stored


class ChromeAITracker(threading.Thread):
    def __init__(self, stop: threading.Event):
        super().__init__(name="chrome_ai", daemon=True)
        self.stop = stop

    def run(self) -> None:
        every = 120  # seconds between snapshots; cheap, local, no LLM
        log.info("chrome AI tracker started")
        while not self.stop.is_set():
            try:
                if macos.frontmost_app():  # only when the system is scriptable
                    n = capture_once()
                    if n:
                        log.info("captured %d AI-chat snapshot(s)", n)
            except Exception as e:
                log.exception("chrome_ai capture failed: %s", e)
            self.stop.wait(every)
