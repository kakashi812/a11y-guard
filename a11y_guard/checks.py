"""The accessibility checks one robot runs on one page.

Each check returns a CheckResult: did the page pass this area, and what was found.
Areas map to sections of the A11Y Project checklist (https://www.a11yproject.com/checklist/):

  code      axe-core: everything readable from the page code (lang, title, zoom, landmarks,
            alt text, headings, lists, names, labels, contrast, tables, autocomplete, target size …)
  keyboard  focus is visible, no traps, the task can be done with the keyboard only
  visual    no horizontal scrolling at 320px wide and with text at 200%
  motion    nothing keeps animating when the user asks for reduced motion
  forms     errors are announced as text and linked to their fields
"""

from __future__ import annotations

import importlib.resources
from dataclasses import asdict, dataclass, field

from playwright.async_api import Page

AXE_JS = importlib.resources.files("axe_playwright_python").joinpath("axe.min.js").read_text()

FAILING_IMPACTS = {"serious", "critical"}


@dataclass
class Finding:
    rule: str
    message: str
    target: str = ""
    checklist: str = ""  # A11Y Project checklist item it relates to


@dataclass
class CheckResult:
    area: str
    passed: bool
    findings: list[Finding] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


# ---------------------------------------------------------------- code (axe)
async def check_code(page: Page) -> CheckResult:
    await page.add_script_tag(content=AXE_JS)
    result = await page.evaluate(
        "() => axe.run(document, {resultTypes: ['violations']})"
    )
    findings = []
    for v in result["violations"]:
        if v.get("impact") not in FAILING_IMPACTS:
            continue
        for node in v["nodes"][:3]:
            findings.append(Finding(
                rule=f"axe:{v['id']}",
                message=v["help"],
                target=" ".join(node.get("target", [])) if isinstance(node.get("target"), list) else str(node.get("target")),
                checklist=v.get("helpUrl", ""),
            ))
    return CheckResult("code", not findings, findings)


# ---------------------------------------------------------------- keyboard
_ACTIVE_INFO_JS = """
() => {
  const el = document.activeElement;
  if (!el || el === document.body || el === document.documentElement) return null;
  const r = el.getBoundingClientRect();
  const cs = getComputedStyle(el);
  const focused = [cs.outlineStyle, cs.outlineWidth, cs.outlineColor, cs.boxShadow, cs.borderColor, cs.backgroundColor, cs.textDecorationLine].join('|');
  const style = document.createElement('style');
  style.textContent = '*{transition:none!important}';
  document.head.appendChild(style);
  el.setAttribute('data-a11yg-probe', '1');
  el.blur();
  const cs2 = getComputedStyle(el);
  const blurred = [cs2.outlineStyle, cs2.outlineWidth, cs2.outlineColor, cs2.boxShadow, cs2.borderColor, cs2.backgroundColor, cs2.textDecorationLine].join('|');
  el.focus({focusVisible: true});
  el.removeAttribute('data-a11yg-probe');
  style.remove();
  const name = (el.getAttribute('aria-label') || el.innerText || el.value || el.name || el.id || el.tagName).trim().slice(0, 40);
  return {
    key: el.tagName + '#' + (el.id || '') + '.' + (el.name || '') + '@' + Math.round(r.top) + ',' + Math.round(r.left),
    tag: el.tagName.toLowerCase(), type: el.type || '', role: el.getAttribute('role') || '',
    name, top: r.top + scrollY, left: r.left, width: r.width, height: r.height,
    visible: r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && cs.opacity !== '0',
    focusShows: focused !== blurred,
    isField: ['input', 'select', 'textarea'].includes(el.tagName.toLowerCase()),
  };
}
"""

_SAMPLE_VALUES = {
    "email": "robot@example.com", "name": "Robot Tester", "cc-number": "4111 1111 1111 1111",
    "tel": "5550100", "postal-code": "110001", "numeric": "4111111111111111",
}


