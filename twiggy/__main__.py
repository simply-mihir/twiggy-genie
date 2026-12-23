"""python -m twiggy: one command that keeps the port, and Genie's own MCP address, in step."""

import os

import uvicorn

from .config import settings

# Forwarded headers are believed only where a proxy is known to be in front; elsewhere anyone could send them.
_proxies = os.environ.get("FORWARDED_ALLOW_IPS") or ("*" if os.environ.get("RENDER") else "127.0.0.1")
uvicorn.run("twiggy.api:app", host="0.0.0.0", port=settings.port, proxy_headers=True, forwarded_allow_ips=_proxies,
            log_level=os.environ.get("LOG_LEVEL", "info"))
