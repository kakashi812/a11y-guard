"""Flagsmith client for the demo shop.

The shop asks Flagsmith which checkout version a visitor gets (this records the
experiment exposure) and reports purchases as events.
"""

from __future__ import annotations

import logging
import os
from functools import lru_cache

from flagsmith import EventProcessorConfig, Flagsmith

log = logging.getLogger(__name__)

FLAG_NAME = os.getenv("SHOP_FLAG", "checkout_design")
CONTROL = "control"


@lru_cache(maxsize=1)
def client() -> Flagsmith:
    url = os.environ.get("FLAGSMITH_URL", "http://localhost:8000").rstrip("/")
    return Flagsmith(
        environment_key=os.environ["FLAGSMITH_ENV_KEY"],
        api_url=f"{url}/api/v1/",
        enable_events=True,
        # Self-hosted with the Flagsmith database: events go to the API itself.
        event_processor_config=EventProcessorConfig(
            events_api_url=f"{url}/api/",
            flush_interval_seconds=2,
        ),
    )


def checkout_version(visitor_id: str) -> str:
    """Return the checkout version for this visitor and record the exposure."""
    try:
        flag = client().get_experiment_flag(FLAG_NAME, identifier=visitor_id)
    except Exception:  # Flagsmith down or flag missing: fall back to the safe version.
        log.exception("Flagsmith unavailable; serving control")
        return CONTROL
    value = flag.value if flag.enabled else None
    return str(value) if value else CONTROL


def track_purchase(visitor_id: str) -> None:
    try:
        client().track_event("checkout_completed", identifier=visitor_id)
    except Exception:
        log.exception("Could not send checkout_completed")


def close() -> None:
    """Send any buffered events. Called when the shop shuts down."""
    if client.cache_info().currsize:
        client().close()
