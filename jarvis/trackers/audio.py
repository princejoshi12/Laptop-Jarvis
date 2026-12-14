"""OPT-IN microphone listener. Records fixed-length chunks with ffmpeg and transcribes them
locally with whisper.cpp (`whisper-cli`). Audio never leaves the machine; only the text goes
to the LLM later, in memory extraction.

    brew install ffmpeg whisper-cpp
    jarvis audio-setup   # downloads the ggml model

Legal note: recording other people may require their consent where you live."""
from __future__ import annotations

import logging
import shutil
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

from .. import db
from ..config import cfg, expand

log = logging.getLogger(__name__)

MODEL_URL = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/{name}"


def tools_ok() -> tuple[bool, str]:
    missing = [t for t in ("ffmpeg", "whisper-cli") if not shutil.which(t)]
    model = expand(cfg().audio.whisper_model)
    if missing:
        return False, f"missing tools: {', '.join(missing)} (brew install ffmpeg whisper-cpp)"
    if not model.exists():
        return False, f"missing whisper model {model} (run: jarvis audio-setup)"
    return True, "ok"


def download_model() -> Path:
    model = expand(cfg().audio.whisper_model)
    model.parent.mkdir(parents=True, exist_ok=True)
    if not model.exists():
        url = MODEL_URL.format(name=model.name)
        log.info("downloading %s", url)
        subprocess.run(["curl", "-L", "-o", str(model), url], check=True)
    return model


def record_chunk(path: Path, seconds: int, device: str) -> bool:
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "avfoundation", "-i", device,
           "-t", str(seconds), "-ac", "1", "-ar", "16000", "-sample_fmt", "s16", str(path)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=seconds + 20)
    except subprocess.TimeoutExpired:
        return False
    if r.returncode != 0:
        log.warning("ffmpeg failed: %s", r.stderr.strip()[-300:])
        return False
    return path.exists() and path.stat().st_size > 1000


def transcribe(path: Path) -> str:
    model = expand(cfg().audio.whisper_model)
    cmd = ["whisper-cli", "-m", str(model), "-f", str(path), "-nt", "-np", "-l", "en"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    except subprocess.TimeoutExpired:
        return ""
    lines = [l.strip() for l in r.stdout.splitlines() if l.strip()]
    text = " ".join(lines)
    # whisper hallucinates on silence; drop obvious artefacts
    for junk in ("[BLANK_AUDIO]", "(silence)", "[Music]", "(upbeat music)"):
        text = text.replace(junk, "")
    return text.strip()


class AudioListener(threading.Thread):
    def __init__(self, stop: threading.Event):
        super().__init__(name="audio", daemon=True)
        self.stop = stop

    def run(self) -> None:
        a = cfg().audio
        ok, why = tools_ok()
        if not ok:
            log.error("audio listener disabled: %s", why)
            return
        audio_dir = Path(cfg().data_dir) / "audio"
        tdir = Path(cfg().data_dir) / "transcripts"
        log.info("audio listener started (chunks of %ss, local whisper.cpp)", a.chunk_seconds)
        while not self.stop.is_set():
            ts = datetime.now()
            wav = audio_dir / f"{ts:%Y%m%d-%H%M%S}.wav"
            if not record_chunk(wav, int(a.chunk_seconds), str(a.device)):
                self.stop.wait(10)
                continue
            try:
                text = transcribe(wav)
                if len(text.split()) >= int(a.get("min_words", 8)):
                    db.add_transcript("mic", text, {"host": "mic", "file": wav.name})
                    with open(tdir / f"{ts:%Y-%m-%d}.md", "a") as f:
                        f.write(f"\n### {ts:%H:%M}\n{text}\n")
                    log.info("transcribed %d words", len(text.split()))
            except Exception as e:
                log.exception("transcription failed: %s", e)
            finally:
                if not a.get("keep_audio", False):
                    wav.unlink(missing_ok=True)
