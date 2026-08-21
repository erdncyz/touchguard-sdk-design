# Python 3.12 in the image regardless of what the host has — the host here runs 3.9, and the
# backend targets 3.12. Everything (tests included) is run in the container so that "it works on my
# machine" and "it works" are the same statement.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /srv

# Dependencies get their own layer so that editing a handler rebuilds in seconds instead of
# re-resolving the dependency tree. The stub package exists only so `pip install -e` can see a
# valid project here; the real one is copied over it below, and `-e` means no reinstall is needed.
COPY pyproject.toml ./
RUN mkdir -p app && touch app/__init__.py \
    && python -m pip install --upgrade pip \
    && python -m pip install -e ".[dev]"

COPY alembic.ini ./
COPY migrations ./migrations
COPY tests ./tests
# Development helpers, not part of the app: `tools/seed_demo.py` fills a local database so the
# operator console has something to show. It signs with the shared dev ingest key, which cannot
# exist in production — the app refuses to boot with one.
COPY tools ./tools
COPY app ./app

# Non-root: the container writes nothing but logs, so there is no reason for it to be able to.
RUN useradd --create-home --uid 10001 touchguard && chown -R touchguard:touchguard /srv
USER touchguard

EXPOSE 8000

# Exec form, and no --reload: PID 1 is uvicorn itself, so SIGTERM reaches it and in-flight requests
# drain instead of being killed by a shell that ignores signals.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
