# a11y-guard

**Accessibility guardrails for Flagsmith A/B tests.**

A/B tests pick whatever sells more. Nothing checks who gets locked out. `a11y-guard` sends robot
testers into a Flagsmith experiment, checks every version for accessibility, reports the results as
Flagsmith guardrail metrics, and pauses a "winning" version that hurts people — or rolls it out when
it is genuinely better.

Built for the WeMakeDevs **Toggle Wars** hackathon (Track 1: test something real, Track 3: build on
open-source Flagsmith).

---

## The problem

A checkout redesign can lift purchases 10% and, at the same time, break keyboard navigation, drop
focus outlines, ignore reduced-motion, and make form errors colour-only. Classic A/B tests only look
at the conversion metric, so the harmful version ships.

Accessibility regressions are measurable, but they are invisible to a conversion dashboard. They
belong in the experiment as **guardrails**: metrics that must not get worse, even when the primary
goal improves.

## How it works

```
            ┌──────────── self-hosted Flagsmith ────────────┐
            │ flag checkout_design · experiment · metrics   │
            │ results · pause / complete                    │
            └──▲────────────▲──────────────▲────────────────┘
   variant +   │            │ events       │ results
   exposure    │            │              │
   ┌───────────┴──┐  ┌──────┴───────┐  ┌───┴─────────────────┐
   │ shop         │◄─│ robot testers│  │ a11y-guard watch    │
   │ ?user=<id>   │  │ (Playwright) │  │ pause / roll out    │
   └──────▲───────┘  └──────────────┘  └─────────────────────┘
          │ checkout_completed
   ┌──────┴───────┐
   │ shoppers.py  │
   └──────────────┘
```

1. The shop asks Flagsmith which version a visitor gets (`get_experiment_flag`). That records the
   exposure, so visitors and robots are counted in the same experiment.
2. Robot testers visit the page as normal visitors, check the version they were given, and send one
   `a11y_pass_<area>` event per area they pass.
3. `a11y-guard watch` reads Flagsmith's results:
   - a guardrail is **harm** when the variant is ≥ 95% likely worse → the experiment is **paused**;
   - the primary metric is ≥ 95% likely better **and** no guardrail is harmed → a human is asked,
     then the variant is **rolled out**;
   - otherwise it keeps collecting.

## How Flagsmith is used

| Flagsmith feature | What a11y-guard does with it |
|---|---|
| Multivariate flag | `checkout_design` = `control` or `animated` |
| Experiment | one per round, 50/50, started/paused/completed through the API |
| Metrics | primary `checkout_completed` (occurrence) + 5 guardrails (count) |
| Guardrail direction | `not_decrease` — the variant must not make accessibility worse |
| Events | Python SDK, sent to the self-hosted API (`/api/v1/events/`) |
| Results API | `GET …/results/`, refreshed at most every 5 minutes |
| Rollout | `POST …/complete/` with `rollout_decision: variant` |
| Pause | `POST …/pause/` when a guardrail loses |

Guardrails use **count** aggregation, not occurrence. Flagsmith shows no verdict on an occurrence
metric until every version has at least 5 events, so a version that fails *every* robot would never
be judged. Each robot sends each pass event once, so the count per visitor is still 0 or 1.

## Quick start (Docker, ~5 minutes)

Requirements: Docker with Compose v2.20+.

```bash
git clone https://github.com/kakashi812/a11y-guard
cd a11y-guard
docker compose up -d            # Flagsmith on :8000, demo shop on :3000, .env written for you
```

The `bootstrap` service creates the admin user, organisation, project, environment, the
experiment-events warehouse connection and an API key, then writes them to `.env`.

Then run the guard inside the same network:

```bash
docker compose --profile tools run --rm guard check-config   # config + Flagsmith reachable
docker compose --profile tools run --rm guard setup          # flag, metrics, experiment → started
docker compose --profile tools run --rm guard robots         # 120 robot testers check both versions
docker compose --profile tools run --rm guard watch --once   # decide: pause, roll out, or keep collecting
docker compose --profile tools run --rm guard report --html reports/report.html
```

