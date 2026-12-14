"""Load config.yaml (+ .env) into a simple attribute-accessible object."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = PROJECT_ROOT / "config.yaml"


class Section(dict):
    """dict with attribute access: cfg.llm.model"""

    def __getattr__(self, name: str) -> Any:
        try:
            v = self[name]
        except KeyError as e:
            raise AttributeError(name) from e
        return Section(v) if isinstance(v, dict) else v


def expand(p: str | Path) -> Path:
    return Path(os.path.expanduser(os.path.expandvars(str(p))))


def load_config(path: str | Path | None = None) -> Section:
    load_dotenv(PROJECT_ROOT / ".env")
    cfg_path = expand(path or os.environ.get("JARVIS_CONFIG") or DEFAULT_CONFIG)
    with open(cfg_path) as f:
        raw = yaml.safe_load(f) or {}
    cfg = Section(raw)
    data_dir = expand(cfg.get("data_dir", "~/.jarvis"))
    for sub in ("", "audio", "transcripts", "logs", "models"):
        (data_dir / sub).mkdir(parents=True, exist_ok=True)
    cfg["data_dir"] = str(data_dir)
    cfg["config_path"] = str(cfg_path)
    return cfg


_CFG: Section | None = None


def cfg() -> Section:
    global _CFG
    if _CFG is None:
        _CFG = load_config()
    return _CFG
