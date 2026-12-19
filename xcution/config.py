"""Settings that survive restarts: allowed folders, tool switches, chosen model."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

from .tools import DEFAULT_ENABLED

DATA_DIR = Path(os.environ.get("XCUTION_DATA", Path(__file__).resolve().parent.parent / "data"))
CONFIG_FILE = DATA_DIR / "config.json"
LOG_FILE = DATA_DIR / "actions.jsonl"
OLLAMA_HOST = os.environ.get("OLLAMA_HOST", "http://localhost:11434").rstrip("/")
if not OLLAMA_HOST.startswith("http"):
    OLLAMA_HOST = "http://" + OLLAMA_HOST


class Config:
    def __init__(self) -> None:
        self.folders: list[str] = []
        self.enabled: dict[str, bool] = dict(DEFAULT_ENABLED)
        self.model: str = ""
        self.load()

    def load(self) -> None:
        if CONFIG_FILE.exists():
            d = json.loads(CONFIG_FILE.read_text())
            self.folders = [f for f in d.get("folders", []) if Path(f).is_dir()]
            self.enabled.update({k: bool(v) for k, v in d.get("enabled", {}).items() if k in self.enabled})
            self.model = d.get("model", "")

    def save(self) -> None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        CONFIG_FILE.write_text(json.dumps(
            {"folders": self.folders, "enabled": self.enabled, "model": self.model}, indent=2))

    def add_folder(self, raw: str) -> str:
        p = Path(os.path.expanduser(raw.strip())).resolve()
        if not p.is_dir():
            raise ValueError(f"Folder not found: {p}")
        if p == Path("/"):
            raise ValueError("Pick a specific folder, not the whole system (/).")
        if str(p) not in self.folders:
            self.folders.append(str(p))
            self.save()
        return str(p)

    def remove_folder(self, path: str) -> None:
        self.folders = [f for f in self.folders if f != path]
        self.save()

    def as_dict(self) -> dict:
        return {"folders": self.folders, "enabled": self.enabled, "model": self.model}


def log_action(entry: dict) -> dict:
    entry = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), **entry}
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")
    return entry