async def _type_value(page: Page, info: dict) -> None:
    """Fill the focused field the way a keyboard user would."""
    if info["tag"] == "select":
        await page.keyboard.press("ArrowDown")
        return
    if info["tag"] in ("input", "textarea") and info["type"] not in ("checkbox", "radio", "submit", "button", "hidden"):
        hint = await page.evaluate("() => document.activeElement.autocomplete || document.activeElement.inputMode || document.activeElement.type")
        await page.keyboard.type(_SAMPLE_VALUES.get(hint, "robot test"))
        return
    if info["type"] in ("checkbox", "radio"):
        await page.keyboard.press("Space")


async def _try_operate_widget(page: Page) -> None:
    """A focusable non-field element (e.g. a custom dropdown): try what keyboard users try."""
    for key in ("Enter", "ArrowDown", "Enter"):
        await page.keyboard.press(key)
        await page.wait_for_timeout(60)


async def check_keyboard(page: Page, goal_selector: str, max_tabs: int = 40) -> CheckResult:
    findings: list[Finding] = []
    # Don't let the robot actually buy anything: block the form submission request.
    submitted = {"done": False}

    async def block_submit(route):
        if route.request.method == "POST":
            submitted["done"] = True
            await route.abort()
        else:
            await route.continue_()

    await page.route("**/*", block_submit)
    await page.evaluate("() => { document.activeElement && document.activeElement.blur(); window.scrollTo(0, 0); }")

    seen: list[str] = []
    repeats = 0
    reached_goal = False
    last_top = None
    for _ in range(max_tabs):
        await page.keyboard.press("Tab")
        info = await page.evaluate(_ACTIVE_INFO_JS)
        if info is None:
            if seen:  # focus left the page: we've cycled through everything
                break
            continue
        if seen and info["key"] == seen[-1]:
            repeats += 1
            if repeats >= 3:
                findings.append(Finding("keyboard-trap", f"Focus is stuck on '{info['name']}'", info["key"], "Keyboard: no keyboard traps"))
                break
            continue
        repeats = 0
        if info["key"] in seen:
            break  # wrapped around
        seen.append(info["key"])

        if not info["visible"]:
            findings.append(Finding("focus-invisible-element", f"Keyboard focus lands on something you can't see ('{info['name']}')", info["key"],
                                    "Keyboard: remove invisible focusable elements"))
        elif not info["focusShows"]:
            findings.append(Finding("focus-not-visible", f"No visible focus style on '{info['name']}'", info["key"],
                                    "Keyboard: visible focus style"))
        if last_top is not None and info["top"] < last_top - 60:
            findings.append(Finding("focus-order", f"Focus jumps back up the page to '{info['name']}'", info["key"],
                                    "Keyboard: focus order matches visual order"))
        last_top = info["top"]

        is_goal = await page.evaluate("(sel) => document.activeElement.matches(sel)", goal_selector)
        if is_goal:
            reached_goal = True
            break
        if info["isField"]:
            await _type_value(page, info)
        elif info["tag"] not in ("a", "button"):
            await _try_operate_widget(page)

    if not reached_goal:
        findings.append(Finding("goal-unreachable", "Couldn't reach the main button with the Tab key", goal_selector,
                                "Keyboard: everything works with a keyboard"))
    else:
        # Every named field in the goal's form must have been filled using the keyboard.
        empty = await page.evaluate(
            """(sel) => {
                const goal = document.querySelector(sel);
                const form = goal && goal.closest('form');
                if (!form) return [];
                return [...form.elements].filter(e => e.name && e.type !== 'submit' && e.type !== 'button' && !e.value)
                                         .map(e => e.name);
            }""",
            goal_selector,
        )
        if empty:
            findings.append(Finding("task-incomplete", f"Couldn't fill these with the keyboard: {', '.join(empty)}", goal_selector,
                                    "Keyboard: everything works with a keyboard"))
        else:
            await page.keyboard.press("Enter")
            await page.wait_for_timeout(300)
            if not submitted["done"]:
                findings.append(Finding("submit-not-keyboard", "Pressing Enter on the main button did nothing", goal_selector,
                                        "Controls: use real buttons"))
    await page.unroute("**/*")
    return CheckResult("keyboard", not findings, findings)


# ---------------------------------------------------------------- visual
_HSCROLL_JS = "() => document.documentElement.scrollWidth - document.documentElement.clientWidth"


