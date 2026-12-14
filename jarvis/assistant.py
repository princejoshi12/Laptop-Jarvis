"""Interactive Jarvis: a chat loop with tools over the local store, activity and Mac."""
from __future__ import annotations

import json
import logging
import subprocess
from datetime import datetime

from . import db, macos, notify
from .analyzers import analyze_learning, daily_summary, export_markdown
from .config import cfg
from .llm import chat, dumps

log = logging.getLogger(__name__)

TOOLS = [
    {"name": "search_memory", "description": "Full-text search the user's long-term memory store.",
     "input_schema": {"type": "object", "properties": {"query": {"type": "string"}, "limit": {"type": "integer"}},
                      "required": ["query"], "additionalProperties": False}, "strict": True},
    {"name": "remember", "description": "Save a new memory item the user asked to remember.",
     "input_schema": {"type": "object", "properties": {
         "kind": {"type": "string", "enum": ["fact", "task", "decision", "person", "preference", "learning", "event"]},
         "content": {"type": "string"}, "importance": {"type": "integer", "minimum": 1, "maximum": 5}},
         "required": ["kind", "content", "importance"], "additionalProperties": False}, "strict": True},
    {"name": "add_reminder", "description": "Create a reminder. due_at is ISO 8601 local time or null.",
     "input_schema": {"type": "object", "properties": {"text": {"type": "string"}, "due_at": {"type": ["string", "null"]}},
                      "required": ["text", "due_at"], "additionalProperties": False}, "strict": True},
    {"name": "today", "description": "Today's wake time, app/window time totals, current activity and learning focus.",
     "input_schema": {"type": "object", "properties": {"date": {"type": ["string", "null"], "description": "YYYY-MM-DD or null for today"}},
                      "required": ["date"], "additionalProperties": False}, "strict": True},
    {"name": "learning_report", "description": "Re-analyze recent Chrome AI chats and return what the user is learning.",
     "input_schema": {"type": "object", "properties": {}, "required": [], "additionalProperties": False}, "strict": True},
    {"name": "recent_transcripts", "description": "Raw recent observations (mic / chrome_ai) for the last N hours.",
     "input_schema": {"type": "object", "properties": {"hours": {"type": "integer"}, "source": {"type": ["string", "null"]}},
                      "required": ["hours", "source"], "additionalProperties": False}, "strict": True},
    {"name": "daily_summary", "description": "Generate the end-of-day summary for a date.",
     "input_schema": {"type": "object", "properties": {"date": {"type": ["string", "null"]}},
                      "required": ["date"], "additionalProperties": False}, "strict": True},
    {"name": "open_app_or_url", "description": "Open an application by name or a URL on the Mac.",
     "input_schema": {"type": "object", "properties": {"target": {"type": "string"}},
                      "required": ["target"], "additionalProperties": False}, "strict": True},
    {"name": "run_shell", "description": "Run a read-only shell command (ls, cat, grep, date, df, ...). Destructive commands are refused.",
     "input_schema": {"type": "object", "properties": {"command": {"type": "string"}},
                      "required": ["command"], "additionalProperties": False}, "strict": True},
    {"name": "notify_me", "description": "Show a macOS notification (optionally spoken).",
     "input_schema": {"type": "object", "properties": {"text": {"type": "string"}, "speak": {"type": "boolean"}},
                      "required": ["text", "speak"], "additionalProperties": False}, "strict": True},
]

FORBIDDEN = ("rm ", "sudo", "mkfs", "dd ", ">", "kill", "shutdown", "reboot", "launchctl", "chmod", "chown", "mv ", "curl", "wget")


def _tool(name: str, inp: dict) -> str:
    if name == "search_memory":
        return dumps(db.search_memories(inp["query"], inp.get("limit") or 10))
    if name == "remember":
        mid = db.add_memory(inp["kind"], inp["content"], inp["importance"], "chat")
        export_markdown()
        return f"saved id={mid}" if mid else "already known"
    if name == "add_reminder":
        return f"reminder id={db.add_reminder(inp['text'], inp.get('due_at'))}"
    if name == "today":
        d = inp.get("date") or db.now()[:10]
        return dumps({"day": db.day(d), "apps": db.app_totals(d)[:10], "top_windows": db.activity_summary(d, 10),
                      "current": db.current_activity(), "focus": db.kv_get("current_focus"),
                      "learning": db.learning_topics(7), "open_reminders": db.open_reminders()})
    if name == "learning_report":
        rep = analyze_learning()
        return rep.model_dump_json(indent=1) if rep else "not enough data yet"
    if name == "recent_transcripts":
        return dumps([{k: (v[:1500] if k == "text" else v) for k, v in t.items()}
                      for t in db.recent_transcripts(inp["hours"], inp.get("source"))][-30:])
    if name == "daily_summary":
        return daily_summary(inp.get("date"))
    if name == "open_app_or_url":
        t = inp["target"]
        subprocess.Popen(["open", t] if "://" in t or "/" in t else ["open", "-a", t])
        return f"opened {t}"
    if name == "run_shell":
        c = inp["command"]
        if any(f in c for f in FORBIDDEN):
            return "refused: command looks destructive or network-bound"
        try:
            r = subprocess.run(c, shell=True, capture_output=True, text=True, timeout=20)
            return (r.stdout + r.stderr)[-4000:]
        except subprocess.TimeoutExpired:
            return "timed out"
    if name == "notify_me":
        notify.notify("Jarvis", inp["text"], speak=inp.get("speak", False))
        return "shown"
    return f"unknown tool {name}"


def system_extra() -> str:
    return (f"Current local time: {datetime.now():%A %Y-%m-%d %H:%M}. User's name: {cfg().get('user_name','')}. "
            "Use tools to look things up instead of guessing. Answer briefly; this is a terminal.")


class Assistant:
    def __init__(self):
        self.messages: list[dict] = []

    def ask(self, text: str) -> str:
        self.messages.append({"role": "user", "content": text})
        while True:
            resp = chat(self.messages, TOOLS, system_extra())
            if resp.stop_reason == "refusal":
                self.messages.pop()
                return "(declined by the model's safety layer)"
            self.messages.append({"role": "assistant", "content": [b.model_dump(exclude_none=True) for b in resp.content]})
            if resp.stop_reason != "tool_use":
                return "".join(b.text for b in resp.content if b.type == "text").strip()
            results = []
            for b in resp.content:
                if b.type == "tool_use":
                    try:
                        out = _tool(b.name, b.input if isinstance(b.input, dict) else json.loads(b.input))
                    except Exception as e:
                        out, err = f"error: {e}", True
                        results.append({"type": "tool_result", "tool_use_id": b.id, "content": out, "is_error": True})
                        continue
                    results.append({"type": "tool_result", "tool_use_id": b.id, "content": out})
            self.messages.append({"role": "user", "content": results})
