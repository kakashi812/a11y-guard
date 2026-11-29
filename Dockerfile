# a11y-guard itself: the CLI plus a headless Chromium for the robots.
# Used by `docker compose run --rm guard ...` (see docker-compose.yml).
FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1
WORKDIR /app

# Playwright's bundled node needs libatomic before `playwright install` can run.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libatomic1 \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml README.md ./
COPY a11y_guard ./a11y_guard

RUN pip install --no-cache-dir . \
    && playwright install --with-deps chromium

ENTRYPOINT ["a11y-guard"]
CMD ["--help"]
