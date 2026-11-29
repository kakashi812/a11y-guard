"""`a11y-guard setup`: create the flag, metrics and experiment in Flagsmith, then start it."""

from __future__ import annotations

from datetime import datetime

from rich.console import Console

from a11y_guard import state
from a11y_guard.config import AREA_METRICS, Config, pass_event
from a11y_guard.flagsmith_api import FlagsmithAPI

console = Console()
CONTROL = "control"


def _ensure_flag(api: FlagsmithAPI, cfg: Config, project_id: int) -> tuple[dict, dict[str, int]]:
    feature = api.find_feature(project_id, cfg.flag)
    if feature is None:
        feature = api.create_feature(project_id, cfg.flag, CONTROL, "Managed by a11y-guard")
        console.print(f"  created flag [bold]{cfg.flag}[/] (control value '{CONTROL}')")
    else:
        console.print(f"  flag [bold]{cfg.flag}[/] exists")
    options = {o.get("key") or o.get("string_value"): o["id"] for o in api.mv_options(project_id, feature["id"])}
    for variant in cfg.variants:
        if variant not in options:
            options[variant] = api.add_mv_option(project_id, feature["id"], variant)["id"]
            console.print(f"  added variant [bold]{variant}[/]")
    return feature, {v: options[v] for v in cfg.variants}


def _ensure_metrics(api: FlagsmithAPI, cfg: Config) -> dict[str, int]:
    ids = {"primary": api.ensure_metric(cfg.primary_name, cfg.primary_event, "Primary goal")["id"]}
    for area in cfg.areas:
        # "count", not "occurrence": Flagsmith shows no verdict on an occurrence metric until every
        # version has >= 5 events, so a version that fails *every* robot (0 passes) could never be judged.
        # Each robot sends each pass event once, so the count per visitor is 0 or 1 either way.
        ids[area] = api.ensure_metric(
            AREA_METRICS[area], pass_event(area), f"a11y-guard robots that passed the {area} checks",
            aggregation="count",
        )["id"]
    console.print(f"  metrics ready: primary + {len(cfg.areas)} accessibility guardrails")
    return ids


def _feature_id(experiment: dict) -> int | None:
    feature = experiment.get("feature")
    return feature.get("id") if isinstance(feature, dict) else feature  # list endpoint nests it


def _open_experiment(api: FlagsmithAPI, feature_id: int) -> dict | None:
    return next(
        (e for e in api.experiments() if _feature_id(e) == feature_id and e.get("status") != "completed"),
        None,
    )


def run(cfg: Config, reset: bool = False) -> dict:
    api = FlagsmithAPI(cfg)
    env = api.environment()
    project_id = env["project"]
    console.print(f"[bold]Flagsmith[/] {cfg.flagsmith_url} · environment '{env['name']}'")

    feature, variant_ids = _ensure_flag(api, cfg, project_id)
    metric_ids = _ensure_metrics(api, cfg)

    existing = _open_experiment(api, feature["id"])
    if existing and reset:
        api.action(existing["id"], "complete", {"rollout_decision": "control"})
        console.print(f"  ended experiment #{existing['id']} (serving control)")
        existing = None
    if existing:
        console.print(f"  experiment #{existing['id']} is already {existing['status']}; reusing it (use --reset for a new one)")
        exp = existing
    else:
        share = 100 / (len(cfg.variants) + 1)
        exp = api.create_experiment({
            "feature": feature["id"],
            "name": f"{cfg.experiment_name} — {datetime.now():%b %d %H:%M}",
            "hypothesis": cfg.hypothesis,
            "metrics": [{"metric": metric_ids["primary"], "expected_direction": "increase"}]
            + [{"metric": metric_ids[a], "expected_direction": "not_decrease"} for a in cfg.areas],
            "experiment_rollout": {
                "enabled": True,
                "rollout_percentage": 100,
                "feature_state_value": {"type": "string", "value": CONTROL},
                "multivariate_feature_state_values": [
                    {"multivariate_feature_option": oid, "percentage_allocation": share}
                    for oid in variant_ids.values()
                ],
            },
        })
        api.action(exp["id"], "start")
        exp = api.experiment(exp["id"])
        console.print(f"  created and started experiment [bold]#{exp['id']}[/] ({exp['status']})")

    data = {
        "experiment_id": exp["id"],
        "feature_id": feature["id"],
        "project_id": project_id,
        "variant_options": variant_ids,
        "metric_ids": metric_ids,
    }
    state.save(cfg, data)
    url = f"{cfg.flagsmith_url}/project/{project_id}/environment/{cfg.environment_key}/experiments/{exp['id']}"
    console.print(f"\n[green]Ready.[/] Results page: {url}")
    return data
