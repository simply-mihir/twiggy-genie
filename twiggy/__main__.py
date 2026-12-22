"""python -m twiggy: one command that keeps the port, and Genie's own MCP address, in step."""

import os

import uvicorn

from .config import settings

uvicorn.run("twiggy.api:app", host="0.0.0.0", port=settings.port, proxy_headers=True, forwarded_allow_ips="*",
            log_level=os.environ.get("LOG_LEVEL", "info"))
