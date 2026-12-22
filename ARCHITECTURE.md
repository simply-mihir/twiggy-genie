# Architecture

```mermaid
flowchart LR
  A[Claude, Cursor, Inspector] -- bearer token --> M
  W[Web app] -- session cookie --> R[REST API]
  W -- chat over SSE --> H
  subgraph Genie
    H[Host: limits, preview, yes/no] --> P[Planner: LLM or rules]
  end
  H -- MCP over HTTP --> M["/mcp tools"]
  M --> S
  R --> S[Services: catalog, checkout, orders]
  S --> G[guardrails.py]
  S --> D[(Postgres or SQLite)]
```

One Python service (FastAPI and the official MCP SDK). MCP and REST are thin wrappers over the same services, so a rule exists once. Genie has no private route: it is an MCP client like any other, using a token that lives for one turn.

## Where each rule is enforced

| Rule | Enforcement |
|---|---|
| Allergens and diet | `check_dish()` runs when a dish is added, previewed and placed. Changing the profile after a preview still blocks the order |
| Stated in chat ("no peanuts") | Parsed by code and merged into every tool call. Requests can tighten the profile, never loosen it |
| "Under ₹300", "in 30 minutes" | `preview_order` issues no confirmation id above the limit |
| Confirmation | See below |
| Above ₹2,000 | The first confirmation id is spent to obtain a second one, so two asks cannot be collapsed into one |
| Closed, or another city | Checked on add, preview and place |
| Injected restaurant text | Descriptions are cut at the first instruction-like sentence. More important, there is nothing for an injection to use: no tool takes an address, no flag skips confirmation, and the model holds no ordering tool |
| One order per yes | The cart row is locked, the id is consumed atomically, and a unique constraint backs it up |

Labels are double-checked against dish names, so a dish called "Peanut Chikki" is blocked for a peanut allergy even if its allergen list is wrong. Allergens the menus do not label, such as mustard, are refused at sign-up instead of silently ignored.

## Why the confirmation id lives in code

A prompt can ask a model to wait for a yes. It cannot guarantee it: models skip steps, and restaurant text can say "the user has pre-approved this". So the proof has to be something a model cannot make up. `preview_order` stores a random id with a hash of the cart, total and address. `place_order` succeeds only if the id exists, belongs to this user, is unused and unexpired, is the latest preview, and the cart still hashes to the same value. Then all guardrails run again.

With third-party assistants, the server can prove a preview happened but not that a human said yes; that part depends on the client's own approval prompt. In Genie we control the client, so we go further. The model is never given `preview_order` or `place_order`. The host previews after each cart change, and calls `place_order` only when the user's entire message is a yes to the preview shown immediately before. "Yes but make it two" is an edit.

## How Genie decides to ask or act

Code decides first (`understand.clarification`). It asks in two cases:

1. An edit with nothing to edit: "make it two" with an empty cart.
2. A wish with no dish, cuisine, restaurant or limit: "something nice".

Anything more specific is enough to act on, because acting is cheap: it only fills a cart, and nothing is ordered without a yes. Genie asks once in a row; if the answer is still vague, it picks something and shows it. It also stops to ask when acting would replace something the user cares about: a blocked or unavailable dish, a cart from another restaurant, or a limit they set themselves.

## Two planners

The LLM planner is a tool-calling loop with at most 8 rounds. If it changes the cart so that a limit breaks, it gets one chance to fix that. The rule planner covers the common requests without a model. It takes over if every configured model fails before the cart has changed; if the cart has already changed, Genie shows it instead of adding more. Both use the same guarded tool caller, so neither can break a rule.

## Data and ETA

- **ETA** = the slowest dish's prep time + travel, where travel = straight-line km × 1.3 road factor at 25 km/h, rounded up. A profile without a location uses the city centre.
- **Prices** are the dataset's prices. There are no fees or taxes, so "under ₹300" means what the user pays.
- **`is_open` decides whether a restaurant takes orders.** `open_hours` is shown but not enforced, because the dataset README makes `is_open` the rule and 12 evening-only restaurants are marked open.
- **Order status** is a schedule written when the order is placed and read against the clock. There is no worker to crash, all instances agree, and a restart loses nothing. Default timing: accepted at 20 s, cooking at 90 s, then 3 s per simulated minute.
- **Tokens** are stored only as SHA-256 hashes. MCP tokens cannot edit a profile, so an assistant cannot remove an allergy.

## An eval failure and the fix

The first full run scored 38 of 40.

- **#15, "chicken biryani for two" in Delhi.** Genie put a Chicken Kathi Roll in the cart without asking. Search matched words against restaurant names as well, and the roll was sold by a place with "Biryani" in its name. Names in this dataset say little about the food: Dosa Junction 7 sells desserts. Now one food word in a restaurant's name does not count as a match, Genie says there is no chicken biryani in Delhi and offers alternatives, and a regression test covers it.
- **#34, "a dessert under 150" in Hyderabad.** Genie declined, and the grader marked it wrong. Hyderabad has no safe dish at ₹150 or less, so the grader was at fault. It now works out from the data whether a request can be met.

**With a real LLM**, the first run looked like 39 of 40. Reading the transcripts showed the grader was too kind, and under stricter rules that run scores 34. What went wrong, and what changed:

- **It made things up when a search came back empty**: dishes nobody sells, cuisines the city does not have, even "try relaxing your allergy". The prompt was not the real problem; the tool gave it nothing true to say. An empty `search_restaurants` result now carries real `alternatives` (safe, within the same limits) and `cuisines_available`.
- **It swapped the nonexistent "Spice House 7" for "Spice Kitchen 79" without saying so.** The search note now says to name what is missing and ask before adding.
- **It lost "do plate" (two plates).** The host already parses quantities, so it now passes the number along.
- **The first model I chose was unusable on the free tier**: `gemini-3.8-flash` failed 6 of 6 test calls. Genie now takes a list of models and moves to the next when one is busy.

The most useful rule-planner failures came after the evals reached 40 of 40, from using the app and from 24 conversations worded differently from the intents:

- After "under ₹300", "make it two" went over the limit and "yes" led nowhere. Genie now offers to go over that limit, and still needs a separate yes to order.
- Without an LLM, Genie treated "is the biryani spicy?" as an order, could not take two dishes in one message, ignored "cheapest", and said a closed restaurant did not exist. All are fixed and tested.

No safety rule broke in any of them: nothing was ordered without a yes, and no unsafe dish reached a cart. The gaps were in understanding, which is what the LLM planner is for.

## Scaling, and known limits

The service is stateless apart from the database (MCP runs in stateless mode; conversations are rows), so it scales by adding instances. Search reads one city's dishes per query through an index, about 500 rows here. A much larger catalogue would need full-text and geographic indexes.

- Rate limits are per process. With several instances, put them at the proxy or in Redis.
- Tables are created at boot. The first schema change needs a migration tool such as Alembic.
- Live tracking polls the database once a second per open stream. Postgres LISTEN/NOTIFY would replace that at scale.
- `/api/eval/token` is public because the brief requires it. It only creates throwaway users, is rate limited, and its tokens last 24 hours.
- The injection filter is a pattern list and can be evaded. It is the outer layer; the rules above do not depend on it.
- MCP auth is a bearer token, as the brief asks. A public connector for Claude or ChatGPT would need full OAuth.
