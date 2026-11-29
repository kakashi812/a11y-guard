"""`a11y-guard robots`: robot testers join the experiment and report accessibility results to Flagsmith.

Each robot:
  1. gets its own ID, so Flagsmith puts it in a version exactly like a real visitor;
  2. opens the site as that ID in a real (headless) browser, in one browsing setting;
  3. runs the checks for every area;
  4. sends `a11y_pass_<area>` to Flagsmith for each area it passed.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode, urlparse, urlsplit, urlunsplit, parse_qsl

from flagsmith import EventProcessorConfig, Flagsmith
from playwright.async_api import async_playwright
from rich.console import Console
from rich.table import Table

from a11y_guard import checks, state
from a11y_guard.config import Config, pass_event

console = Console()

SETTING_CONTEXTS = {
    "desktop": {"viewport": {"width": 1280, "height": 800}},
    "phone": {"viewport": {"width": 375, "height": 740}, "is_mobile": True, "has_touch": True, "device_scale_factor": 2},
    "zoom-200": {"viewport": {"width": 640, "height": 400}, "device_scale_factor": 2},
    "reflow-320": {"viewport": {"width": 320, "height": 640}},
    "reduced-motion": {"viewport": {"width": 1280, "height": 800}, "reduced_motion": "reduce"},
    "forced-colors": {"viewport": {"width": 1280, "height": 800}, "forced_colors": "active"},
}


def _sdk(cfg: Config) -> Flagsmith:
    url = cfg.flagsmith_url.rstrip("/")
    events_url = f"{url}/api/" if "flagsmith.com" not in url else "https://events.api.flagsmith.com/"
    return Flagsmith(
        environment_key=cfg.environment_key,
        api_url=f"{url}/api/v1/",
        enable_events=True,
        event_processor_config=EventProcessorConfig(events_api_url=events_url, flush_interval_seconds=2),
    )


def _robot_url(cfg: Config, robot_id: str) -> str:
    if cfg.identity_cookie:
        return cfg.site_url
    parts = urlsplit(cfg.site_url)
    query = dict(parse_qsl(parts.query))
    query[cfg.identity_param] = robot_id
    return urlunsplit(parts._replace(query=urlencode(query)))


async def _run_robot(cfg: Config, browser, sdk: Flagsmith, robot_id: str, setting: str) -> dict:
    context = await browser.new_context(**SETTING_CONTEXTS[setting])
    if cfg.identity_cookie:
        host = urlparse(cfg.site_url).hostname
        await context.add_cookies([{"name": cfg.identity_cookie, "value": robot_id, "domain": host, "path": "/"}])
    page = await context.new_page()
    url = _robot_url(cfg, robot_id)
    record = {"robot": robot_id, "setting": setting, "variant": None, "results": [], "error": None}
    try:
        # Which version did Flagsmith give this robot? (Evaluating here records no exposure.)
        flag = await asyncio.to_thread(lambda: sdk.get_identity_flags(robot_id).get_flag(cfg.flag))
        record["variant"] = str(flag.value) if flag.enabled and flag.value else "control"

        await page.goto(url, wait_until="networkidle")  # the site records the exposure
        results = []
        if "code" in cfg.areas:
            results.append(await checks.check_code(page))
        if "keyboard" in cfg.areas:
            results.append(await checks.check_keyboard(page, cfg.keyboard_goal))
        if "forms" in cfg.areas:
            results.append(await checks.check_forms(page, url, cfg.keyboard_goal))
        if "visual" in cfg.areas:
            results.append(await checks.check_visual(page, url))
        if "motion" in cfg.areas:
            results.append(await checks.check_motion(page, url))
        record["results"] = [r.to_dict() for r in results]

        for r in results:
            if r.passed:
                await asyncio.to_thread(sdk.track_event, pass_event(r.area), identifier=robot_id)
    except Exception as e:  # a broken robot reports nothing rather than a false pass
        record["error"] = f"{type(e).__name__}: {e}"[:300]
    finally:
        await context.close()
    return record


async def _run_all(cfg: Config, count: int, run_id: str, headed: bool) -> list[dict]:
    sdk = _sdk(cfg)
    sem = asyncio.Semaphore(cfg.robots_concurrency)
    records: list[dict] = []
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=not headed, slow_mo=150 if headed else 0)

        async def one(n: int):
            robot_id = f"robot-{run_id}-{n:03d}"
            setting = cfg.settings[n % len(cfg.settings)]
            async with sem:
                rec = await _run_robot(cfg, browser, sdk, robot_id, setting)
            records.append(rec)
            status = "error" if rec["error"] else " ".join(
                ("✓" if r["passed"] else "✗") + r["area"] for r in rec["results"])
            console.print(f"  [dim]{robot_id}[/] {setting:<14} {rec['variant'] or '?':<9} {status}")

        await asyncio.gather(*(one(n) for n in range(count)))
        await browser.close()
    console.print("  sending remaining events to Flagsmith…")
    await asyncio.to_thread(sdk.close)  # waits until every buffered event is delivered
    return records


def summarise(records: list[dict], areas: list[str]) -> None:
    by_variant: dict[str, Counter] = defaultdict(Counter)
    totals: Counter = Counter()
    findings: dict[str, Counter] = defaultdict(Counter)
    for rec in records:
        if rec["error"] or not rec["variant"]:
            continue
        v = rec["variant"]
        totals[v] += 1
        for r in rec["results"]:
            by_variant[v][r["area"]] += r["passed"]
            for f in r["findings"]:
                findings[v][f["message"]] += 1

    table = Table(title="Robot results: share of robots that passed each area")
    table.add_column("version")
    table.add_column("robots", justify="right")
    for a in areas:
        table.add_column(a, justify="right")
    for v in sorted(totals):
        table.add_row(v, str(totals[v]), *(f"{by_variant[v][a] / totals[v]:.0%}" for a in areas))
    console.print(table)
    for v in sorted(findings):
        console.print(f"\n[bold]Top problems in '{v}'[/]")
        for msg, n in findings[v].most_common(6):
            console.print(f"  {n:>3}×  {msg}")
    errors = [r for r in records if r["error"]]
    if errors:
        console.print(f"\n[yellow]{len(errors)} robot(s) errored[/], e.g. {errors[0]['error']}")


def run(cfg: Config, count: int | None = None, headed: bool = False) -> Path:
    count = count or cfg.robots_count
    run_id = datetime.now().strftime("%H%M%S")
    console.print(f"[bold]Sending {count} robots[/] to {cfg.site_url} (flag '{cfg.flag}', run {run_id})")
    start = time.time()
    records = asyncio.run(_run_all(cfg, count, run_id, headed))
    out = Path("reports") / f"robots-{run_id}.jsonl"
    out.parent.mkdir(exist_ok=True)
    out.write_text("".join(json.dumps(r) + "\n" for r in records))
    st = state.load(cfg)
    if st:
        st.setdefault("robot_runs", []).append(str(out))
        state.save(cfg, st)
    console.print(f"\nDone in {time.time() - start:.0f}s. Raw results: {out}\n")
    summarise(records, cfg.areas)
    return out
