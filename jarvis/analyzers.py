"""LLM-powered analysis: memory extraction, learning estimation, daily summaries."""
from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, Field

from . import db
from .config import cfg, expand
from .llm import extract, complete, dumps

log = logging.getLogger(__name__)


class MemoryItem(BaseModel):
    kind: str = Field(description="fact | task | decision | person | preference | learning | event")
    content: str = Field(description="One self-contained sentence, past-tense-free, with names/dates/numbers.")
    importance: int = Field(description="1 trivial .. 5 critical (deadlines, commitments, credentials-adjacent, health).")
    tags: list[str] = []


class MemoryBatch(BaseModel):
    items: list[MemoryItem]
    reminders: list[str] = Field(default=[], description="Things the user committed to do, phrased as reminders, with time if stated.")


class LearningTopic(BaseModel):
    topic: str = Field(description="Short topic name, e.g. 'Rust ownership', 'Kubernetes networking'.")
    summary: str = Field(description="2-3 sentences: what specifically the user is trying to understand and where they are stuck.")
    confidence: float = Field(description="0..1 how sure you are the user is actively learning this (vs. one-off lookup).")
    level: str = Field(description="beginner | intermediate | advanced, inferred from the questions asked.")


class LearningReport(BaseModel):
    topics: list[LearningTopic]
    current_focus: str = Field(description="One sentence on what the user seems to be working on right now.")


def extract_memories() -> int:
    """Turn unprocessed transcripts (mic + chrome_ai) into memories + reminders."""
    rows = db.unprocessed_transcripts(limit=40)
    if not rows:
        return 0
    corpus = "\n\n".join(
        f"[{r['ts']} | {r['source']} | {json.loads(r['meta'] or '{}').get('host', '')}]\n{r['text'][:6000]}"
        for r in rows)
    prompt = (
        "Below are recent raw observations (microphone transcripts and/or the user's conversations with AI chatbots in Chrome).\n"
        "Extract ONLY information worth remembering for weeks: facts about the user's life/work, people and their roles, "
        "decisions, commitments, deadlines, preferences, and what they are learning. Skip small talk, filler, and anything "
        "the AI chatbot said unless the user adopted it as a decision. Deduplicate. Return an empty list if nothing qualifies.\n\n"
        f"OBSERVATIONS:\n{corpus}")
    batch = extract(prompt, MemoryBatch)
    db.mark_processed(r["id"] for r in rows)
    if not batch:
        return 0
    added = 0
    src = "mic" if any(r["source"] == "mic" for r in rows) else "chrome_ai"
    for it in batch.items:
        if db.add_memory(it.kind, it.content, it.importance, src, it.tags):
            added += 1
    for rem in batch.reminders:
        db.add_reminder(rem, None)
    if added:
        export_markdown()
    log.info("memory extraction: %d transcripts -> %d memories, %d reminders", len(rows), added, len(batch.reminders))
    return added


def analyze_learning() -> LearningReport | None:
    """Estimate what the user is learning from Chrome AI conversations + browsing titles."""
    convs = db.recent_transcripts(hours=48, source="chrome_ai")
    acts = [a for a in db.activity_summary(top=40) if a.get("url") or a.get("title")]
    if not convs and not acts:
        return None
    conv_text = "\n\n".join(f"[{c['ts']} {json.loads(c['meta'] or '{}').get('host','')}]\n{c['text'][-5000:]}" for c in convs[-12:])
    act_text = "\n".join(f"- {a['app']}: {a.get('title') or ''} {a.get('url') or ''} ({a['s']}s)" for a in acts)
    prompt = (
        "Infer what the user is currently LEARNING (not just doing) from their AI-chat conversations and window titles. "
        "Distinguish sustained learning from one-off lookups. Be specific about sub-topics and sticking points.\n\n"
        f"AI CONVERSATIONS (most recent last):\n{conv_text or '(none)'}\n\nWINDOW/TAB ACTIVITY TODAY:\n{act_text or '(none)'}")
    rep = extract(prompt, LearningReport)
    if not rep:
        return None
    for t in rep.topics:
        if t.confidence >= 0.4:
            db.upsert_learning(t.topic, f"[{t.level}] {t.summary}", t.confidence,
                               [c["id"] for c in convs[-12:]])
            db.add_memory("learning", f"Learning {t.topic}: {t.summary}", 3, "chrome_ai", ["learning", t.level])
    db.kv_set("current_focus", rep.current_focus)
    export_markdown()
    return rep


def daily_summary(date: str | None = None) -> str:
    date = date or db.now()[:10]
    d = db.day(date) or {}
    apps = db.app_totals(date)
    top = db.activity_summary(date, top=15)
    mems = [m for m in db.recent_memories(30) if m["ts"].startswith(date)]
    learning = db.learning_topics(days=1)
    prompt = (
        f"Write a short end-of-day summary for {date} for the user ({cfg().get('user_name','the user')}). "
        "Sections: Day shape (wake time, first/last activity), What I worked on (from app/window time), "
        "What I learned, Things to remember / follow up. Plain prose + short bullets, under 200 words.\n\n"
        f"DAY: {dumps(d)}\nAPP TOTALS (seconds): {dumps(apps)}\nTOP WINDOWS: {dumps(top)}\n"
        f"MEMORIES TODAY: {dumps(mems)}\nLEARNING: {dumps(learning)}")
    return complete(prompt)


def export_markdown() -> Path:
    """Human-readable mirror of the memory table (nice to open in Obsidian)."""
    path = expand(cfg().memory.get("markdown_export", "~/.jarvis/memory.md"))
    mems = db.all_memories()
    lines = [f"# Jarvis memory\n\n_Updated {datetime.now():%Y-%m-%d %H:%M}. {len(mems)} items._\n"]
    cur = None
    for m in mems:
        if m["kind"] != cur:
            cur = m["kind"]
            lines.append(f"\n## {cur.title()}\n")
        stars = "★" * int(m["importance"])
        lines.append(f"- {m['content']}  `{stars}` <sub>{m['ts'][:10]} · {m['source']}</sub>")
    for t in db.learning_topics(days=30):
        if cur != "topics":
            cur = "topics"; lines.append("\n## Learning topics\n")
        lines.append(f"- **{t['topic']}** ({t['confidence']:.0%}) — {t['summary']}")
    path.write_text("\n".join(lines) + "\n")
    return path
