"""Thin client for the Flagsmith admin API (flags, metrics, experiments)."""

from __future__ import annotations

from typing import Any

import requests

from a11y_guard.config import Config


class FlagsmithError(RuntimeError):
    pass


class FlagsmithAPI:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.base = cfg.api
        self.env_key = cfg.environment_key
        self.s = requests.Session()
        self.s.headers["Authorization"] = f"Api-Key {cfg.api_key}"

    # -- plumbing --------------------------------------------------------
    def _req(self, method: str, path: str, **kw) -> Any:
        resp = self.s.request(method, f"{self.base}/{path.lstrip('/')}", timeout=30, **kw)
        if resp.status_code >= 400:
            raise FlagsmithError(f"{method} {path}: HTTP {resp.status_code} {resp.text[:400]}")
        return resp.json() if resp.content else None

    def _list(self, path: str, **params) -> list[dict]:
        data = self._req("GET", path, params=params or None)
        if isinstance(data, dict) and "results" in data:
            items = list(data["results"])
            while data.get("next"):
                data = self.s.get(data["next"], timeout=30).json()
                items += data["results"]
            return items
        return data or []

    @property
    def _env(self) -> str:
        return f"environments/{self.env_key}"

    # -- environment / project -------------------------------------------
    def environment(self) -> dict:
        return self._req("GET", self._env + "/")

    # -- features --------------------------------------------------------
    def find_feature(self, project_id: int, name: str) -> dict | None:
        return next((f for f in self._list(f"projects/{project_id}/features/", search=name) if f["name"] == name), None)

    def create_feature(self, project_id: int, name: str, control_value: str, description: str) -> dict:
        return self._req("POST", f"projects/{project_id}/features/", json={
            "name": name, "initial_value": control_value, "default_enabled": True, "description": description,
        })

    def mv_options(self, project_id: int, feature_id: int) -> list[dict]:
        return self._list(f"projects/{project_id}/features/{feature_id}/mv-options/")

    def add_mv_option(self, project_id: int, feature_id: int, value: str) -> dict:
        return self._req("POST", f"projects/{project_id}/features/{feature_id}/mv-options/", json={
            "feature": feature_id, "type": "unicode", "string_value": value, "key": value,
            "default_percentage_allocation": 0,
        })

    # -- metrics ---------------------------------------------------------
    def metrics(self) -> list[dict]:
        return self._list(self._env + "/experiment-metrics/")

    def ensure_metric(self, name: str, event: str, description: str = "", aggregation: str = "occurrence") -> dict:
        for m in self.metrics():
            if m["name"] == name:
                return m
        return self._req("POST", self._env + "/experiment-metrics/", json={
            "name": name, "description": description, "aggregation": aggregation, "direction": "up",
            "definition": {"version": 1, "event": event},
        })

    # -- experiments -----------------------------------------------------
    def experiments(self) -> list[dict]:
        return self._list(self._env + "/experiments/")

    def experiment(self, exp_id: int) -> dict:
        return self._req("GET", f"{self._env}/experiments/{exp_id}/")

    def create_experiment(self, body: dict) -> dict:
        return self._req("POST", self._env + "/experiments/", json=body)

    def action(self, exp_id: int, name: str, body: dict | None = None) -> Any:
        return self._req("POST", f"{self._env}/experiments/{exp_id}/{name}/", json=body or {})

    def refresh_results(self, exp_id: int) -> bool:
        """Ask Flagsmith to recompute results. False if it was refreshed too recently."""
        try:
            self.action(exp_id, "results/refresh")
            return True
        except FlagsmithError as e:
            if "HTTP 429" in str(e) or "HTTP 409" in str(e) or "HTTP 400" in str(e):
                return False
            raise

    def results(self, exp_id: int) -> dict:
        return self._req("GET", f"{self._env}/experiments/{exp_id}/results/")

    def exposures(self, exp_id: int) -> dict:
        return self._req("GET", f"{self._env}/experiments/{exp_id}/exposures/")
