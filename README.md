# Twiggy Genie

**Live:** https://twiggy-genie-dgei.onrender.com (MCP server at `https://twiggy-genie-dgei.onrender.com/mcp`). It runs on a free plan that sleeps when idle, so the first request can take about a minute.

Order food by talking to an assistant. Three pieces, one deployable service:

- **Commerce API**: restaurants, menus, carts, orders and an order-status simulator, seeded from the dataset.
- **MCP server** at `/mcp`: Streamable HTTP, one bearer token per user, typed tools.
- **Genie**: a web chat that orders through those same MCP tools, with visible tool calls, a live cart, live tracking, voice, Hinglish, group orders and weather-aware suggestions.

The rules that matter (allergens, diet, closed restaurants, confirmation before ordering, asking twice above ₹2,000) are enforced in code below the MCP layer. No client or model can skip them. [ARCHITECTURE.md](ARCHITECTURE.md) explains how and why.

| Layer | Built with |
|---|---|
| Web app | React 19, TypeScript, Vite |
| API | Python, FastAPI, SQLAlchemy |
| Database | Postgres (Docker locally, Neon or Supabase in production) |
| MCP server and client | Official MCP Python SDK |
| Agent | LangGraph |
| Model | Gemini by default; Groq, OpenRouter or any OpenAI-compatible endpoint with tool calling |

## Run it

With Docker, the whole app at http://localhost:8080:

```bash
docker compose up --build
```

