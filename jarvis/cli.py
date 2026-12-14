"""`jarvis` command line."""
from __future__ import annotations

import argparse
import sys

from . import db
from .config import cfg


def cmd_start(a):
    from .daemon import run
    run(verbose=a.verbose)


def cmd_chat(a):
    from .assistant import Assistant
    bot = Assistant()
    if a.text:
        print(bot.ask(" ".join(a.text)))
        return
    print("Jarvis ready. Ctrl-D to quit.")
    while True:
        try:
            line = input("\nyou> ").strip()
        except (EOFError, KeyboardInterrupt):
            print(); return
        if line:
            print("\njarvis>", bot.ask(line))


def cmd_today(a):
    d = db.day(a.date) or {}
    print(f"Date: {a.date or db.now()[:10]}  wake: {d.get('wake_time') or '?'}  "
          f"first: {(d.get('first_activity') or '')[11:16]}  last: {(d.get('last_activity') or '')[11:16]}")
    print("\nTime by app:")
    for r in db.app_totals(a.date)[:12]:
        print(f"  {r['s']//60:4d} min  {r['app']}")
    print("\nTop windows / tabs:")
    for r in db.activity_summary(a.date, 10):
        print(f"  {r['s']//60:4d} min  {r['app']}: {(r['title'] or r['url'] or '')[:80]}")
    focus = db.kv_get("current_focus")
    if focus:
        print("\nFocus:", focus)
    lt = db.learning_topics(7)
    if lt:
        print("\nLearning:")
        for t in lt[:6]:
            print(f"  - {t['topic']} ({t['confidence']:.0%}): {t['summary'][:100]}")


def cmd_memory(a):
    if a.add:
        mid = db.add_memory(a.kind, " ".join(a.add), a.importance, "manual")
        from .analyzers import export_markdown
        export_markdown()
        print("saved" if mid else "already known"); return
    if a.forget:
        db.delete_memory(a.forget); print("deleted"); return
    rows = db.search_memories(" ".join(a.query)) if a.query else db.recent_memories(30)
    for m in rows:
        print(f"[{m['id']:4d}] {m['kind']:10s} {'★'*m['importance']:5s} {m['content']}")


def cmd_learning(a):
    from .analyzers import analyze_learning
    rep = analyze_learning()
    if not rep:
        print("Not enough data yet (no Chrome AI chats or activity captured)."); return
    print("Focus:", rep.current_focus)
    for t in rep.topics:
        print(f"- {t.topic} [{t.level}, {t.confidence:.0%}] {t.summary}")


def cmd_quiz(a):
    from . import quiz
    if a.answer:
        print(quiz.answer_pending(" ".join(a.answer))); return
    p = db.pending_quiz()
    if p and not a.new:
        print(f"Pending ({p['topic']}): {p['question']}\nAnswer with: jarvis quiz --answer ..."); return
    quiz.run_session(interactive=not a.notify)


def cmd_summary(a):
    from .analyzers import daily_summary
    print(daily_summary(a.date))


def cmd_remind(a):
    if a.list or not a.text:
        for r in db.open_reminders():
            print(f"[{r['id']}] {r['due_at'] or 'no time':16s} {r['text']}")
        return
    print("reminder", db.add_reminder(" ".join(a.text), a.at))


def cmd_check(a):
    """Verify permissions, tools and the API."""
    from . import macos
    from .trackers.audio import tools_ok
    print("config:", cfg().config_path, "| data:", cfg().data_dir)
    app = macos.frontmost_app()
    print("System Events (frontmost app):", app or "FAILED - grant Automation permission for Terminal > System Events")
    url, title = macos.chrome_active_tab()
    print("Chrome active tab:", (title or url) if (url or title) else "no Chrome window / permission missing")
    txt = macos.chrome_tab_text("http") if url else None
    print("Chrome page text via JS:", f"ok ({len(txt)} chars)" if txt else
          "unavailable - enable Chrome > View > Developer > Allow JavaScript from Apple Events")
    print("Idle seconds:", round(macos.idle_seconds(), 1))
    print("Wake time today:", macos.wake_time_today(cfg().wake.get('earliest_hour', 4)) or "not found in pmset log")
    ok, why = tools_ok()
    print("Audio (opt-in):", why)
    try:
        from .llm import ping
        print("LLM:", "ok ->", ping())
    except Exception as e:
        print("LLM: FAILED ->", str(e)[:300])


def cmd_audio_setup(a):
    from .trackers.audio import download_model, tools_ok
    print(download_model())
    print(tools_ok()[1])


def main(argv=None):
    p = argparse.ArgumentParser(prog="jarvis", description="Local personal assistant daemon")
    sp = p.add_subparsers(dest="cmd", required=True)
    s = sp.add_parser("start", help="run the daemon (trackers + schedule)"); s.add_argument("-v", "--verbose", action="store_true"); s.set_defaults(f=cmd_start)
    s = sp.add_parser("chat", help="talk to Jarvis"); s.add_argument("text", nargs="*"); s.set_defaults(f=cmd_chat)
    s = sp.add_parser("today", help="what you did today"); s.add_argument("--date"); s.set_defaults(f=cmd_today)
    s = sp.add_parser("memory", help="search / add / forget memories"); s.add_argument("query", nargs="*")
    s.add_argument("--add", nargs="+"); s.add_argument("--kind", default="fact"); s.add_argument("--importance", type=int, default=3)
    s.add_argument("--forget", type=int); s.set_defaults(f=cmd_memory)
    s = sp.add_parser("learning", help="what am I learning?"); s.set_defaults(f=cmd_learning)
    s = sp.add_parser("quiz", help="quiz me"); s.add_argument("--answer", nargs="+"); s.add_argument("--new", action="store_true")
    s.add_argument("--notify", action="store_true"); s.set_defaults(f=cmd_quiz)
    s = sp.add_parser("summary", help="end-of-day summary"); s.add_argument("--date"); s.set_defaults(f=cmd_summary)
    s = sp.add_parser("remind", help="add/list reminders"); s.add_argument("text", nargs="*"); s.add_argument("--at")
    s.add_argument("--list", action="store_true"); s.set_defaults(f=cmd_remind)
    s = sp.add_parser("check", help="verify permissions, tools and API"); s.set_defaults(f=cmd_check)
    s = sp.add_parser("audio-setup", help="download the whisper model"); s.set_defaults(f=cmd_audio_setup)
    a = p.parse_args(argv)
    a.f(a)


if __name__ == "__main__":
    main()
