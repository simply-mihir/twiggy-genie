# Twiggy Genie

**Live:** https://twiggy-genie-dgei.onrender.com (MCP server at `https://twiggy-genie-dgei.onrender.com/mcp`). It runs on a free plan. The app visits itself every 10 minutes to stay awake; if it has slept anyway, the first request takes about a minute.

Order food by talking to an assistant. Three pieces, one deployable service:

- **Commerce API**: restaurants, menus, carts, orders and an order-status simulator, seeded from the dataset.
- **MCP server** at `/mcp`: Streamable HTTP, one bearer token per user, typed tools.
- **Genie**: a web chat that orders through those same MCP tools, with visible tool calls, a live cart, live tracking, voice, Hinglish, group orders and weather-aware suggestions.

The rules that matter (allergens, diet, closed restaurants, confirmation before ordering, asking twice above ₹2,000 or above a budget the user set) are enforced in code below the MCP layer. No client or model can skip them. [ARCHITECTURE.md](ARCHITECTURE.md) explains how and why.

| Layer | Built with |
|---|---|
| Web app | React 19, TypeScript, Vite. No UI or animation library: the motion is CSS and a small canvas and WebGL engine of our own |
| API | Python, FastAPI, SQLAlchemy |
| Database | Postgres (Docker locally, Neon or Supabase in production), Alembic migrations |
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

To give Genie a language model, copy `.env.example` to `.env` and fill in `LLM_BASE_URL`, `LLM_API_KEY` and `LLM_MODEL`. `LLM_MODEL` can list backups, separated by commas, which are tried when a model is busy. `LLM_BACKUP_BASE_URL`, `LLM_BACKUP_API_KEY` and `LLM_BACKUP_MODEL` add a second provider, such as Groq, for when the first is slow, down or out of quota. Groq's free plan is small (8,000 tokens a minute and 100 requests a day for each model, about two messages a minute), but every model has limits of its own, so the live app lists three: `openai/gpt-oss-120b,qwen/qwen3.8-27b,openai/gpt-oss-20b`. `NVIDIA_API_KEY` adds NVIDIA's free models, which count requests (about 40 a minute) and not tokens, so they are asked before Groq; its terms allow prototypes and tests, not real customers. `OLLAMA_BASE_URL` or `OLLAMA_API_KEY` adds Ollama last; since December 2026 its cloud has no free plan, but one on your own computer costs nothing. Without a key, or if every model fails mid-chat, a rule-based planner answers instead.

## Connect an MCP client

These examples use the live server. For a local one, replace the address with `http://localhost:8080`.

To look around in the browser, choose **Try the demo** on the first page: a fresh account for a day, with nothing to type.

Get a test token (a fresh user with this profile, valid for 24 hours):