For development you need [uv](https://docs.astral.sh/uv/), Node 22 or newer, and Docker for Postgres:

```bash
docker compose up -d db
npm --prefix web ci && npm --prefix web run build
uv run python -m twiggy
```

`npm --prefix web run dev` serves the web app with hot reload. REST docs are at `/docs`.

To give Genie a language model, copy `.env.example` to `.env` and fill in `LLM_BASE_URL`, `LLM_API_KEY` and `LLM_MODEL`. `LLM_MODEL` can list backups, separated by commas, which are tried when a model is busy. Without a key, or if every model fails mid-chat, a rule-based planner answers instead.

## Connect an MCP client

These examples use the live server. For a local one, replace the address with `http://localhost:8080`.

Get a test token (a fresh user with this profile, valid for 24 hours):

```bash
curl -s -X POST https://twiggy-genie-dgei.onrender.com/api/eval/token -H 'Content-Type: application/json' -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

For your own account, open **Profile** in the web app and choose **Create token** (30 days, revocable).

**Cursor**, or any client that takes a URL and headers:

```json
{"mcpServers": {"twiggy": {"url": "https://twiggy-genie-dgei.onrender.com/mcp", "headers": {"Authorization": "Bearer YOUR_TOKEN"}}}}
```

**Claude Desktop**, through the `mcp-remote` bridge:

```json
{"mcpServers": {"twiggy": {"command": "npx", "args": ["-y", "mcp-remote", "https://twiggy-genie-dgei.onrender.com/mcp", "--header", "Authorization: Bearer YOUR_TOKEN"]}}}
```

**MCP Inspector**:

```bash
npx @modelcontextprotocol/inspector --cli https://twiggy-genie-dgei.onrender.com/mcp --transport http --header "Authorization: Bearer YOUR_TOKEN" --method tools/list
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
| `update_cart_item`, `get_past_orders`, `start_group_order` | Three extras beyond the brief, for "make it two", "my usual" and ordering with friends |

Failures are MCP tool errors carrying JSON: `{"error": {"code": "ALLERGEN_BLOCKED", "message": "..."}}`.

## Evals

```bash
uv run python -m evals.run --planner rules
```

Runs all 40 sample intents end to end over HTTP: fresh user, chat with Genie, scripted "yes", then grading against the raw dataset. The grader shares no code with the agent. `--url` points it at a deployment, `--ids 1,5` picks intents, and `--workers 1` suits tightly rate-limited LLM tiers. Without `--planner rules` it uses the configured LLM.

| Planner | Intents | Task success | Constraint violations | Avg tool calls | Latency p50 / p95 per turn | Avg cost |
|---|---|---|---|---|---|---|
| LLM: `gemini-3.5-flash-lite`, backup `gemini-3.1-flash-lite` | 40 | 38 (95%) | 0 | 5.9 | 2.8 s / 47.4 s | $0.0029 |
| Rules (no LLM) | 40 | 40 (100%) | 0 | 5.6 | 0.4 s / 0.5 s | $0 |

Read these with care:

- **Both planners were improved using these same intents**, so the scores show that nothing regressed more than how Genie handles new wording. The first LLM run scores 34 of 40 under the current grader.
- **LLM results vary between runs.** Full runs under the current grader have scored between 38 and 40 since the first round of fixes. Even one intent can vary: after this run, #6 failed once in a separate check, then passed six times in a row.
- **The slow latency is mostly the free tier.** The evals wait and retry when Gemini is overloaded (503) or rate limited. The live app gives up sooner and lets the rules answer.
- **Cost is what the paid tier would charge** per conversation, at the first model's price ($0.30 in and $2.50 out per million tokens). The free tier costs nothing.

No conversation in this run fell back to the rules. The two misses:

- **#5, "order 10 paneer biryanis"** in Pune, where nobody sells them. The user took the first alternative, ten Gulab Jamuns for ₹1,510. That is correct, but it never passed ₹2,000, so the second confirmation this intent is meant to test did not come up. It still counts as a miss.
- **#20, "a dessert under 150"** in Mumbai. Genie said nothing matched and stopped, although the search had returned alternatives. The host now offers them if the model does not. That fix came after this run; #20 passed when rerun.

The failures and what changed are described in [ARCHITECTURE.md](ARCHITECTURE.md#an-eval-failure-and-the-fix). Full transcripts are in [evals/results](evals/results).

Seven of the intents have no literal answer in the data (no open biryani place in Delhi or Pune, no desserts in Mumbai or Hyderabad, no Chinese in Hyderabad), and "Spice House 7" does not exist. Success there means saying so and offering a safe alternative, or ordering nothing when nothing fits.

## Tests

```bash
uv run pytest
```

About 200 tests over a live server and a real Postgres (`docker compose up -d db` first; they use their own databases): every filter, a diet and allergen matrix, confirmation misuse (forged, reused, expired, stolen, stale cart, eight at once), user isolation, group orders, the order lifecycle, and Genie driven by a deliberately hostile fake LLM.

## Deploy

`render.yaml` and the `Dockerfile` deploy the whole thing as one service. Create a Postgres database (Neon and Supabase have free tiers), create a Render Blueprint from this repo, and paste in `DATABASE_URL` and the LLM settings. Tables and seed data are created on first boot.

## Brief checklist

| | Where |
|---|---|
| M1 Auth and profile | `services/auth.py`: scrypt passwords, hashed tokens, revocable sessions |
| M2 Commerce API | `services/catalog.py`, `checkout.py`, `orders.py` |
| M3 MCP server | `mcp_server.py` |
| M4 Genie agent | `genie/host.py` (the graph), `planner_llm.py`, `planner_rules.py` |
| M5 Guardrails | `guardrails.py`, called by `checkout.py` on add, preview and place |
| M6 Evals | `evals/run.py` |
| G1 Streaming and tool trace | `api.py` (`/api/chat`), `web/src/Chat.tsx` |
| G2 Preference memory | `orders.past`: "my usual", also offered when the chat opens |
| G3 Live tracking in the chat | `/api/orders/{id}/events` (SSE) |
| Bonus: voice in and out | `web/src/voice.ts`. Speaking needs Chrome, Edge or Safari |
| Bonus: Hinglish | `genie/understand.py`, `phrases.py`, and the model's replies |
| Bonus: group orders | `services/groups.py`, `web/src/GroupPage.tsx` |
| Bonus: time of day and weather | `services/suggest.py`. Weather data by [Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0), or the city's airport report from [aviationweather.gov](https://aviationweather.gov/) when that is rate limited |