Open the shop at <http://localhost:3000/checkout?user=alice> and Flagsmith at
<http://localhost:8000> (credentials are in `.env`).

**Round 2 (the fixed version):**

```bash
SHOP_ANIMATED_FIXED=1 docker compose up -d --force-recreate shop
docker compose --profile tools run --rm guard setup --reset
docker compose --profile tools run --rm guard robots
docker compose --profile tools run --rm guard watch --once
```

## Run it locally (no Docker for the app)

```bash
uv venv && source .venv/bin/activate
uv pip install -e ".[demo]"
playwright install chromium
python scripts/bootstrap_flagsmith.py            # writes .env
uvicorn shop.app:app --port 3000                 # shop

a11y-guard setup
python scripts/shoppers.py --count 1500 --animated-rate 0.47
a11y-guard robots
a11y-guard watch --once
a11y-guard report --html reports/report.html
```

`scripts/run_demo.sh` runs both rounds end to end (it starts and stops the shop itself).

## Use it on your own site

Your site only has to do one thing: pass a stable visitor ID to `get_experiment_flag`, so the
exposure is recorded for the same person the robots and the shop use. That is usually a query
parameter (`?user=…`) or a cookie.

1. Add the flag and the experiment to your site (any SDK).
2. Write `a11y-guard.yml`:

```yaml
flagsmith:
  url: https://flagsmith.example.com
  environment_key: ${FLAGSMITH_ENV_KEY}
  api_key: ${FLAGSMITH_API_KEY}          # organisation API key, for admin calls

experiment:
  flag: checkout_design
  variants: [animated]                   # "control" is the flag's own value
  name: Animated checkout
  hypothesis: The animated checkout increases purchases without making accessibility worse.
  primary_metric:
    name: Checkout completed
    event: checkout_completed

site:
  url: https://shop.example.com/checkout
  identity_param: user                   # robots visit <url>?user=<robot id>
  # identity_cookie: uid                 # or set a cookie instead

robots:
  count: 120
  concurrency: 6
  settings: [desktop, phone, zoom-200, reflow-320, reduced-motion, forced-colors]
  areas: [code, keyboard, visual, motion, forms]
  keyboard_goal: "button[type=submit]"   # what "task complete" means for the keyboard walk
```

3. `a11y-guard check-config`
4. `a11y-guard setup`
5. `a11y-guard robots`
6. `a11y-guard watch`

`${VARS}` are expanded from the environment or a local `.env` file. `${VAR:-default}` also works.

## What the robots check

Each robot is a real Chromium session that loads the page as a visitor, in one of six settings:
desktop, phone, 200% zoom, 320px reflow, reduced motion, forced colours.

| Area | How it is checked |
|---|---|
| **code** | axe-core (serious/critical): language, title, landmarks, alt text, headings, names, labels, contrast, target size, autocomplete… |
| **keyboard** | focus is visible, no traps, and the task (reach `keyboard_goal`) can be done with the keyboard only |
| **visual** | no horizontal scrolling at 320px wide, and nothing is cut off at 200% text zoom |
| **motion** | nothing keeps animating when the user asks for reduced motion |
| **forms** | after an empty submit, errors are announced as text and linked to their fields (not colour-only) |

Each robot sends `a11y_pass_code`, `a11y_pass_keyboard`, `a11y_pass_visual`, `a11y_pass_motion`,
`a11y_pass_forms` — one event per area it passed. Passing is the signal, so a version that fails
everything still has data (0 passes) instead of "no events".

## What still needs a person

