"""Each test process gets its own database and its own live server on a free port."""

import os
import socket
import tempfile
import threading
import time

with socket.socket() as _s:
    _s.bind(("127.0.0.1", 0))
    PORT = _s.getsockname()[1]

if os.environ.get("TEST_DATABASE_URL"):
    os.environ["DATABASE_URL"] = os.environ["TEST_DATABASE_URL"]
else:
    os.environ["DATABASE_URL"] = f"sqlite:///{tempfile.mkdtemp()}/test.db"
os.environ |= {
    "PORT": str(PORT), "PUBLIC_URL": f"http://127.0.0.1:{PORT}", "MCP_URL": f"http://127.0.0.1:{PORT}/mcp",
    "RATE_LIMITS": "off", "LLM_API_KEY": "", "LLM_MODEL": "", "LLM_BASE_URL": "",
}

import httpx  # noqa: E402
import pytest  # noqa: E402
import uvicorn  # noqa: E402

from twiggy.api import app  # noqa: E402

BASE = f"http://127.0.0.1:{PORT}"


@pytest.fixture(scope="session", autouse=True)
def server():
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning"))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    deadline = time.time() + 30
    while not srv.started:
        assert time.time() < deadline, "server did not start"
        time.sleep(0.05)
    yield BASE
    srv.should_exit = True
    thread.join(5)


class Mcp:
    """Raw JSON-RPC over HTTP, so the tests see exactly what goes over the wire."""

    def __init__(self, token):
        self.http = httpx.Client(base_url=BASE, timeout=30, headers={
            "Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": "2025-06-18"})

    def rpc(self, method, params=None):
        return self.http.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})

    def call(self, name, **args):
        result = self.rpc("tools/call", {"name": name, "arguments": args}).json()["result"]
        if result.get("isError"):
            text = result["content"][0]["text"]
            if '{"error"' not in text:
                return {"error": {"code": "INVALID_INPUT", "message": text}}
            import json
            return json.loads(text[text.index('{"error"'):])
        return result["structuredContent"]

    def code(self, name, **args):
        return self.call(name, **args).get("error", {}).get("code")


def eval_token(diet="nonveg", allergens=(), city="Bengaluru", **kw):
    r = httpx.post(f"{BASE}/api/eval/token", json={"diet": diet, "allergens": list(allergens), "city": city, **kw})
    assert r.status_code == 200, r.text
    return r.json()["token"]


@pytest.fixture
def client():
    return lambda **profile: Mcp(eval_token(**profile))


@pytest.fixture(scope="session")
def dishes():
    import json

    from twiggy.config import ROOT
    return json.loads((ROOT / "data/dishes.json").read_text())


@pytest.fixture(scope="session")
def restaurants():
    import json

    from twiggy.config import ROOT
    return {r["id"]: r for r in json.loads((ROOT / "data/restaurants.json").read_text())}
