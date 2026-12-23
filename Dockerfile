FROM node:24-alpine AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-fund --no-audit
COPY web ./
RUN npm run build

FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim AS deps
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_NO_CACHE=1
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-editable --python /usr/local/bin/python3

FROM python:3.13-slim-bookworm
WORKDIR /app
RUN useradd --system app && chown app /app
COPY --from=deps /app/.venv ./.venv
COPY --chown=app data ./data
COPY --chown=app twiggy ./twiggy
COPY --from=web --chown=app /web/dist ./web/dist
USER app
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s CMD ["python", "-c", "import os, urllib.request as r; r.urlopen(f\"http://127.0.0.1:{os.environ.get('PORT', '8080')}/healthz\", timeout=4)"]
CMD ["python", "-m", "twiggy"]