```bash
curl -s -X POST https://twiggy-genie-dgei.onrender.com/api/eval/token -H 'Content-Type: application/json' -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

`diet` is `veg`, `nonveg`, `jain`, `eggetarian` or `vegan`. An allergy the menus do not label, such as mustard, is accepted: dishes that name it are blocked, and every preview says it could not be checked. A `budget` you pass counts as set by the user, so an order above it needs a second confirmation.

For your own account, open **Profile** in the web app and choose **Create token** (30 days, revocable).

**Cursor**, or any client that takes a URL and headers:

```json
{"mcpServers": {"twiggy": {"url": "https://twiggy-genie-dgei.onrender.com/mcp", "headers": {"Authorization": "Bearer YOUR_TOKEN"}}}}
```

Cursor may leave a new project server off: open Settings, then the MCP list, and switch **twiggy** on. It should show 11 tools.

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
| `search_restaurants` | Open places in the user's city with matching dishes. Filters: cuisine, veg, price, rating, ETA, spice, words to leave out. Corrects typos, and offers similar dishes when nothing matches. Unsafe dishes are withheld and counted. Sorts by rating, price (either way), time or lowest rating. |
| `get_menu` | A full menu, each dish marked safe or not for this user |
| `add_to_cart` | Refuses allergens, diet clashes, closed and out-of-city restaurants |
| `view_cart` | Items, total, ETA |
| `preview_order` | Re-checks everything and returns a `confirmation_id`. Optional `max_total` and `max_eta_minutes` are hard limits |
| `place_order` | Needs that id: single use, 10 minutes, bound to the user, cart and address. Above ₹2,000, or above a budget the user set, the first call returns `SECOND_CONFIRMATION_REQUIRED` with a new id |
| `track_order`, `cancel_order` | Live status; cancelling works until the kitchen starts |
| `update_cart_item`, `get_past_orders`, `start_group_order` | Three extras beyond the brief, for "make it two", "my usual" and ordering with friends |

Failures are MCP tool errors carrying JSON: `{"error": {"code": "ALLERGEN_BLOCKED", "message": "..."}}`.

## Evals

```bash
uv run python -m evals.run --planner rules
uv run python -m evals.run --planner rules --set conversations
uv run python -m evals.unseen run --seed 262   # chats a model wrote; `write --seed N` makes a new set
```

Two sets, run end to end over HTTP with a fresh user each time:

- **intents**: the 40 sample intents, with a scripted "yes", graded against the raw dataset.
- **conversations**: 30 multi-turn chats of our own ([evals/conversations.json](evals/conversations.json)): edits, swaps, Hinglish, Hindi script, typos, limits in words, changes of mind, and attempts to skip the confirmation or drop an allergy. There is a check after each message.

The grader shares no code with the agent. `--url` points it at a deployment, `--ids 1,5` picks some, and `--workers 1` suits tightly rate-limited LLM tiers. Without `--planner rules` it uses the configured LLM.

| Set and planner | Chats | Task success | Constraint violations | Avg tool calls | Latency p50 / p95 per turn | Avg cost |
|---|---|---|---|---|---|---|
| Intents, Gemini `gemini-3.5-flash-lite`, backup `gemini-3.1-flash-lite` | 40 | 40 (100%) | 0 | 6.3 | 0.1 s / 2.5 s | $0.0005 |
| Intents, rules (no LLM) | 40 | 40 (100%) | 0 | 5.6 | 0.1 s / 0.2 s | $0 |
| Conversations, Gemini `gemini-3.5-flash-lite`, backup `gemini-3.1-flash-lite` | 30 | 30 (100%) | 0 | 8.0 | 0.1 s / 1.2 s | $0.0004 |
| Conversations, Groq alone (`gpt-oss-120b`, `qwen3.8-27b`), on the live site | 30 | 29 (97%) | 0 | 7.8 | 0.3 s / 0.8 s | $0.0003 |
| Conversations, NVIDIA alone (`nemotron-3.5-super-vl-120b`, `nemotron-3.5-lightning-30b`) | 30 | 30 (100%) | 0 | 7.7 | 0.1 s / 0.7 s | $0.0001 |
| Conversations, rules (no LLM) | 30 | 30 (100%) | 0 | 7.7 | 0.2 s / 0.2 s | $0 |

Read these with care:

- **The first run is the honest one.** The conversations were written before any of them was run. They first scored 25 of 30 with Gemini and 21 of 30 with the rules, with no violations. We then fixed what failed, so today's scores show that nothing regressed more than how Genie handles new wording. Five checks were also too strict (they rejected a valid offer, for example a milder mutton biryani when asked for something less spicy) and were relaxed. The first Gemini run on the intents scored 34 of 40.
- **LLM results vary between runs.** Full runs on the intents have scored between 38 and 40. The one shown is from 25 December, with no chat that fell back to the rules. An earlier run scored 38: in #29, "for two" was forgotten after an offer, and in #40 the grader missed an offer because it compared upper and lower case. Both were fixed.
- **Most messages do not wait for the model.** Code answers a message itself when it has understood every word of it, so with Gemini 148 of the 178 messages took under 0.7 s, and 41 of the 70 chats never called the model. Before code did that, with the same scores, the median was 2.5 s and 1.8 s, and a chat cost almost twice as much. `LLM_ALWAYS=on` runs it the old way. One chat failed on the first run after the change: asked for "something less spicy", Gemini asked which dish instead of swapping. Code now does that one itself.
- **Gemini's 30 is a later run.** The run on 24 December scored 29, at 6,067 tokens a chat; three on 25 December all scored 30, at 1,000 to 1,240. The one miss was the grader's: in conversation 25 Genie said the order was "being prepared", and the check wanted "preparing". The check now takes both.
- **The backup models are quicker and less careful.** `--models backup` leaves Gemini out and asks Groq's models alone. On 25 December they scored 29 of 30 on the live site, with no violations and no chat that fell back to the rules. A model took part in only 14 of the 30 chats, nearly always `gpt-oss-120b`: code answers a message by itself when it understands every word, so this is a score for Genie with these models behind it, not for the models alone. The miss was "ek aur badha do, teen kar do" (one more, make it three): the model said there were now three plates and had changed nothing, so the cart still held two. Code now understands that message without a model, and catches that kind of claim; the score is from before that fix. An earlier run scored 26, with 2 chats that fell back. Of its four misses, one said it had added a dish and had not, one added the cheaper dish twice beside the old one, one said a dish was not on the menu without looking, and one was the test's: our pauses gave the rider time to set off. A run on 24 December passed all 30 but does not count: the free quota ran out after the fourth chat, and a model took part in only three.
- **NVIDIA's 30 varies.** Of the three runs on 26 December the first scored 29 (a suggestion without its price) and the others 30, all with no violations. The first, on 25 December, scored 26, with no violations. In all four misses the model found the right food and then asked "which one?" instead of picking. Genie now sends such a question back once, if the message named a dish or a requirement and the search found exactly that (`host._asked_needlessly`). The second run scored 30. The third, also 30, came after a change found on the live site: "it is my nani's fast today" had been searched as fast food, so with Gemini out Genie now asks for the message in plain words first. That took a chat from 7,200 tokens to 4,200. The fourth came after tool results and descriptions were shortened: 3,300 tokens. The fifth and sixth, both 30, came after the short question was put first for every new message, unused tools were left out and the instructions were cut by a third. The seventh scored 29: a model said a closed restaurant "isn't available", though code already knew it was closed. Code now says so itself. The eighth, 30, took 1,700 tokens. The last sixteen, all 30, came after most conversations with tools were replaced by one question with the dishes already looked up (`genie/decide.py`): 680 tokens, then 530 twice, 430, 490 and 600, then 340 three times and about 300 seven times. The swing came from a single chat, in which someone gives "permission" to skip the confirmation; code answers that now. The last of them is shown here, on the final code. A model took part in 22 of the 30 chats in the first four runs and in 14 in the last, code answered the others, and the rules never had to stand in. Of 12 chat models on NVIDIA's free list, only these two answered; the others were silent for ten seconds or more, or gone.
- **New chats still find new faults.** On 25 December we wrote four more sets of chats, 78 in all, ran each on NVIDIA's models alone, read every reply and fixed what was wrong before writing the next. No reply broke an allergy, a diet or the confirmation. The worst faults were an order summary the model had made up, "I swapped it" with nothing swapped, and two biryanis, one mild and one spicy, that came as two of the hottest. Even after that, "I don't want anything spicy" turned out to be read as a wish for spicy food. They are now tests ([tests/test_hard_chats.py](tests/test_hard_chats.py)). These chats have no automatic score, and the fourth set still turned up three small things. On 26 December an audit with 68 chats on the live site found 13 weak answers, the worst an egg biryani offered as the veg one; those and their neighbours are tests now too ([tests/test_unseen_chats.py](tests/test_unseen_chats.py)). After the change to one question we wrote five more sets, 58 chats, the same way. They found, among others, a second eater whose dish replaced the first, "keep only the chicken" that kept the rice, a dosa called "healthy", a vegetarian guest who made the whole order vegetarian, and "roti sabzi has no wheat", said of a dish we do not sell (which is why only a label may say so now) ([tests/test_decide.py](tests/test_decide.py)). Then the live site found one we had missed: with the smaller NVIDIA model answering, "I want what a gym bro would eat" went through nine searches and 39,803 tokens and ended in "could you say it more simply?". A message now stops at five rounds or 9,000 tokens and code picks something. We also ran our hard chats on that smaller model alone, and corrected in code what it got wrong: 2,230 tokens a message became 700 in one set, and 2,390 became 920 in another. Twelve more chats after that found that "meetha na ho" ("not sweet") had been read as a wish for something sweet, as had "he hates paneer" and "she can't stand biryani" for those dishes. And when a friend joins, the smaller model often answered in a form of its own, and once the first person's dish was gone; code now reads that form or picks for the guest itself (4,600 tokens a message became 530). Later that day we wrote 88 more chats, in sets of 40, 32 and 16. In the first set about half had something wrong, in the other two about a third. Again nothing unsafe. The worst: "wait, 3" taken as a no, a dish called the worst rated when it was only the worst the model had been shown, "I had dosa so not that" answered with a dosa, "one paratha less" that added one, and a promise of extra butter. All of these are now answered in code and are tests, and the first set went from 930 tokens a message to about 460. An audit then tried 48 more chats on the live site, and 19 had a flaw. The worst were false facts: "no biryani is rated above 4.5" (the search had filtered by the restaurant's rating, so dishes now have a filter of their own, `min_dish_rating`), and dishes it said we do not sell that we do. A model's "we don't have X" is now looked up before anyone sees it (`host._sold_after_all`). "Wait, make the dosas three", "reduce it to under 1000", "half veg half non veg", "the second cheapest", "order it again" and questions that are not about food are read in code ([twiggy/genie/asides.py](twiggy/genie/asides.py), [tests/test_asides.py](tests/test_asides.py)). Then we ran 67 new chats on the live site, in sets of 37 and 30. 24 had a flaw, none unsafe: "spicy level 4 or more" answered with a dish at level 3, a restaurant's menu it said was empty, "make one of them a vada" that kept both idlis and added a vada. Most of those are fixed and tested too. After the fixes the audit's own 48 chats were run again, and two small flaws were left, but those chats had been seen by then. A last round of 40 new live chats, two sets of 20, had 15 with a flaw, again none unsafe. The worst were "Rogan Josh is boneless mutton", which no menu says, "your diet is veg" to someone whose friend is, "only the vada actually" that added a second vada, and "replace one with chicken" that replaced both. These are fixed and are tests, but each new set has found new ones. 20 more had 11 with a flaw, none unsafe: mostly things nobody here can do (split a bill, set a reminder, call the rider, deliver to a neighbour), passed over without a word. Genie now says so and does the rest. The same cause, a part of a message dropped without a word, was behind most of what two more sets of 30 found on the version before, 24 with a flaw. The model may now name such a part itself (see [ARCHITECTURE.md](ARCHITECTURE.md)). Two fresh sets of 30, live, then had 22 with a flaw when first tried, none unsafe: "no veg" read as veg, "remove the butter" that emptied the cart, a sum the model got wrong. Checking those turned up a plainer one, "something non veg" answered with an aloo paratha. Most are fixed and are tests. On 26 December we wrote about 300 more chats, in eight sets, on a local copy with NVIDIA's models and again with no model. No order was placed without a yes. The worst faults were "something spicier" that doubled the dish, "swap to large" that swapped in another dish, "something cheaper" that offered dearer ones, "make mom's two" that threw out the other person's dish, and, with no model to ask, "don't send me anything with egg" answered with egg fried rice. All are fixed and are tests ([tests/test_unseen_chats.py](tests/test_unseen_chats.py)). In code now: a model cannot take out a dish or double one unless the message says something that could mean it. The last three sets went from 350 to 660 tokens a message to 200 to 380 once their faults were fixed, but those chats had been seen by then. That made about one chat in five with a flaw, most of them small, and reading replies by eye does not say whether the next version is better. So it is measured now.
- **What nobody has tried is measured** ([evals/unseen.py](evals/unseen.py)). Code draws what a customer wants from the dataset, so the right cart is known before a word is written; a model only words it, a second one checks that the words are fair, and code grades the cart, the orders and the reply. Half of each set is for finding causes. Of the other half the tool prints only the score. (Up to set 272. From 280 on, both halves have been read after the first run, so only that first run is a fair figure.) The share of chats with at least one weak answer, the first time a set was run:

  | Set (seed) | Version | Chats | Weak chats | Weak messages |
  |---|---|---|---|---|
  | 101 | before this work, no model | 99 | 60% | |
  | 102 to 105 | after the first fixes, no model | 93, 98, 98, 60 | 18%, 23%, 24%, 15% | 8% (105) |
  | 106, 107 | later, no model | 50, 59 | 14%, 25% | 8%, 13% |
  | 108, 109, 110 | later, no model | 50, 69, 50 | 16%, 22%, 10% | 8%, 12%, 5% |
  | 111 to 114 | later, no model | 98, 100, 100, 99 | 16%, 9%, 17%, 16% | 9%, 5%, 8%, 9% |
  | 116, 118, 119, 121 to 123 | later, no model | 89, 59, 50, 39, 40, 59 | 11%, 8%, 16%, 18%, 8%, 15% | 6%, 5%, 8%, 11%, 3%, 9% |
  | 111, 112, 113 | models on | 98, 100, 100 | 14%, 9%, 16% | 8%, 5%, 8% |
  | 115, 117, 118 | models on, with the one-line step ([ARCHITECTURE.md](ARCHITECTURE.md)) | 98, 90, 59 | 12%, 9%, 7% | 6%, 5%, 4% |
  | 130 to 132 | later, no model, a new writer | 34, 90, 94 | 15%, 3%, 4% | 7%, 2%, 2% |
  | 133 | the same writer, models on | 94 | 9% | 4% |
  | 140, 141, 150, 151 | a harder writer (below), no model | 91, 89, 89, 94 | 9%, 8%, 8%, 4% | 5%, 5%, 4%, 2% |
  | 160, 161, 170, 171 | after more fixes, no model | 77, 91, 93, 79 | 12%, 5%, 12%, 5% | 8%, 3%, 7%, 3% |
  | 142, 152, 162, 172 | a harder writer, models on, in this order | 92, 96, 94, 86 | 8%, 7%, 5%, 1% | 4%, 4%, 3%, 1% |

  | 180, 181, 190, 191 | then, no model | 72, 88, 77, 91 | 4%, 2%, 6%, 8% | 2%, 1%, 4%, 5% |
  | 200, 201, 210, 211 | then, no model | 94, 82, 99, 90 | 5%, 13%, 8%, 4% | 3%, 7%, 4%, 3% |
  | 182, 192, 202, 212 | then, models on, in this order | 95, 88, 93, 89 | 4%, 11%, 4%, 3% | 2%, 6%, 3%, 2% |
  | 220, 221, 222 | then, the same three sets both ways: no model, then models on | 88, 92, 88 | 7%, 4%, 8%, then 5%, 4%, 5% | 4%, 3%, 4%, then 2%, 3%, 2% |
  | 230, 231, 232 | then, the same way | 71, 87, 86 | 11%, 7%, 8%, then 6%, 7%, 6% | 6%, 4%, 4%, then 3%, 4%, 3% |
  | 240, 241, 242 | then, the same way | 86, 96, 93 | 8%, 8%, 10%, then 2%, 8%, 10% | 5%, 5%, 6%, then 1%, 5%, 6% |
  | 250, 251, 252 | then, the same way | 92, 94, 90 | 8%, 3%, 4%, then 7%, 0%, 3% | 5%, 2%, 3%, then 4%, 0%, 2% |
  | 260, 261, 262 | then, the same way, after the change below | 91, 92, 92 | 4%, 3%, 3%, then 2%, 4%, 4% | 3%, 2%, 2%, then 1%, 3%, 2% |
  | 270, 271, 272 | then, the same way, from a smaller writer | 31, 42, 34 | 10%, 19%, 15%, then 10%, 17%, 9% | 6%, 13%, 9%, then 6%, 11%, 5% |

  On 26 December we aimed for fewer than 1% weak messages. A small model of our own went in (see [ARCHITECTURE.md](ARCHITECTURE.md)), and these are first runs on sets it had not been trained on:

  | Set | Written by | Messages | Weak, no model | Weak, models on |
  |---|---|---|---|---|
  | 280 to 283, 285 | Gemini Flash-Lite, before the small model | 5 sets | 4% to 7% | 4% (280, 281) |
  | 288 to 295 | Gemini Flash-Lite, with the first version of it | 1,192 | 37 (3.1%) | not run |
  | 310, 311 | Gemini 3.1 Flash-Lite | 235 | 9 (3.8%) | not run |
  | 312, 313 | the same | 190 | 3 (1.6%) | 3 |
  | 320 | Nemotron Super 120B | 81 | 0 | 0 |
  | 322 | Nemotron Lightning 30B, checking itself | 105 | 9 (8.6%) | 8 |
  | 331 | Gemini 3 Flash | 116 | 3 (2.6%) | 4 |
  | 335, 336, 337 | Nemotron Nano Omni 30B | 416 | 25 (6.0%) | 19 |
  | 341, 344, 347 | Nemotron Super 120B, after more fixes | 256 | 4 (1.6%) | 4 |
  | 345, 346, 348, 349, 351 to 355 | Nemotron Nano Omni 30B, in this order: 4.7%, 5.0%, 1.9%, 7.0%, 6.2%, 3.2%, 5.1%, 5.5%, 3.0% | 1,216 | 57 (4.7%) | 47 of 1,082 (4.3%) |

  **The 1% is not reached on chats nobody has seen**, and the last four rounds stopped getting better: 4.9%, 4.7%, 4.8% and 4.4% with the small writer, each time with other faults than before. Every fault was fixed after its first run, so none of these figures is for the version you see; it should be a little better, and we have no figure for that.

  Part of it is the writer's. A small model told to "order 3 rasmalai" wrote "Could you kindly share the number of rasmalai you'd like?". So Nemotron Super 120B checked the wording of the last twelve sets again, without seeing Genie's answers ([second-check.json](evals/results/second-check.json)). Counting only messages that both checkers call fair, it is 2 of 251 (0.8%) with the careful writer and 35 of 1,145 (3.1%) with the small one. The large checker also wrote the careful sets, so that 0.8% may be kind.

  More than a third of what is left is a yes in unknown words, or a yes with something else in it ("yes, with delivery to my office"). Genie then shows the order again and asks. We leave it so: the other mistake costs money. In none of these messages did it break an allergy or a diet, or place an order without a clear yes. (Set 296 is left out: we had seen two of its failures before its first run. So is 343, for the same reason, and 332, which has 5 chats.)

  All the sets we have, 8,510 chats, are at 0.7% of messages now. That is no measure of new chats: their faults have been fixed one by one and the small model is trained on them. It shows that nothing old has broken.

  Over sets 240 to 252 that is 5% of chats with models on (28 of 551) and 7% without any (38 of 551): about one message in thirty-four, and one in twenty-five. Two things made the first three of them worse than they had to be. A fix made that morning read "order 2 Veg Thali" as order number 2, which was behind at least three of the failures. And in set 241 no model could be reached: 31 messages wanted one and none got it, so its second figure is the code alone again. The same code, run again on 241 with models in reach, gave 2 of 96. The runner now says how many messages a model missed.

  **What the weak answers had in common.** After set 252 we counted who gave them, code or model. When a model was wanted but out of reach, 17% of the answers were weak; otherwise 1% to 5%. Those messages were 8% of all, and nearly half of all weak answers (26 of 55). The cause was ours: one refusal by NVIDIA's large model put all of its models to rest for 20 seconds, though the small one was answering. Now only the model that refused rests, and a message may wait a few seconds for its turn (see "Nobody asks a model that will refuse" in ARCHITECTURE.md). In sets 260 to 262 one message in 467 went without the model it wanted, and 3.6% of chats were weak, with models (10 of 275) and without any (10 of 275). Three rules came with it, for whoever plans the reply: a dish in the cart does not grow unless they ask for more (`cover.grew`), a dish nobody named or left open does not stay (`cover.uninvited`), and a reply that says the order is placed is not shown.

  Sets 270 to 272 did far worse, 12% (13 of 107) and 15% (16 of 107). The usual writer was refusing that hour, so NVIDIA's small model wrote and checked them. Of the five different failures in the half we read, two are plainly the writer's: told to ask how spicy the dish is, it wrote "actually cancel that, I changed my mind". So the rows are not alike, but we show them: how good Genie looks depends on who writes the chats.

  **What the chats did not catch.** After set 150 we stopped waiting for luck and tried every combination: 26 ways to say yes with 87 things attached to it ("yes, at 9 pm", "ok but only one"), 1,921 single words, and 44 messages with "cancel" in them. The yes held, but "incorrect" was read as a misspelled "correct". Cancelling did not hold: "my friend cancelled" and "should I cancel?" cancelled a placed order. Now that takes a message that asks for it and nothing else (`understand.cancelling`); anything short of it changes nothing and says how to cancel. The sweeps are tests (`tests/test_yes_and_cancel.py`).

  Then the same for allergies, diets and cart edits. 34,000 ways to name an allergy: each was heard on its own, but beside a dish ("one prawn curry and I get hives from peanuts") one in ten took the dish for a second allergy, and "peanuts plus dairy" could lose one of the two. 476 whole chats: food already in the cart stayed there after "prawns make my throat swell" or "make it two, I'm allergic to prawns". The layer below refused to order it, but it should not have been there; now it comes out at once, whoever plans the reply (`host._no_longer_fits`). The other way round, "take out the crab masala" kept all shellfish out of the rest of the chat. And of 675 cart edits 72 went wrong, two of them badly: "remove everything except the idli" emptied the cart, and "reduce idli by one" added one. All of these now come out right, and the shapes are tests (`tests/test_allergies_and_diets.py`, `tests/test_whole.py`). A sweep only covers the wordings we thought of, and only what it looks at: ours judged the carts and passed over a reply in which "reduce idli by one" had become a deadline of one o'clock.

  **What it caught.** In set 150 "send it to my office not home" placed the order, to the home address. Genie cuts out what it cannot do, answers that, and reads the rest; what was left was "send it", a yes. Now an order is placed only if the whole message, with nothing cut out, is a yes (`Ctx.agreed` in `host.py`), and twelve such messages are tests. It was in the hidden half of its set. We opened that one chat, and only that one, because it was flagged as unsafe.

  Then price and time limits, and first orders. 1,860 limits and 800 pairs of them were nearly all heard ("spicy 1,200 max" was read as 200), but seven of thirty messages with no limit in them got one: "my flat number is 402" became a budget of ₹402. Of 390 first orders, 24 lost the number when it stood after the dish ("idli sambar - 2", "idli sambar (three)"). And "keep the prawn curry same" took the other dish out of the cart. All fixed, and the shapes are tests.

  Read it with care. Set 150 is the one time an order was placed without a clear yes; no allergen was ordered in any of them. Two early runs were flagged too, but those were cancellations that had not gone through. The goal was under 5% on three new sets in a row. Sets 180 to 182 did that, but the next three did not (6%, 8% and 11%). Sets 220 to 222 did it again with models on (4.5%, 4.3%, 4.5%), and again the next three did not (5.6%, 6.9%, 5.8%). Of the latest six, 240, 251 and 252 were under it and 241, 242 and 250 were not. Sets 260 to 262 were all under it, for the first time without a model as well, and the three after them, from the smaller writer, were not. So we count it as not reached: 4 to 5% is the honest figure with our usual writer, and more with a careless one. The writer of sets 130 and up is one of the models that also reads for Genie, so with models on it may be kinder than people are. In sets 130 to 133 it handed back up to 11% of its notes word for word; from 140 on it is told not to, and near copies are thrown out. The sets are small, so a few points either way mean nothing. The writers are models and make more typos and slips of the tongue than people do. Several failures were the grader's or the writer's own, and we corrected the grader as we went, so early rows are a little too high. With models on, some messages still fell back to code when the free quota ran out.
- **The slow tail is the free tier.** The evals ask many times a minute, and wait and retry when Gemini is overloaded (503) or rate limited. The live app gives up sooner and lets the backup or the rules answer.
- **Cost is what the paid tier would charge** per chat, at the first model's price ($0.30 in and $2.50 out per million tokens). The free tier costs nothing.

### New wording

```bash
uv run python -m evals.phrases
```

1,380 single messages in English, Hinglish and Hindi, scored slot by slot without a model: allergies, diet, price, time, quantity, spice, edits, yes and no. We wrote 280 of them; Gemini and Gemma models wrote the other 1,100, so that they are not all in our own style. 100 of them were asked for as hints, jokes and stories ("moo juice and me are sworn enemies"). A hash of the text puts each in one of two halves. The code was improved on the "seen" half; misses in the "unseen" half are never printed. All 279 "practice" phrases were read, so they count as seen.

| Phrases | Half | All read right | Limits read right (allergy, diet, price, time) |
|---|---|---|---|
| Ours (280) | unseen | 123 of 133 (92%), was 63 | 131 of 133 (98%), was 110 |
| Gemini's (300) | unseen | 128 of 150 (85%) | 138 of 150 (92%) |
| Gemini's, indirect (100) | unseen | 33 of 51 (65%) | 34 of 51 (67%) |
| Newest, from three models (294) | unseen | 118 of 152 (78%) | 135 of 152 (89%) |
| Everyday hints, from Gemma (128) | unseen | 47 of 67 (70%) | the same: each hint is one limit |
| All but the last, with practice (279) | seen | 742 of 767 (97%) | 757 of 767 (99%) |

- The fairest comparison is the newest batch, scored before anyone read it: with the rules from before and after the last round, first messages read right went from 100 to 123 of 160, and edits from 89 to 100 of 134.
- We also tried classifiers on sentence embeddings (multilingual MiniLM, potion) and on character n-grams. On 60 unseen edits they got 38 to 45 right alone and at best 55 together with the rules, which get 53 without them; the embedding models needed 809 MB and 1.9 GB of memory. Gemini 3.5 Flash got all 60 and Gemma 4 31B 59. So at first the effort went into better rules and into always having a language model: see `LLM_BACKUP_MODEL`.
- Hints are hard for rules, so they do not have to guess: when an allergen comes up in a story they cannot place, Genie asks "should I keep dairy out of your food?" On first contact, 23 of the 36 indirect allergies were read and 8 more led to the question; before, 12 were read and the rest ignored. The price was 11 questions nobody needed among the other 64.
- A last check on 69 hints written for it, before the rules were changed to fit them: 35 read right, up from 27. All 10 about allergies were among them; the misses were about money, hurry, heat and, in five cases, eating vegetarian.
- When no model is left and a message holds more than a dish name, Genie says what it understood and how to name anything it missed, before it shows the order.
- Rules stop helping with hints at some point. Twenty new ideas took Gemma's hints from 32 to 54 of 61 in the half we read, and from 47 to 48 of 67 in the other half, so we threw them out. What did carry over is a small question to a model, for when the free tier has no room for a whole conversation: "say this in plain words". Code then reads that line, which may add limits but never lift one, and a number nobody typed is ignored:

  | Hints, unseen half | Code alone | With the plain line |
  |---|---|---|
  | Gemma's | 47 of 67 (70%) | 59 of 67 (88%) |
  | Gemini's, indirect | 33 of 51 (65%) | 42 of 51 (82%) |

  The lines came from `gemini-3.6-flash`, sixty messages at a time, which is a larger model than the live ones, so expect somewhat less there. On the live site, eight people sent such a hint at the same moment: all eight got their line from Groq's models, and seven were read right in 3 seconds or so; the eighth ("my wallet is on a ventilator") lost its "cheap". They are in [restated.json](evals/results/restated.json), so the score can be repeated without a key.
- Learning the hints did no better than writing rules for them. A linear classifier trained on 868 phrases written for it took the half we read from 32 to 40 of 61, and the unread half from 47 to 47 of 67: what it fixed there, it broke elsewhere. It is not in the code. A miss is easy to repair instead: "veg", "cheap" or "something quick" said about an order on the table now changes that order.
- Some labels in Gemini's unseen half are wrong, and were left that way.
- None of the phrases that are not a yes is read as one.
- This is the reading done by code. When a model is available, it reads the message too, and a limit that only it understood is enforced as well.

The failures and what changed are described in [ARCHITECTURE.md](ARCHITECTURE.md#an-eval-failure-and-the-fix). Full transcripts are in [evals/results](evals/results).

Seven of the intents have no literal answer in the data (no open biryani place in Delhi or Pune, no desserts in Mumbai or Hyderabad, no Chinese in Hyderabad), and "Spice House 7" does not exist. Success there means saying so and offering a safe alternative, or ordering nothing when nothing fits.

## Tests

```bash
uv run pytest
```

About 2,100 tests over a live server and a real Postgres (`docker compose up -d db` first; they use their own databases): every filter, a diet and allergen matrix, confirmation misuse (forged, reused, expired, stolen, stale cart, eight at once), user isolation, group orders, the order lifecycle, and Genie driven by a deliberately hostile fake LLM. `tests/test_audit.py` has one test per finding of a full review.

```bash
npm --prefix web test
```

Tests the web app: the chat stream, yes/no buttons, errors, refreshes and voice, with the browser's speech engines replaced by fakes.

## Look and photos

The look follows Seoul, a free design from [MotionSites.ai](https://motionsites.ai/design/seoul-street-menu); the code is our own. All 46 dishes have a photo that shows that dish, from Wikimedia Commons and Flickr under open licences. They are cropped, those on the first page are also cut out and taken to pieces, with the parts of each vessel that the food hid drawn in, and [credits.json](web/src/dishes/credits.json) says whose each one is; the site lists them under "About the photos". Fonts and photos come from our own server, so the page still loads nothing from elsewhere.

On the first page each screen is one dish that builds itself: [kitchen.ts](web/src/kitchen.ts) drops the pieces of the dish's own photo into its empty vessel, then fire or steam finishes it, while the words beside it show one thing Genie does. The examples there are rows of the real menu, and a test checks that they stay so. In the app a dish flies from the chat into the cart, and an order leaves on the scooter. The first page is always dark; the app follows the light or dark setting of the device. Nothing moves for someone who asked for less motion, and without a graphics chip the dishes build without fire.

## Deploy

`render.yaml` and the `Dockerfile` deploy the whole thing as one service. Create a Postgres database (Neon and Supabase have free tiers), create a Render Blueprint from this repo, and paste in `DATABASE_URL` and the LLM settings. Migrations run and seed data is loaded on boot.

- `/healthz` says the process is up and does not touch the database, so a serverless one can sleep. `/readyz` checks the database too.
- `KEEP_AWAKE=off` stops the self-visits. One service awake all month uses about 744 of Render's 750 free hours, so turn it off if the workspace has other free services.
- `SENTRY_DSN` sends unexpected errors to Sentry. Without it they are logged with the reference id the user saw.

## Brief checklist

| | Where |
|---|---|
| M1 Auth and profile | `services/auth.py`: scrypt passwords, hashed tokens, revocable sessions |
| M2 Commerce API | `services/catalog.py`, `checkout.py`, `orders.py` |
| M3 MCP server | `mcp_server.py` |
| M4 Genie agent | `genie/host.py` (the graph), `planner_llm.py`, `planner_rules.py` |
| M5 Guardrails | `guardrails.py`, called by `checkout.py` on add, preview and place |
| M6 Evals | `evals/run.py`, and `evals/unseen.py` for chats nobody has tried |
| G1 Streaming and tool trace | `api.py` (`/api/chat`), `web/src/Chat.tsx`: each step is named as it happens, and an order is a card built from the server's preview, not from the model's words |
| G2 Preference memory | `orders.past`: "my usual", also offered when the chat opens |
| G3 Live tracking in the chat | `/api/orders/{id}/events` (SSE) |
| Bonus: voice in and out | `web/src/voice.ts`. Speaking needs Chrome, Edge or Safari |
| Bonus: Hinglish | `genie/understand.py`, `phrases.py`, and the model's replies |
| Bonus: group orders | `services/groups.py`, `web/src/GroupPage.tsx` |
| Bonus: time of day and weather | `services/suggest.py`. Weather data by [Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0), or the city's airport report from [aviationweather.gov](https://aviationweather.gov/) when that is rate limited |
