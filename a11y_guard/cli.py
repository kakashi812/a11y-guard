"""a11y-guard command line."""

from __future__ import annotations

from pathlib import Path

import typer

from a11y_guard import config as config_mod

app = typer.Typer(help="Accessibility guardrails for Flagsmith A/B tests.", no_args_is_help=True)
ConfigOpt = typer.Option(Path("a11y-guard.yml"), "--config", "-c", help="Path to a11y-guard.yml")


@app.command()
def setup(cfg_path: Path = ConfigOpt, reset: bool = typer.Option(False, help="End the open experiment (serve control) and start a new one.")):
    """Create the flag, the primary metric, the accessibility guardrail metrics and the experiment, then start it."""
    from a11y_guard import setup as setup_mod

    setup_mod.run(config_mod.load(cfg_path), reset=reset)


@app.command()
def robots(
    cfg_path: Path = ConfigOpt,
    count: int = typer.Option(None, "--count", "-n", help="Number of robots (default: from config)"),
    headed: bool = typer.Option(False, help="Show the browser (slow; for demos)"),
):
    """Send robot testers into the experiment. Each checks its version and reports to Flagsmith."""
    from a11y_guard import robots as robots_mod

    robots_mod.run(config_mod.load(cfg_path), count=count, headed=headed)


@app.command()
def watch(
    cfg_path: Path = ConfigOpt,
    once: bool = typer.Option(False, help="Check once and exit (exit code 2 = paused for harm, 1 = no decision yet)."),
    interval: int = typer.Option(300, help="Seconds between checks (Flagsmith refreshes results at most every 5 min)."),
    yes: bool = typer.Option(False, "--yes", help="Roll out without asking (for CI)."),
    dry_run: bool = typer.Option(False, help="Decide, but don't pause or roll out."),
):
    """Watch the results: pause if accessibility got worse, roll out (after asking) if the goal wins safely."""
    from a11y_guard import guard

    raise typer.Exit(guard.watch(config_mod.load(cfg_path), once=once, interval=interval, yes=yes, dry_run=dry_run))


@app.command()
def report(
    cfg_path: Path = ConfigOpt,
    html: Path = typer.Option(None, help="Also write an HTML report to this path."),
    refresh: bool = typer.Option(False, help="Ask Flagsmith to recompute results first."),
):
    """Show results per version, what the robots found, and what a person must still check."""
    from a11y_guard import guard

    guard.report(config_mod.load(cfg_path), html_path=html, refresh=refresh)


@app.command("check-config")
def check_config(cfg_path: Path = ConfigOpt):
    """Validate the config and check that Flagsmith answers."""
    from a11y_guard.flagsmith_api import FlagsmithAPI

    cfg = config_mod.load(cfg_path)
    env = FlagsmithAPI(cfg).environment()
    typer.echo(f"OK: environment '{env['name']}', flag '{cfg.flag}', variants {cfg.variants}, site {cfg.site_url}")


def main() -> None:
    app()


if __name__ == "__main__":
    main()
