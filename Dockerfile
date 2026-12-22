FROM node:24-alpine AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-fund --no-audit
COPY web ./
RUN npm run build

FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev
COPY data ./data
COPY twiggy ./twiggy
COPY --from=web /web/dist ./web/dist
RUN useradd --system app && chown app /app
USER app
ENV PATH="/app/.venv/bin:$PATH"
CMD ["python", "-m", "twiggy"]
