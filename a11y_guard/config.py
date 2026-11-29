"""Load `a11y-guard.yml`, expanding ${ENV_VARS} (also read from a local .env file)."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

AREAS = ("code", "keyboard", "visual", "motion", "forms")
SETTINGS = ("desktop", "phone", "zoom-200", "reflow-320", "reduced-motion", "forced-colors")

AREA_METRICS = {
    "code": "A11y guardrail: code",
    "keyboard": "A11y guardrail: keyboard",
    "visual": "A11y guardrail: zoom & layout",
    "motion": "A11y guardrail: motion",
    "forms": "A11y guardrail: forms",
}


def pass_event(area: str) -> str:
    return f"a11y_pass_{area}"


@dataclass
class Config:
    flagsmith_url: str
    environment_key: str
    api_key: str
    flag: str
    variants: list[str]
    primary_event: str
    primary_name: str
    hypothesis: str
    experiment_name: str
    site_url: str
    identity_param: str = "user"
    identity_cookie: str = ""  # if set, robots send their ID in this cookie instead of the URL
    robots_count: int = 120
    robots_concurrency: int = 6
    settings: list[str] = field(default_factory=lambda: list(SETTINGS))
    areas: list[str] = field(default_factory=lambda: list(AREAS))
    keyboard_goal: str = "button[type=submit]"
    state_dir: Path = Path(".a11y-guard")

    @property
    def api(self) -> str:
        return f"{self.flagsmith_url.rstrip('/')}/api/v1"


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())


def _expand(value):
    if isinstance(value, str):
        def sub(m: re.Match) -> str:
            # ${VAR} or ${VAR:-default}
            return os.environ.get(m.group(1)) or (m.group(2) if m.group(2) is not None else "")

        return re.sub(r"\$\{(\w+)(?::-([^}]*))?\}", sub, value)
    if isinstance(value, dict):
        return {k: _expand(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand(v) for v in value]
    return value


def load(path: str | Path = "a11y-guard.yml") -> Config:
    path = Path(path)
    _load_dotenv(path.resolve().parent / ".env")
    raw = _expand(yaml.safe_load(path.read_text()) or {})
    fs, exp, site, robots = raw["flagsmith"], raw["experiment"], raw["site"], raw.get("robots", {})
    cfg = Config(
        flagsmith_url=fs["url"],
        environment_key=fs["environment_key"],
        api_key=fs["api_key"],
        flag=exp["flag"],
        variants=list(exp["variants"]),
        primary_event=exp["primary_metric"]["event"],
        primary_name=exp["primary_metric"].get("name", exp["primary_metric"]["event"]),
        hypothesis=exp["hypothesis"],
        experiment_name=exp.get("name", f"{exp['flag']} test"),
        site_url=site["url"],
        identity_param=site.get("identity_param", "user"),
        identity_cookie=site.get("identity_cookie", ""),
        robots_count=int(robots.get("count", 120)),
        robots_concurrency=int(robots.get("concurrency", 6)),
        settings=list(robots.get("settings", SETTINGS)),
        areas=list(robots.get("areas", AREAS)),
        keyboard_goal=robots.get("keyboard_goal", "button[type=submit]"),
        state_dir=Path(raw.get("state_dir", ".a11y-guard")),
    )
    missing = [n for n in ("flagsmith_url", "environment_key", "api_key") if not getattr(cfg, n)]
    if missing:
        raise SystemExit(f"Config is missing: {', '.join(missing)} (check .env / a11y-guard.yml)")
    bad = [a for a in cfg.areas if a not in AREAS] + [s for s in cfg.settings if s not in SETTINGS]
    if bad:
        raise SystemExit(f"Unknown areas/settings in config: {bad}")
    return cfg
