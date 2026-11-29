"""Simulated shoppers for the demo experiment (the hackathon allows simulated traffic).

Each shopper visits the real checkout page (so the shop records the exposure through
Flagsmith, like a real visit) and buys with a probability that depends on the version
it was shown. Buying posts the real form, so the shop sends `checkout_completed`.

    python scripts/shoppers.py --count 800 --control-rate 0.40 --animated-rate 0.46
"""

from __future__ import annotations

import argparse
import random
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import httpx

VARIANT_RE = re.compile(r'name="a11y-guard-variant" content="(\w+)"')


def shop(client: httpx.Client, base: str, uid: str, rates: dict[str, float], rng: random.Random) -> tuple[str, bool]:
    page = client.get(f"{base}/checkout", params={"user": uid})
    match = VARIANT_RE.search(page.text)
    version = match.group(1) if match else "control"
    if rng.random() >= rates.get(version, rates["control"]):
        return version, False
    resp = client.post(f"{base}/checkout", data={
        "uid": uid, "name": "Sim Shopper", "email": f"{uid}@example.com",
        "shipping": rng.choice(["standard", "express"]), "card": "4111 1111 1111 1111",
    })
    return version, resp.status_code == 200 and "Thank you" in resp.text


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--count", type=int, default=800)
    p.add_argument("--base", default="http://localhost:3000")
    p.add_argument("--control-rate", type=float, default=0.40)
    p.add_argument("--animated-rate", type=float, default=0.46)
    p.add_argument("--workers", type=int, default=16)
    p.add_argument("--seed", type=int, default=None)
    args = p.parse_args()

    run = datetime.now().strftime("%H%M%S")
    rates = {"control": args.control_rate, "animated": args.animated_rate}
    seen, bought = Counter(), Counter()
    with httpx.Client(timeout=30) as client, ThreadPoolExecutor(args.workers) as pool:
        futures = [
            pool.submit(shop, client, args.base, f"shopper-{run}-{n:04d}", rates, random.Random(None if args.seed is None else args.seed + n))
            for n in range(args.count)
        ]
        for f in futures:
            version, did_buy = f.result()
            seen[version] += 1
            bought[version] += did_buy

    print(f"{args.count} shoppers (run {run}):")
    for v in sorted(seen):
        print(f"  {v:<9} {seen[v]:>4} visits  {bought[v]:>4} purchases  ({bought[v] / seen[v]:.0%})")


if __name__ == "__main__":
    main()
