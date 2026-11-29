"""Bootstrap a fresh self-hosted Flagsmith for a11y-guard, with zero clicks.

Creates (or reuses) the admin user, an organisation, a project and a Development
environment, connects the environment to the Flagsmith database for experiment
events, creates an organisation API key and writes everything to `.env`.

Safe to run more than once.

    python scripts/bootstrap_flagsmith.py [--url http://localhost:8000]
"""

from __future__ import annotations

import argparse
import os
import secrets
import stat
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = ROOT / ".env"

ORG_NAME = "Toggle Wars"
PROJECT_NAME = "A11y Guard Demo"
ENV_NAME = "Development"
ADMIN_EMAIL = "admin@example.com"


def read_env() -> dict[str, str]:
    if not ENV_FILE.exists():
        return {}
    out = {}
    for line in ENV_FILE.read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            key, value = line.split("=", 1)
            out[key.strip()] = value.strip()
    return out


def write_env(values: dict[str, str]) -> None:
    ENV_FILE.write_text("".join(f"{k}={v}\n" for k, v in values.items()))
    ENV_FILE.chmod(stat.S_IRUSR | stat.S_IWUSR)


def wait_until_up(url: str, timeout: int = 300) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if requests.get(f"{url}/health/liveness/", timeout=5).status_code == 200:
                return
        except requests.RequestException:
            pass
        print("  waiting for Flagsmith…")
        time.sleep(5)
    sys.exit(f"Flagsmith did not come up at {url} within {timeout}s")


def check(resp: requests.Response, what: str) -> dict | list:
    if resp.status_code >= 400:
        sys.exit(f"{what} failed: HTTP {resp.status_code} {resp.text[:500]}")
    return resp.json() if resp.content else {}


def results(payload):  # list endpoints may or may not be paginated
    return payload["results"] if isinstance(payload, dict) and "results" in payload else payload


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", default=os.getenv("FLAGSMITH_URL", "http://localhost:8000"))
    parser.add_argument(
        "--write-url",
        default=None,
        help="URL to store in .env (default: --url). In Docker, use --url http://flagsmith:8000 "
        "--write-url http://localhost:8000 so host-side commands still work.",
    )
    args = parser.parse_args()
    url = args.url.rstrip("/")
    write_url = (args.write_url or url).rstrip("/")
    api = f"{url}/api/v1"
    env = read_env()

    print(f"1. Waiting for Flagsmith at {url}")
    wait_until_up(url)
    version = requests.get(f"{url}/version/", timeout=10).json()
    if not version.get("experimentation_enabled", True):
        print("  WARNING: /version/ says experimentation is not enabled")

    print("2. Admin user")
    s = requests.Session()
    if not version.get("self_hosted_data", {}).get("has_users"):
        password = secrets.token_urlsafe(18)
        data = check(
            s.post(f"{api}/auth/users/", json={
                "email": ADMIN_EMAIL, "password": password, "re_password": password,
                "first_name": "Admin", "last_name": "User", "superuser": True,
            }, timeout=30),
            "Create admin",
        )
        env["FLAGSMITH_ADMIN_EMAIL"], env["FLAGSMITH_ADMIN_PASSWORD"] = ADMIN_EMAIL, password
        token = data["key"]
        print(f"  created {ADMIN_EMAIL}")
    else:
        if "FLAGSMITH_ADMIN_PASSWORD" not in env:
            sys.exit("Flagsmith already has users, but .env has no FLAGSMITH_ADMIN_PASSWORD.")
        data = check(s.post(f"{api}/auth/login/", json={
            "email": env["FLAGSMITH_ADMIN_EMAIL"], "password": env["FLAGSMITH_ADMIN_PASSWORD"],
        }, timeout=30), "Login")
        token = data["key"]
        print("  logged in")
    s.headers["Authorization"] = f"Token {token}"

    print("3. Organisation, project, environment")
    orgs = results(check(s.get(f"{api}/organisations/", timeout=30), "List organisations"))
    org = next((o for o in orgs if o["name"] == ORG_NAME), None) or check(
        s.post(f"{api}/organisations/", json={"name": ORG_NAME}, timeout=30), "Create organisation")
    projects = results(check(s.get(f"{api}/projects/", params={"organisation": org["id"]}, timeout=30), "List projects"))
    project = next((p for p in projects if p["name"] == PROJECT_NAME), None) or check(
        s.post(f"{api}/projects/", json={"name": PROJECT_NAME, "organisation": org["id"]}, timeout=30), "Create project")
    envs = results(check(s.get(f"{api}/environments/", params={"project": project["id"]}, timeout=30), "List environments"))
    environment = next((e for e in envs if e["name"] == ENV_NAME), None) or check(
        s.post(f"{api}/environments/", json={"name": ENV_NAME, "project": project["id"]}, timeout=30), "Create environment")
    env_key = environment["api_key"]
    print(f"  org={org['id']} project={project['id']} environment={environment['id']} key={env_key}")

    print("4. Experiment events → Flagsmith database")
    conns_url = f"{api}/environments/{env_key}/warehouse-connections/"
    conns = results(check(s.get(conns_url, timeout=30), "List warehouse connections"))
    if not conns:
        conn = check(s.post(conns_url, json={
            "warehouse_type": "postgres", "config": {"source": "flagsmith_database"},
        }, timeout=30), "Connect warehouse")
    else:
        conn = conns[0]
    print(f"  status={conn.get('status')}")

    print("5. Organisation API key")
    existing_key = env.get("FLAGSMITH_API_KEY")
    if existing_key:
        # A key in .env may belong to another Flagsmith instance (e.g. after `docker compose down`).
        probe = requests.get(f"{api}/organisations/", headers={"Authorization": f"Api-Key {existing_key}"}, timeout=30)
        if probe.status_code >= 400:
            print(f"  the key in .env does not work here (HTTP {probe.status_code}); creating a new one")
            existing_key = None
    if not existing_key:
        key = check(s.post(f"{api}/organisations/{org['id']}/master-api-keys/", json={
            "name": "a11y-guard", "is_admin": True,
        }, timeout=30), "Create API key")
        env["FLAGSMITH_API_KEY"] = key["key"]
        print("  created")
    else:
        print("  already in .env")

    env.update({
        "FLAGSMITH_URL": write_url,
        "FLAGSMITH_ENV_KEY": env_key,
        "FLAGSMITH_ORG_ID": str(org["id"]),
        "FLAGSMITH_PROJECT_ID": str(project["id"]),
        "FLAGSMITH_ENV_ID": str(environment["id"]),
    })
    write_env(env)

    print("\nDone. Wrote .env")
    print(f"  Dashboard: {write_url}  login {env['FLAGSMITH_ADMIN_EMAIL']} / {env['FLAGSMITH_ADMIN_PASSWORD']}")
    print(f"  SDK events URL: {write_url}/api/")


if __name__ == "__main__":
    main()
