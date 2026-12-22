FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev
COPY data ./data
COPY twiggy ./twiggy
RUN useradd --system app && chown app /app
USER app
ENV PATH="/app/.venv/bin:$PATH"
CMD ["sh", "-c", "exec uvicorn twiggy.api:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]
