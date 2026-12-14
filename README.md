# Laptop-Jarvis

Fully agentic system for your computer: a local, always-on assistant for your Mac.

Jarvis is a small Python daemon that watches what you do on your laptop, remembers what matters,
nudges you, and lets you talk to it. Everything is stored locally in `~/.jarvis/jarvis.db`
(SQLite) and mirrored to `~/.jarvis/memory.md`. Only text summaries go to the LLM (Claude).

| Capability | How it works |
|---|---|
| Track what you work on | Samples the frontmost app + window title (and Chrome's active tab URL) every 15 s via AppleScript; idle time ends a block. |
| Track wake-up time | First boot/wake after 04:00 from `pmset -g log`, or the first tracked activity. |
| Capture AI conversations in Chrome | Reads the page text of claude.ai / chatgpt.com / gemini / perplexity tabs every 2 min and stores only the new text. |
| Estimate what you're learning | Every 20 min Claude reads those conversations + tab titles and updates learning topics with confidence levels. |
| Auto-remember important info | Every 10 min new transcripts are distilled into facts, people, decisions, deadlines, preferences, and reminders. |
| Listen to conversations (opt-in) | Microphone chunks are transcribed **on-device** with whisper.cpp; audio is deleted, text feeds memory extraction. |
| Remind you | 21:00 check that tomorrow's tasks are written; 08:30 morning brief; timed reminders; long-focus break nudges. |
| Quiz you | At 12:30 and 18:30 a dialog asks a question about a current learning topic and grades your answer. |
| Jarvis chat | `jarvis chat` — a tool-using assistant over your memory, activity, reminders, and the Mac (open apps, read-only shell). |

## Install

```bash
cd "laptop jarvis"
./install.sh                 # venv + package
.venv/bin/jarvis check       # verifies permissions, tools and the API
```

Put your key in `.env` (`ANTHROPIC_API_KEY=sk-ant-...`). If you call Claude through a gateway, set
`ANTHROPIC_BASE_URL` too. The default model is `claude-opus-5-5`; change `llm.model` in `config.yaml`
to `claude-sonnet-5-5` or `claude-haiku-5-5` to cut cost on the frequent background jobs.

### macOS permissions (one-time)

The first time `jarvis check` runs from Terminal, macOS asks you to allow Terminal to control
**System Events** and **Google Chrome** (System Settings > Privacy & Security > Automation). Say yes.
Without it, tracking silently records nothing.

To capture the *text* of AI chats (not just tab titles), in Chrome enable
**View > Developer > Allow JavaScript from Apple Events**.

### Run at login

```bash
./install.sh --launchd       # registers ~/Library/LaunchAgents/ai.jarvis.daemon.plist
tail -f ~/.jarvis/logs/jarvis.log
```

Or run it in a terminal while testing: `.venv/bin/jarvis start -v`.

### Microphone listening (opt-in)

```bash
brew install ffmpeg whisper-cpp
.venv/bin/jarvis audio-setup          # downloads ggml-base.en.bin (~150 MB)
# config.yaml -> audio.enabled: true  (device index from: ffmpeg -f avfoundation -list_devices true -i "")
```

Transcription runs locally on the CPU. Recording other people may require their consent where you
live; the listener is off by default for that reason.

## Daily use

```bash
jarvis chat                          # "what did I work on this morning?", "remind me to call Sam at 5"
jarvis chat what am I learning this week
jarvis today                         # wake time, time per app, top windows, learning focus
jarvis learning                      # re-run the learning analysis now
jarvis quiz                          # ask me a question now;  jarvis quiz --answer "..."
jarvis memory kubernetes             # search memory;  jarvis memory --add "Sam's birthday is 3 March" --kind person
jarvis remind "submit timesheet" --at 2026-12-15T17:00
jarvis summary                       # end-of-day write-up
```

## Configuration

Everything lives in `config.yaml`: poll interval, which hosts count as AI chats, reminder times,
where your daily notes live (`reminders.notes_glob`, with `{date}` = tomorrow; or `notes_app: apple_notes`),
quiz times, and the audio device.

## Layout

```
jarvis/
  config.py       config.yaml + .env loader
  db.py           SQLite schema + queries (activity, transcripts, memories w/ FTS, learning, quiz, reminders, days)
  macos.py        osascript / pmset / ioreg helpers, all with timeouts
  notify.py       notifications, `say`, input dialogs
  llm.py          Anthropic client: complete(), extract() (structured outputs), chat()
  analyzers.py    memory extraction, learning estimation, daily summary, markdown export
  trackers/       activity.py (frontmost app), chrome_ai.py (AI chats), audio.py (whisper.cpp)
  reminders.py    evening check, morning brief, due reminders, focus nudge
  quiz.py         question generation + grading
  assistant.py    tool-using chat loop
  daemon.py       threads + persisted scheduler
  cli.py          `jarvis` command
```

## Privacy

- All raw data (activity, transcripts, memory) stays in `~/.jarvis`. Delete that folder to forget everything.
- Only distilled text is sent to the LLM; never audio, never screenshots.
- Microphone capture is off unless you turn it on.
