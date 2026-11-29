"""`a11y-guard watch` and `a11y-guard report`: turn Flagsmith's results into a decision.

Rules, per variant vs control:
  * collecting   fewer than MIN_IDENTITIES identities per arm, or too few robot passes in control
  * harm         an accessibility guardrail is >= 95% likely worse than control  → pause the experiment
  * ready        the primary goal is >= 95% likely better and no guardrail is harmed → ask a human, then roll out
  * waiting      anything else
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import datetime
from html import escape
from pathlib import Path

from rich.console import Console
from rich.table import Table

from a11y_guard import state
from a11y_guard.checks import HUMAN_CHECKS
from a11y_guard.config import AREA_METRICS, Config
from a11y_guard.flagsmith_api import FlagsmithAPI

console = Console()

CONFIDENCE = 0.95
MIN_IDENTITIES = 50  # Flagsmith shows "Collecting data" below this
MIN_CONTROL_PASSES = 5


@dataclass
class MetricRow:
    role: str  # "primary" or an a11y area
    label: str
    control_rate: float
    variant_rate: float
    control_n: int
    variant_n: int
    lift: float | None
    chance_better: float | None
    status: str  # win | harm | ok | collecting


@dataclass
class Verdict:
    variant: str
    decision: str  # harm | ready | waiting | collecting
    rows: list[MetricRow] = field(default_factory=list)
    as_of: str = ""


# ---------------------------------------------------------------- reading results
def fetch_results(api: FlagsmithAPI, exp_id: int, refresh: bool = True, wait_s: int = 60) -> dict:
    """Ask Flagsmith to recompute (if allowed) and wait for the new results."""
    requested = api.refresh_results(exp_id) if refresh else False
    deadline = time.time() + wait_s
    while True:
        data = api.results(exp_id)["results"] or {}
        done = data.get("as_of") and (not data.get("refresh_requested_at") or data["as_of"] >= data["refresh_requested_at"])
        if done or not requested or time.time() > deadline:
            if requested and not done:
                console.print("[yellow]Results are still being computed; showing the last ones.[/]")
            return data
        time.sleep(2)


def evaluate(cfg: Config, st: dict, data: dict, variant: str) -> Verdict:
    roles = {mid: role for role, mid in st["metric_ids"].items()}
    verdict = Verdict(variant, "waiting", as_of=data.get("as_of") or "")
    payload = data.get("payload") or {}
    for m in payload.get("metrics", []):
        role = roles.get(m["metric_id"])
        if role is None:
            continue
        c = m["variants"].get("control", {"n": 0, "sum": 0})
        v = m["variants"].get(variant, {"n": 0, "sum": 0})
        inf = (m.get("inference") or {}).get(variant)
        c_rate = c["sum"] / c["n"] if c["n"] else 0.0
        v_rate = v["sum"] / v["n"] if v["n"] else 0.0
        chance = inf["chance_to_win"] if inf else None

        collecting = c["n"] < MIN_IDENTITIES or v["n"] < MIN_IDENTITIES or inf is None
        if role != "primary" and c["sum"] < MIN_CONTROL_PASSES:
            collecting = True
        if collecting:
            status = "collecting"
        elif role == "primary":
            status = "win" if chance >= CONFIDENCE else "ok"
        else:
            status = "harm" if chance <= 1 - CONFIDENCE else "ok"
        verdict.rows.append(MetricRow(
            role, cfg.primary_name if role == "primary" else AREA_METRICS.get(role, role),
            c_rate, v_rate, c["n"], v["n"], inf["lift"] if inf else None, chance, status,
        ))

    rows = verdict.rows
    if not rows:
        verdict.decision = "collecting"
    elif any(r.status == "harm" for r in rows):
        verdict.decision = "harm"
    elif any(r.status == "collecting" for r in rows):
        verdict.decision = "collecting"
    elif next((r for r in rows if r.role == "primary"), None) and next(r for r in rows if r.role == "primary").status == "win":
        verdict.decision = "ready"
    return verdict


# ---------------------------------------------------------------- display
_STATUS = {"win": "[green]WIN[/]", "harm": "[red]WORSE[/]", "ok": "ok", "collecting": "[dim]collecting[/]"}
_DECISION = {
    "harm": "[bold red]Accessibility got worse[/]",
    "ready": "[bold green]Wins on the goal, no accessibility harm[/]",
    "waiting": "[bold]No clear result yet[/]",
    "collecting": "[dim]Collecting data[/]",
}


def print_verdict(v: Verdict) -> None:
    t = Table(title=f"'{v.variant}' vs control · results as of {v.as_of[:19].replace('T', ' ')} UTC")
    for col in ("metric", "control", v.variant, "change", "chance better", "status"):
        t.add_column(col, justify="left" if col == "metric" else "right")
    for r in v.rows:
        t.add_row(
            r.label, f"{r.control_rate:.1%}", f"{r.variant_rate:.1%}",
            f"{r.lift:+.0%}" if r.lift is not None else "–",
            f"{r.chance_better:.0%}" if r.chance_better is not None else "–",
            _STATUS[r.status],
        )
    console.print(t)
    console.print(f"Verdict: {_DECISION[v.decision]}")


def robot_findings(st: dict, variant: str, limit: int = 8) -> list[tuple[int, str, str]]:
    counts: dict[tuple[str, str], int] = {}
    for path in st.get("robot_runs", []):
        p = Path(path)
        if not p.exists():
            continue
        for line in p.read_text().splitlines():
            rec = json.loads(line)
            if rec.get("variant") != variant:
                continue
            for res in rec.get("results", []):
                for f in res["findings"]:
                    key = (res["area"], f["message"])
                    counts[key] = counts.get(key, 0) + 1
    return sorted(((n, a, m) for (a, m), n in counts.items()), reverse=True)[:limit]


# ---------------------------------------------------------------- commands
def watch(cfg: Config, once: bool = False, interval: int = 300, yes: bool = False, dry_run: bool = False) -> int:
    api = FlagsmithAPI(cfg)
    st = state.require(cfg)
    exp_id = st["experiment_id"]
    while True:
        exp = api.experiment(exp_id)
        if exp["status"] != "running":
            console.print(f"Experiment #{exp_id} is [bold]{exp['status']}[/]; nothing to watch.")
            return 0
        data = fetch_results(api, exp_id)
        verdicts = [evaluate(cfg, st, data, v) for v in cfg.variants]
        for v in verdicts:
            print_verdict(v)

        harmed = [v for v in verdicts if v.decision == "harm"]
        ready = [v for v in verdicts if v.decision == "ready"]
        if harmed:
            v = harmed[0]
            for n, area, msg in robot_findings(st, v.variant, limit=5):
                console.print(f"  {n:>3}× [{area}] {msg}")
            if dry_run:
                console.print("[yellow]--dry-run: would pause the experiment now.[/]")
            else:
                api.action(exp_id, "pause")
                console.print(f"\n[bold red]Paused experiment #{exp_id}[/] so '{v.variant}' can't reach more users. "
                              "Fix it, then run `a11y-guard setup --reset` for a new test.")
            return 2
        if ready:
            v = ready[0]
            option_id = st["variant_options"][v.variant]
            if dry_run:
                console.print(f"[yellow]--dry-run: would ask to roll out '{v.variant}'.[/]")
                return 0
            ok = yes or console.input(f"\nRoll out [bold]{v.variant}[/] to everyone? [y/N] ").strip().lower() == "y"
            if ok:
                api.action(exp_id, "complete", {"rollout_decision": "variant", "rollout_variant": option_id})
                console.print(f"[bold green]Rolled out '{v.variant}'[/]. Experiment #{exp_id} is complete.")
            else:
                console.print("Not rolled out. The experiment keeps running.")
            return 0
        if once:
            return 1
        console.print(f"[dim]Checking again in {interval // 60} min…[/]")
        time.sleep(interval)


def report(cfg: Config, html_path: Path | None = None, refresh: bool = False) -> None:
    api = FlagsmithAPI(cfg)
    st = state.require(cfg)
    exp = api.experiment(st["experiment_id"])
    data = fetch_results(api, st["experiment_id"], refresh=refresh)
    console.print(f"[bold]{exp['name']}[/] (#{exp['id']}, {exp['status']})\nHypothesis: {exp['hypothesis']}\n")
    verdicts = [evaluate(cfg, st, data, v) for v in cfg.variants]
    for v in verdicts:
        print_verdict(v)
        findings = robot_findings(st, v.variant)
        if findings:
            console.print(f"\n[bold]What the robots found in '{v.variant}'[/]")
            for n, area, msg in findings:
                console.print(f"  {n:>3}× [{area}] {msg}")
    console.print("\n[bold]A person must still check[/] (no tool can judge these):")
    for item in HUMAN_CHECKS:
        console.print(f"  ☐ {item}")
    if html_path:
        html_path.parent.mkdir(parents=True, exist_ok=True)
        html_path.write_text(_html(exp, verdicts, st))
        console.print(f"\nWrote {html_path}")


def _html(exp: dict, verdicts: list[Verdict], st: dict) -> str:
    sections = []
    for v in verdicts:
        rows = "".join(
            f"<tr class='{r.status}'><td>{escape(r.label)}</td><td>{r.control_rate:.1%}</td><td>{r.variant_rate:.1%}</td>"
            f"<td>{'' if r.lift is None else f'{r.lift:+.0%}'}</td><td>{'' if r.chance_better is None else f'{r.chance_better:.0%}'}</td>"
            f"<td>{r.status}</td></tr>"
            for r in v.rows
        )
        found = "".join(f"<li>{n}× <b>{escape(a)}</b>: {escape(m)}</li>" for n, a, m in robot_findings(st, v.variant))
        sections.append(
            f"<h2>{escape(v.variant)} vs control: {escape(v.decision)}</h2>"
            f"<table><thead><tr><th>Metric</th><th>Control</th><th>{escape(v.variant)}</th><th>Change</th>"
            f"<th>Chance better</th><th>Status</th></tr></thead><tbody>{rows}</tbody></table>"
            + (f"<h3>What the robots found</h3><ul>{found}</ul>" if found else "")
        )
    human = "".join(f"<li>{escape(i)}</li>" for i in HUMAN_CHECKS)
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>a11y-guard report: {escape(exp['name'])}</title>
<style>body{{font:16px/1.5 system-ui,sans-serif;max-width:52rem;margin:2rem auto;padding:0 1rem;color:#1b1b1b}}
table{{border-collapse:collapse;width:100%}}th,td{{border:1px solid #ccc;padding:.4rem .6rem;text-align:left}}
tr.harm td:last-child{{color:#a1002b;font-weight:700}}tr.win td:last-child{{color:#1f6f43;font-weight:700}}</style></head>
<body><h1>a11y-guard report</h1><p><b>{escape(exp['name'])}</b> (#{exp['id']}, {escape(exp['status'])})<br>
Hypothesis: {escape(exp['hypothesis'])}<br>Generated {datetime.now():%Y-%m-%d %H:%M}</p>
{''.join(sections)}<h2>A person must still check</h2><ul>{human}</ul></body></html>"""