Roughly a third of the [A11Y Project checklist](https://www.a11yproject.com/checklist/) cannot be
judged by a robot. `a11y-guard report` prints the list every time:

- Content: plain, simple language
- Images: alt text actually describes the image
- Images: complex images (charts, maps) have a text alternative
- Images: images of text include that text in the alt
- Media: captions and transcripts are accurate
- Appearance: instructions aren't visual-only or audio-only
- Appearance: layout is simple and consistent
- Color contrast: text over images or video stays legible
- Global code: users can extend session timeouts
- Video: no flashing that could trigger seizures

## Results from our run

Two rounds on the demo shop, each with 1,500 simulated shoppers and 120 robot testers. The guardrail
numbers are the share of each version's visitors who passed that area — robots are ~6% of visitors,
so a 100% robot pass rate shows up as ~6%.

### Round 1 — the animated checkout sells more and locks people out

| Metric | control | animated | change | chance better |
|---|---|---|---|---|
| Checkout completed (primary) | 36.9% | 43.8% | **+19%** | 100% |
| code | 6.5% | 0.0% | −100% | 0% |
| keyboard | 6.5% | 0.0% | −100% | 0% |
| zoom & layout | 6.5% | 0.0% | −100% | 0% |
| motion | 6.5% | 0.0% | −100% | 0% |
| forms | 6.5% | 0.0% | −100% | 0% |

The primary metric wins by 19%, and every accessibility guardrail is certain to be worse.
`a11y-guard watch` **paused** the experiment and printed what the robots found: low-contrast text,
buttons without discernible text, a shipping field that can't be filled with the keyboard, no
invalid-field announcement, sideways scrolling at 320px, and an animation that ignores reduced motion.

![Round 1 report](docs/round1-report.png)

![Flagsmith results, round 1](docs/flagsmith-round1.png)

### Round 2 — the fixed version wins without harm

| Metric | control | animated | change | chance better |
|---|---|---|---|---|
| Checkout completed (primary) | 36.8% | 45.6% | **+24%** | 100% |
| code | 6.3% | 8.5% | +34% | 92% |
| keyboard | 6.3% | 8.5% | +34% | 92% |
| zoom & layout | 6.3% | 8.5% | +34% | 92% |
| motion | 6.3% | 8.5% | +34% | 92% |
| forms | 6.3% | 8.5% | +34% | 92% |

Same conversion lift, all five areas now pass. `watch` asked before shipping, then **rolled out**
`animated` to everyone (1,620 users enrolled, >99% chance to be best).

![Round 2 report](docs/round2-report.png)

![Flagsmith results, round 2](docs/flagsmith-round2.png)

## Limitations

- **Robots are extra identities.** They are exposed to the experiment like visitors, so they
  slightly dilute conversion rates — equally in both arms. With 120 robots against 1,500 shoppers
  the effect is small.
- **A robot is not a person.** Automated checks catch code-level regressions well and human
  judgement poorly; the list above is part of the output, not an afterthought.
- **Traffic in this demo is simulated** (allowed by the hackathon). `shoppers.py` visits the real
  checkout page and posts the real form, so exposures and purchases go through the real shop.
- **Results refresh every 5 minutes.** A round needs a few minutes of waiting before it can decide.
- **Robots need the site reachable** from wherever they run, and a visitor ID the site accepts.

## Tracks

- **Track 1 — Test Something Real:** a complete experiment on the demo shop: hypothesis, flag, real
  exposures, primary metric, five guardrails, and an explainable result.
- **Track 3 — Build on Open Source Flagsmith:** `a11y-guard` as a pip-installable CLI, a config file,
  and a one-command self-hosted setup.

## Repo layout

```
a11y_guard/            the reusable package
  cli.py               setup · robots · watch · report · check-config
  config.py            a11y-guard.yml + ${ENV} expansion
  setup.py             flag, metrics, experiment
  flagsmith_api.py     admin API client
  robots.py            robot testers (Playwright)
  checks.py            axe · keyboard · visual · motion · forms
  guard.py             results → decision, terminal + HTML report
shop/                  demo store (FastAPI, two checkout versions)
scripts/
  bootstrap_flagsmith.py   zero-click Flagsmith setup → .env
  shoppers.py              simulated shoppers
  run_demo.sh              both rounds end to end
infra/flagsmith/       self-hosted Flagsmith compose (experiments enabled)
docker-compose.yml     Flagsmith + shop + guard, one command
a11y-guard.yml         config for the demo shop
```

## Licence

MIT
