"""macOS notifications, spoken output and simple dialogs."""
from __future__ import annotations

import logging
import subprocess

from .config import cfg
from .macos import osascript

log = logging.getLogger(__name__)


def _esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")


def notify(title: str, body: str, subtitle: str = "", sound: bool = True, speak: bool | None = None) -> None:
    log.info("NOTIFY %s: %s", title, body)
    snd = ' sound name "Glass"' if sound else ""
    osascript(f'display notification "{_esc(body[:240])}" with title "{_esc(title)}" subtitle "{_esc(subtitle)}"{snd}')
    if speak is None:
        speak = bool(cfg().reminders.get("speak", False))
    if speak:
        say(body)


def say(text: str) -> None:
    try:
        subprocess.Popen(["say", text[:500]])
    except Exception as e:
        log.debug("say failed: %s", e)


def ask(prompt: str, title: str = "Jarvis", default: str = "", timeout: int = 300) -> str | None:
    """Blocking text-input dialog. Returns the answer, or None if cancelled / timed out."""
    out = osascript(
        f'display dialog "{_esc(prompt)}" default answer "{_esc(default)}" with title "{_esc(title)}" '
        f'buttons {{"Skip", "Answer"}} default button "Answer" giving up after {timeout}\n'
        'if gave up of result then return ""\n'
        'return text returned of result', timeout=timeout + 5)
    return out or None


def choose(prompt: str, buttons: list[str], title: str = "Jarvis", timeout: int = 120) -> str | None:
    b = ", ".join(f'"{_esc(x)}"' for x in buttons[:3])
    out = osascript(
        f'display dialog "{_esc(prompt)}" with title "{_esc(title)}" buttons {{{b}}} '
        f'default button 1 giving up after {timeout}\nreturn button returned of result', timeout=timeout + 5)
    return out or None
