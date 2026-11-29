"""Small JSON file remembering the current experiment between commands."""

from __future__ import annotations

import json
from pathlib import Path

from a11y_guard.config import Config


def _path(cfg: Config) -> Path:
    return cfg.state_dir / "state.json"


def load(cfg: Config) -> dict:
    p = _path(cfg)
    return json.loads(p.read_text()) if p.exists() else {}


def save(cfg: Config, data: dict) -> None:
    cfg.state_dir.mkdir(parents=True, exist_ok=True)
    _path(cfg).write_text(json.dumps(data, indent=2))


def require(cfg: Config) -> dict:
    data = load(cfg)
    if "experiment_id" not in data:
        raise SystemExit("No experiment yet. Run `a11y-guard setup` first.")
    return data