async def check_visual(page: Page, url: str) -> CheckResult:
    findings = []
    original = page.viewport_size
    await page.set_viewport_size({"width": 320, "height": 640})
    await page.goto(url, wait_until="networkidle")
    overflow = await page.evaluate(_HSCROLL_JS)
    if overflow > 2:
        findings.append(Finding("reflow-320", f"Page scrolls sideways at 320px wide ({overflow}px too wide)", "html",
                                "Mobile and touch: remove horizontal scrolling"))
    await page.set_viewport_size({"width": 1280, "height": 800})
    await page.goto(url, wait_until="networkidle")
    await page.evaluate("() => { document.documentElement.style.fontSize = '200%'; }")
    await page.set_viewport_size({"width": 640, "height": 800})
    await page.wait_for_timeout(100)
    overflow = await page.evaluate(_HSCROLL_JS)
    if overflow > 2:
        findings.append(Finding("text-200", f"With text at 200% the page scrolls sideways ({overflow}px)", "html",
                                "Appearance: readable at 200% text size"))
    if original:
        await page.set_viewport_size(original)
    return CheckResult("visual", not findings, findings)


# ---------------------------------------------------------------- motion
async def check_motion(page: Page, url: str) -> CheckResult:
    await page.emulate_media(reduced_motion="reduce")
    await page.goto(url, wait_until="networkidle")
    await page.wait_for_timeout(300)
    running = await page.evaluate("""() => document.getAnimations()
        .filter(a => a.playState === 'running')
        .map(a => { const t = a.effect.getComputedTiming(); const el = a.effect.target;
                    return {iterations: t.iterations, duration: t.duration, name: a.animationName || '',
                            target: el ? (el.tagName.toLowerCase() + (el.className ? '.' + String(el.className).split(' ').join('.') : '')) : ''}; })
        .filter(a => a.iterations === Infinity || a.duration > 5000)""")
    findings = [Finding("reduced-motion", f"Animation '{a['name']}' keeps running although the user asked for reduced motion",
                        a["target"], "Animation: obey prefers-reduced-motion") for a in running]
    await page.emulate_media(reduced_motion="no-preference")
    return CheckResult("motion", not findings, findings)


# ---------------------------------------------------------------- forms
async def check_forms(page: Page, url: str, goal_selector: str) -> CheckResult:
    await page.goto(url, wait_until="networkidle")
    form_exists = await page.evaluate("(sel) => !!(document.querySelector(sel) || {}).form", goal_selector)
    if not form_exists:
        return CheckResult("forms", True, [])
    # force: an endlessly animated button is never "stable", but a real mouse user can still click it
    await page.click(goal_selector, force=True)  # submit the empty form
    await page.wait_for_load_state("networkidle")
    await page.wait_for_timeout(200)
    report = await page.evaluate("""() => {
        const invalid = [...document.querySelectorAll('[aria-invalid="true"]')];
        const unlinked = invalid.filter(el => {
            const ids = (el.getAttribute('aria-describedby') || '').split(/\\s+/).filter(Boolean);
            return !ids.some(id => (document.getElementById(id) || {}).textContent?.trim());
        }).map(el => el.name || el.id);
        const alert = !!document.querySelector('[role="alert"], [aria-live="assertive"], [aria-live="polite"]');
        return {invalid: invalid.length, unlinked, alert};
    }""")
    findings = []
    if report["invalid"] == 0:
        findings.append(Finding("errors-not-announced", "After submitting an empty form, no field is marked invalid (errors may be colour-only)",
                                "form", "Forms: errors not shown by colour alone"))
    if report["unlinked"]:
        findings.append(Finding("errors-not-linked", f"Error messages aren't linked to: {', '.join(report['unlinked'])}",
                                "form", "Forms: associate errors with their input"))
    return CheckResult("forms", not findings, findings)


HUMAN_CHECKS = [
    "Content: plain, simple language",
    "Images: alt text actually describes the image",
    "Images: complex images (charts, maps) have a text alternative",
    "Images: images of text include that text in the alt",
    "Media: captions and transcripts are accurate",
    "Appearance: instructions aren't visual-only or audio-only",
    "Appearance: layout is simple and consistent",
    "Color contrast: text over images or video stays legible",
    "Global code: users can extend session timeouts",
    "Video: no flashing that could trigger seizures",
]
