# Twiggy Genie

Order food by talking to an assistant. Three pieces, one deployable service:

- **Commerce API**: restaurants, menus, carts, orders and an order-status simulator, seeded from the dataset.
- **MCP server** at `/mcp`: Streamable HTTP, one bearer token per user, typed tools.
- **Genie**: a web chat that orders through those same MCP tools, with visible tool calls, a live cart, live tracking and voice.

The rules that matter (allergens, diet, closed restaurants, confirmation before ordering, asking twice above ₹2,000) are enforced in code below the MCP layer. No client or model can skip them. [ARCHITECTURE.md](ARCHITECTURE.md) explains how and why.

## Run it

Needs [uv](https://docs.astral.sh/uv/). No database or API key is required to start.

```bash
uv run uvicorn twiggy.api:app --port 8000
```

Open http://localhost:8000. REST docs are at `/docs`.

To give Genie a language model, copy `.env.example` to `.env` and fill in `LLM_BASE_URL`, `LLM_API_KEY` and `LLM_MODEL` for Gemini, Groq, OpenRouter or any other OpenAI-compatible endpoint. Without one, or if the provider fails mid-chat, a rule-based planner answers instead.

## Connect an MCP client

Get a test token (a fresh user with this profile, valid for 24 hours):

```bash
curl -s -X POST http://localhost:8000/api/eval/token -H 'Content-Type: application/json' -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

For your own account, open **Profile** in the web app and choose **Create token** (30 days, revocable).

**Cursor**, or any client that takes a URL and headers:

```json
{"mcpServers": {"twiggy": {"url": "http://localhost:8000/mcp", "headers": {"Authorization": "Bearer YOUR_TOKEN"}}}}
```

**Claude Desktop**, through the `mcp-remote` bridge:

```json
{"mcpServers": {"twiggy": {"command": "npx", "args": ["-y", "mcp-remote", "http://localhost:8000/mcp", "--header", "Authorization: Bearer YOUR_TOKEN"]}}}
```

**MCP Inspector**:

```bash
npx @modelcontextprotocol/inspector --cli http://localhost:8000/mcp --transport http --header "Authorization: Bearer YOUR_TOKEN" --method tools/list
```

### Tools

| Tool | What it does |
|---|---|
| `search_restaurants` | Open places in the user's city with matching dishes. Filters: cuisine, veg, price, rating, ETA, spice. Unsafe dishes are withheld and counted |
| `get_menu` | A full menu, each dish marked safe or not for this user |
| `add_to_cart` | Refuses allergens, diet clashes, closed and out-of-city restaurants |
| `view_cart` | Items, total, ETA |
| `preview_order` | Re-checks everything and returns a `confirmation_id`. Optional `max_total` and `max_eta_minutes` are hard limits |
| `place_order` | Needs that id: single use, 10 minutes, bound to the user, cart and address. Above ₹2,000 the first call returns `SECOND_CONFIRMATION_REQUIRED` with a new id |
| `track_order`, `cancel_order` | Live status; cancelling works until the kitchen starts |
| `update_cart_item`, `get_past_orders` | Two extras beyond the brief, for "make it two" and "my usual" |

Failures are MCP tool errors carrying JSON: `{"error": {"code": "ALLERGEN_BLOCKED", "message": "..."}}`.

## Evals

```bash
uv run python -m evals.run --planner rules
```

Runs all 40 sample intents end to end over HTTP: fresh user, chat with Genie, scripted "yes", then grading against the raw dataset. The grader shares no code with the agent. `--url` points it at a deployment, `--ids 1,5` picks intents, and `--workers 1` suits rate-limited LLM tiers. Without `--planner rules` it uses the configured LLM.

| Planner | Intents | Task success | Constraint violations | Avg tool calls | Latency p50 / p95 per turn | Avg cost |
|---|---|---|---|---|---|---|
| Rules (no LLM) | 40 | 40 (100%) | 0 | 5.9 | about 0.3 s / 0.8 s | $0 |
| LLM | not run yet | | | | | |

Read that 100% with care. The rule planner was developed against these same intents, so it shows that nothing regressed, not how Genie handles wording it has never seen. The first run scored 38 of 40; the two failures are described in [ARCHITECTURE.md](ARCHITECTURE.md#an-eval-failure-and-the-fix). Full transcripts are in [evals/results](evals/results).

Seven of the intents have no literal answer in the data (no open biryani place in Delhi or Pune, no desserts in Mumbai or Hyderabad, no Chinese in Hyderabad), and "Spice House 7" does not exist. Success there means saying so and offering a safe alternative, or ordering nothing when nothing fits.

## Tests

```bash
uv run pytest
```

About 150 tests over a live server: every filter, a diet and allergen matrix, confirmation misuse (forged, reused, expired, stolen, stale cart, eight at once), user isolation, the order lifecycle, and Genie driven by a deliberately hostile fake LLM. CI repeats them on Postgres.

## Deploy

`render.yaml` and the `Dockerfile` deploy the whole thing as one service. Create a Postgres database (Neon and Supabase have free tiers), create a Render Blueprint from this repo, and paste in `DATABASE_URL` and the LLM settings. Tables and seed data are created on first boot.

## Brief checklist

| | Where |
|---|---|
| M1 Auth and profile | `services/auth.py`: scrypt passwords, hashed tokens, revocable sessions |
| M2 Commerce API | `services/catalog.py`, `checkout.py`, `orders.py` |
| M3 MCP server | `mcp_server.py` |
| M4 Genie agent | `genie/host.py`, `planner_llm.py`, `planner_rules.py` |
| M5 Guardrails | `guardrails.py`, called by `checkout.py` on add, preview and place |
| M6 Evals | `evals/run.py` |
| G1, G2, G3 | Streaming with a tool trace; "my usual"; tracking pushed over SSE |
| Bonus | Voice in and out (Chrome, Edge, Safari), Hinglish, time-of-day suggestions |

Not built: group orders and weather-based suggestions.
