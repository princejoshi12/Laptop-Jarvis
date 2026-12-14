"""Asks the user questions about what they are learning, grades the answer, stores the result."""
from __future__ import annotations

import logging

from pydantic import BaseModel, Field

from . import db, notify
from .config import cfg
from .llm import extract, dumps

log = logging.getLogger(__name__)


class Questions(BaseModel):
    questions: list[str] = Field(description="Short, specific questions answerable in 1-3 sentences.")


class Grade(BaseModel):
    score: int = Field(description="0 (wrong/blank) .. 5 (complete and precise)")
    feedback: str = Field(description="One or two sentences: what was right, what was missing, the correct idea.")


def pick_topic() -> dict | None:
    topics = db.learning_topics(days=14)
    if not topics:
        return None
    hist = db.quiz_history(50)
    asked = {h["topic"] for h in hist}
    fresh = [t for t in topics if t["topic"] not in asked]
    return (fresh or topics)[0]


def make_questions(topic: dict, n: int) -> list[str]:
    convs = db.recent_transcripts(hours=72, source="chrome_ai")
    ctx = "\n".join(c["text"][-2000:] for c in convs[-6:])
    past = [h["question"] for h in db.quiz_history(30) if h["topic"] == topic["topic"]]
    res = extract(
        f"The user is learning: {topic['topic']} — {topic['summary']}\n"
        f"Write {n} quiz question(s) that test understanding (not trivia) of what they've been studying. "
        f"Avoid these already-asked questions: {dumps(past)}\n\nRECENT STUDY CONTEXT:\n{ctx[-8000:]}", Questions)
    return res.questions[:n] if res else []


def run_session(interactive: bool = True) -> None:
    if not cfg().quiz.get("enabled", True):
        return
    topic = pick_topic()
    if not topic:
        log.info("quiz: no learning topics yet")
        return
    qs = make_questions(topic, int(cfg().quiz.get("questions_per_session", 2)))
    for qtext in qs:
        qid = db.add_quiz(topic["topic"], qtext)
        if not interactive:
            notify.notify(f"Quiz · {topic['topic']}", qtext + "  (answer with: jarvis quiz)")
            continue
        ans = notify.ask(qtext, title=f"Jarvis quiz · {topic['topic']}")
        if not ans:
            continue
        g = extract(f"Question: {qtext}\nTopic: {topic['topic']}\nUser's answer: {ans}\nGrade it.", Grade)
        if g:
            db.grade_quiz(qid, ans, g.feedback, g.score)
            notify.notify(f"Score {g.score}/5", g.feedback)


def answer_pending(answer: str) -> str:
    p = db.pending_quiz()
    if not p:
        return "No pending question."
    g = extract(f"Question: {p['question']}\nTopic: {p['topic']}\nUser's answer: {answer}\nGrade it.", Grade)
    if not g:
        return "Could not grade (LLM error)."
    db.grade_quiz(p["id"], answer, g.feedback, g.score)
    return f"{g.score}/5 — {g.feedback}"
