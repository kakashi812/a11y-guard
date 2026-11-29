"""Demo shop: one checkout page in two versions, chosen per visitor by Flagsmith.

Run:  uvicorn shop.app:app --port 3000
Visit: http://localhost:3000/checkout?user=alice
"""

from __future__ import annotations

import os
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from shop import flags

HERE = Path(__file__).parent


@asynccontextmanager
async def lifespan(_app):
    yield
    flags.close()  # don't lose buffered events on shutdown


app = FastAPI(title="Demo shop", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(directory=HERE / "templates")

SHIPPING = {"standard": "Standard (3–5 days) — free", "express": "Express (1 day) — ₹149"}
PRODUCT = {"name": "Ceramic pour-over coffee set", "price": "₹2,499"}


def _template_for(version: str) -> str:
    if version == "animated":
        fixed = os.getenv("SHOP_ANIMATED_FIXED") == "1"
        return "checkout_animated_fixed.html" if fixed else "checkout_animated.html"
    return "checkout_control.html"


def _visitor(request: Request, user: str | None) -> tuple[str, bool]:
    """Visitor ID from ?user=, else the uid cookie, else a new one. Returns (id, is_new_cookie)."""
    if user:
        return user, True
    if cookie := request.cookies.get("uid"):
        return cookie, False
    return f"visitor-{uuid.uuid4()}", True


def _render(request: Request, uid: str, version: str, *, values=None, errors=None, status=200):
    response = templates.TemplateResponse(
        request,
        _template_for(version),
        {
            "uid": uid,
            "version": version,
            "product": PRODUCT,
            "shipping": SHIPPING,
            "values": values or {},
            "errors": errors or {},
        },
        status_code=status,
    )
    response.set_cookie("uid", uid, httponly=True, samesite="lax")
    return response


@app.get("/")
def home() -> RedirectResponse:
    return RedirectResponse("/checkout")


@app.get("/checkout", response_class=HTMLResponse)
def checkout(request: Request, user: str | None = None):
    uid, _ = _visitor(request, user)
    return _render(request, uid, flags.checkout_version(uid))


@app.post("/checkout", response_class=HTMLResponse)
def submit(
    request: Request,
    uid: str = Form(...),
    name: str = Form(""),
    email: str = Form(""),
    shipping: str = Form(""),
    card: str = Form(""),
):
    values = {"name": name, "email": email, "shipping": shipping, "card": card}
    errors = {}
    if not name.strip():
        errors["name"] = "Enter your full name."
    if "@" not in email:
        errors["email"] = "Enter an email address like name@example.com."
    if shipping not in SHIPPING:
        errors["shipping"] = "Choose a shipping option."
    if len(card.replace(" ", "")) < 12 or not card.replace(" ", "").isdigit():
        errors["card"] = "Enter a card number (12–19 digits)."

    if errors:
        # Same version as before: the SDK result is deterministic for this ID.
        return _render(request, uid, flags.checkout_version(uid), values=values, errors=errors, status=422)

    flags.track_purchase(uid)
    return templates.TemplateResponse(request, "thanks.html", {"product": PRODUCT, "name": name})


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
