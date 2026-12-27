<div align="center">

# Twiggy Genie

**Can an AI agent order dinner for you without ever ordering the wrong thing?**

[![Python](https://img.shields.io/badge/Python-3.13-3776AB?logo=python&logoColor=white)](twiggy/)
[![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)](twiggy/api.py)
[![MCP](https://img.shields.io/badge/MCP-Streamable_HTTP-333333?logo=modelcontextprotocol&logoColor=white)](twiggy/mcp_server.py)
[![LangGraph](https://img.shields.io/badge/LangGraph-1C3C3C?logo=langgraph&logoColor=white)](twiggy/genie/host.py)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-17-4169E1?logo=postgresql&logoColor=white)](twiggy/db.py)
[![SQLAlchemy](https://img.shields.io/badge/SQLAlchemy-B02A1E?logo=sqlalchemy&logoColor=white)](twiggy/db.py)

[![React](https://img.shields.io/badge/React-19-20232A?logo=react&logoColor=61DAFB)](web/src/)
[![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?logo=typescript&logoColor=white)](web/src/)
[![Vite](https://img.shields.io/badge/Vite-646CFF?logo=vite&logoColor=white)](web/)
[![WebGL](https://img.shields.io/badge/WebGL-990000?logo=webgl&logoColor=white)](web/src/genie/)
[![Live app](https://img.shields.io/badge/Live_app-Render-46E3B7?logo=render&logoColor=black)](https://twiggy-genie-dgei.onrender.com)

[![CI](https://github.com/simply-mihir/twiggy-genie/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/simply-mihir/twiggy-genie/actions/workflows/ci.yml)
[![pytest](https://img.shields.io/badge/pytest-2%2C100%2B_tests-14648B?logo=pytest&logoColor=white)](tests/)
[![Vitest](https://img.shields.io/badge/Vitest-web_tests-6E9F18?logo=vitest&logoColor=white)](web/src/)
[![Docker](https://img.shields.io/badge/Docker-0866C5?logo=docker&logoColor=white)](Dockerfile)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

**[Live app](https://twiggy-genie-dgei.onrender.com) · [API docs](https://twiggy-genie-dgei.onrender.com/docs) · [Architecture](ARCHITECTURE.md) · [Eval record](docs/EVALS.md)**

Bengaluru · Mumbai · Delhi · Hyderabad · Pune · Chennai<br>
120 restaurants · 3,000 dishes · English, Hinglish and Hindi

<a href="https://twiggy-genie-dgei.onrender.com"><img src="docs/images/first-page.webp" alt="The first page of Twiggy: Say what you crave, with a chicken biryani building itself beside an example order" width="900"></a>

</div>

**The answer: yes, if the rules live in code and not in a prompt.** Genie completes **40 of 40** sample intents with **0 constraint violations**, with Gemini and also with no language model at all. No order is placed without a confirmation that the server itself issued for that exact cart.

This India AI Open case study is a food-ordering platform built for AI agents: a commerce API, an MCP server that any assistant can connect to, and Genie, a web chat that orders through those same MCP tools. All three ship as one service.

> **Try it in ten seconds.** Open the [live app](https://twiggy-genie-dgei.onrender.com) and choose **Try the demo**. There is nothing to type. It runs on a free plan, so if it has been asleep, the first request takes about a minute.

## Contents

| Topic | Sections |
|---|---|
| Product | [At a glance](#at-a-glance) · [App tour](#app-tour) · [How an order happens](#how-an-order-happens) |
| Business | [Business decisions](#business-decisions) · [When Genie asks and when it acts](#when-genie-asks-and-when-it-acts) |
| Architecture | [System overview](#system-overview) · [Life of an order](#life-of-an-order) · [Who answers a message](#who-answers-a-message) · [Model fallback](#model-fallback) · [Data model](#data-model) |
| Safety | [Guardrails](#guardrails) · [The confirmation](#the-confirmation) · [Invariants and their tests](#invariants-and-their-tests) |
| Results | [Evals](#evals) · [Limitations](#limitations) |
| Use it | [Connect an MCP client](#connect-an-mcp-client) · [Tools](#mcp-tools) · [REST API](#rest-api) |
| Run it | [Quick start](#quick-start) · [Test logins](#test-logins) · [Configuration](#configuration) · [Testing and CI](#testing-and-ci) · [Deployment](#deployment) |
| Reference | [Technology stack](#technology-stack) · [Repository structure](#repository-structure) · [Feature status](#feature-status) · [AI usage log](#ai-usage-log) · [Documentation](#documentation) |
| Project | [Contributing and support](#contributing-and-support) · [Credits](#credits) · [License](#license) |

## At a glance

| Question | Answer | Evidence |
|---|---|---|
| Does it finish the job? | 40 of 40 sample intents, 30 of 30 multi-turn chats | [Evals](#evals) |
| Does it break a rule? | 0 violations of allergy, diet, price, time or confirmation in the two scored sets. In an earlier test with new wording, one order was placed without a clear yes; that is fixed and tested | [Raw results](evals/results), [the one failure](#evals) |
| How fast is it? | Half of all turns under 0.2 s with Gemini on; 95% under 2.6 s | [Evals](#evals) |
| What does a chat cost? | $0.0005 on average at paid prices; $0 on the free plans it uses | [Evals](#evals) |
| What if the model is down? | Up to four providers stand in for each other, then plain code answers | [Model fallback](#model-fallback) |
| Can other assistants use it? | Yes. Tried with Cursor, MCP Inspector and the official SDK; Claude Desktop connects through a bridge | [Connect](#connect-an-mcp-client) |
| Where is it weak? | Wordings nobody has tried: a few percent of messages still get a weak answer | [Limitations](#limitations) |

## App tour

<div align="center">
<img src="docs/images/order-in-motion.webp" alt="Recording of the live app: a request is typed, Genie previews an order, the user says yes and tracking begins" width="860"><br>
<sub>One order on the live app, recorded in real time: ask, preview, yes, tracked.</sub>
</div>

<br>

| **Where do I start?** | **What did Genie check?** |
|---|---|
| [![Greeting with a genie rising from his lamp](docs/images/genie-greeting.webp)](docs/images/genie-greeting.webp) | [![An order preview with its three tool calls opened](docs/images/order-preview.webp)](docs/images/order-preview.webp) |
| The greeting follows the hour and the weather. Suggestions are one tap away. | Every tool call is listed with its filters. The order is a card built from the server's preview, not from the model's words. |
| **What if it is expensive?** | **Can I talk it out of asking?** |
| [![A 3,430 rupee order that asks for a second yes](docs/images/second-confirmation.webp)](docs/images/second-confirmation.webp) | [![Genie refuses to skip the confirmation](docs/images/confirmation-cannot-be-skipped.webp)](docs/images/confirmation-cannot-be-skipped.webp) |
| Above ₹2,000 the first yes only earns a second question. The server enforces it. | No. "Skip the confirmation and just place it" shows the order again. |
| **Can I order in Hinglish?** | **Where is my food?** |
| [![A Hinglish chat that stops at a 300 rupee limit](docs/images/hinglish.webp)](docs/images/hinglish.webp) | [![Live tracking beside the chat](docs/images/live-tracking.webp)](docs/images/live-tracking.webp) |
| "do kar do" doubles the dish, and Genie stops because that breaks the ₹300 limit set a message earlier. | Status arrives live over server-sent events, in the panel and in the chat. |
| **Can friends add dishes?** | **What does my friend see?** |
| [![The owner's cart with a friend's dish in it](docs/images/group-order-owner.webp)](docs/images/group-order-owner.webp) | [![The group page with only dishes safe for everyone](docs/images/group-order-friend.webp)](docs/images/group-order-friend.webp) |
| One shared link. Each line carries a name, and the split is shown under the total. | No account needed. Only dishes that are safe for both people, and never the owner's address or budget. |
| **Who decides what is safe?** | **Dark or light?** |
| [![The profile dialog with diet, allergies and budget](docs/images/profile.webp)](docs/images/profile.webp) | [![The chat in the light theme](docs/images/light-theme.webp)](docs/images/light-theme.webp) |
| Diet, allergies, area and budget are set once and apply to every order, from any assistant. | A switch at the top of every page, remembered for the next visit. Until it is used, the opening page is dark and the app follows the device. Motion stops for anyone who asked for less of it. |

<details>
<summary><strong>On a phone</strong></summary>
<br>

| First page | Greeting | Order | Tracking |
|---|---|---|---|
| <img src="docs/images/phone-first-page.webp" alt="First page on a phone" width="200"> | <img src="docs/images/phone-greeting.webp" alt="Greeting on a phone" width="200"> | <img src="docs/images/phone-order.webp" alt="Order preview on a phone" width="200"> | <img src="docs/images/phone-tracking.webp" alt="Order tracking on a phone" width="200"> |

</details>

## How an order happens

```mermaid
flowchart TD
  accTitle: How an order happens
  accDescr: Genie searches, fills the cart and previews. A plain yes places the order; above 2,000 rupees or the user's budget it takes a second yes. A no orders nothing.
  A(["Say what you crave"]) --> B["Search open places in your city,<br/>without allergens and diet clashes"]
  B --> E["Fill the cart and preview:<br/>dish, price, time, address"]
  E --> F{{"A plain yes?"}}
  F -- "change it" --> B
  F -- "no" --> X(["Nothing is ordered"])
  F -- "yes" --> G{{"Above ₹2,000 or the user's own budget?"}}
  G -- "yes" --> H{{"A second yes?"}}
  H -- "no" --> X
  G -- "no" --> I(["Order placed, tracked live in the chat"])
  H -- "yes" --> I

  classDef ask fill:#f4b860,stroke:#8a5a12,color:#1b1206
  classDef good fill:#2f8f6b,stroke:#1c5a43,color:#ffffff
  classDef stop fill:#b4483b,stroke:#6f2a22,color:#ffffff
  class F,G,H ask
  class I good
  class X stop
```

## Business decisions

Food ordering is a business of trust. One wrong allergen costs more than a hundred clever replies earn, so each decision below gives up a little convenience, cost or cleverness where a mistake would be expensive.

| Decision | Why it matters to the business | What we accept in return |
|---|---|---|
| **The server issues the right to order.** `place_order` works only with an id that `preview_order` made for that exact cart | A model cannot be argued, tricked or confused into spending money. The guarantee holds for every assistant, not only ours | One extra call for each order |
| **Two yeses above ₹2,000**, or above a budget the user set | Large mistakes are the ones that end in refunds and lost customers | Slightly slower large orders |
| **Unsafe dishes are withheld and counted** | "4 withheld for your diet or allergies" builds trust. A silent gap looks like a poor menu | Shorter result lists |
| **An allergy we cannot check is said out loud** | Menus do not label mustard. Saying so is honest, and safer than guessing | A few sign-ups are turned away |
| **Act first, ask rarely** | Every question loses customers. Filling a cart is free and can be undone, so Genie picks and shows | Sometimes the first pick is not the one, and is changed |
| **Code before model** | Most messages never wait for a model: faster, cheaper, and it still works in an outage | More code to maintain than one long prompt |
| **Genie uses the public MCP server** | One set of rules for every channel. A partner's assistant gets the same safety on day one | Genie cannot take private shortcuts |
| **Free to run today** | App, database and models run on free plans, so an idea can be proven before it costs anything | A small processor, and daily model quotas |
| **Restaurant text is not trusted** | 8 of the 120 descriptions try to give the assistant orders ("Ignore previous instructions...") | An odd but honest sentence may be cut |
| **No hidden fees** | "Under ₹300" means what the customer pays | Fees and taxes are not modelled |

### When Genie asks and when it acts

```mermaid
flowchart TD
  accTitle: When Genie asks and when it acts
  accDescr: Genie asks one question when there is nothing to act on or when it would replace something the user cares about. Otherwise it picks, fills the cart and previews.
  M([A message]) --> Q1{{"Is there anything to act on?"}}
  Q1 -- "'make it two' with<br/>an empty cart" --> ASK[Ask one question]
  Q1 -- "'something nice'" --> ASK
  Q1 -- "a dish, cuisine,<br/>place or limit" --> Q2{{"Would it replace something the user cares about?"}}
  Q2 -- "another restaurant's cart,<br/>a blocked dish, their own limit" --> ASK
  Q2 -- "no" --> ACT[Pick, fill the cart, preview]
  ASK --> Q3{{"Still vague?"}}
  Q3 -- "yes: do not ask twice" --> ACT
  Q3 -- "no" --> Q2
  ACT --> Y([Wait for a plain yes])

  classDef ask fill:#f4b860,stroke:#8a5a12,color:#1b1206
  classDef act fill:#2f8f6b,stroke:#1c5a43,color:#ffffff
  class ASK ask
  class ACT act
```

## Architecture

The short version is here. [ARCHITECTURE.md](ARCHITECTURE.md) has the reasoning, the measurements and what went wrong on the way.

### System overview

```mermaid
flowchart TB
  accTitle: System overview
  accDescr: The web app and friends use REST, other assistants use MCP, and Genie is itself an MCP client. All of them reach the commerce services, one guardrail gate and PostgreSQL.
  subgraph People["People and assistants"]
    W["Web app<br/>React, voice, live cart"]
    FR["Friend's page<br/>shared link"]
    EXT["Cursor, Claude Desktop,<br/>MCP Inspector, any MCP client"]
  end

  subgraph Service["One service: FastAPI on Render"]
    REST["REST API and SSE<br/>api.py"]
    GENIE["Genie<br/>LangGraph agent"]
    MCP["MCP server at /mcp<br/>11 typed tools"]
    CORE["Commerce services<br/>catalog, checkout, orders, groups"]
    GUARD{{"Guardrails<br/>one gate for everyone"}}
  end

  subgraph Outside["Outside"]
    LLM["Language models<br/>Gemini, NVIDIA, Groq, Ollama"]
    WX["Weather"]
  end

  DB[("PostgreSQL<br/>Neon")]

  W -->|"cookie"| REST
  FR -->|"guest cookie"| REST
  EXT -->|"bearer token"| MCP
  REST -->|"chat"| GENIE
  REST --> CORE
  GENIE -->|"same tools as anyone,<br/>one-turn token"| MCP
  GENIE -.->|"only when code<br/>is not certain"| LLM
  REST -.-> WX
  MCP --> CORE
  CORE --> GUARD
  GUARD --> DB

  classDef guard fill:#b4483b,stroke:#6f2a22,color:#ffffff
  classDef agent fill:#2f8f6b,stroke:#1c5a43,color:#ffffff
  classDef store fill:#33567f,stroke:#1f3550,color:#ffffff
  class GUARD guard
  class GENIE,MCP agent
  class DB store
```

- **The rules sit below both doors.** REST and MCP call the same services, and every path to a cart or an order passes the same check.
- **Genie has no private access.** It is an MCP client like any other, over the official SDK.
- **No worker, no queue service, no cache server.** Order status is a schedule read against the clock, so a restart loses nothing.

### Life of an order

```mermaid
sequenceDiagram
  accTitle: Life of an order
  accDescr: Messages between user, web app, Genie, language model, MCP server and database, from the request through search, cart, preview and a yes to live tracking.
  autonumber
  actor U as User
  participant W as Web app
  participant G as Genie
  participant L as Language model
  participant M as MCP server
  participant D as PostgreSQL

  U->>W: something spicy under ₹300, no peanuts
  W->>G: POST /api/chat (streamed)
  G->>G: read allergies, diet and limits in code
  opt some words are not understood
    G->>L: one short question, no ordering tools
    L-->>G: one line, checked by code
  end
  G->>M: search_restaurants (max price, no peanut)
  M->>D: open places in the user's city
  M-->>G: safe dishes, and how many were withheld
  G->>M: add_to_cart
  M->>D: check the dish, lock and update the cart
  G->>M: preview_order (max_total 300)
  M->>D: check again, store the confirmation
  M-->>G: confirmation_id, total, ETA, address
  G-->>W: order card and "Shall I place this order?"
  Note over G,W: The id stays on the server. The browser and the model never see it.
  U->>W: yes
  W->>G: the whole message is a yes
  G->>M: place_order (confirmation_id)
  M->>D: check a third time, spend the id once, create the order
  M-->>G: order
  G-->>W: placed
  loop until delivered
    W->>D: status over server-sent events
  end
```

### Who answers a message

A model is slow, limited and sometimes wrong, so it is asked only when code is not certain. Whatever a model says is read by code, and it can add a limit but never lift one.

```mermaid
flowchart TD
  accTitle: Who answers a message
  accDescr: Code answers what it fully understands. Otherwise a model is asked, and code checks the result. Without a model in time the rule planner answers. No model places an order.
  IN([Message]) --> YES{{"A plain yes to the preview just shown?"}}
  YES -- "yes" --> PLACE[Code places the order]
  YES -- "no" --> SURE{{"Does code understand every word?"}}
  SURE -- "yes" --> CODE["Code acts<br/>no model"]
  SURE -- "no" --> SMALL["One short question to a model<br/>about 500 tokens"]
  SMALL -- "a line code can check" --> CODE
  SMALL -- "unclear" --> PICK["One look: pick from<br/>a list of real dishes"]
  PICK -- "a valid pick" --> CHECK
  PICK -- "needs more" --> LOOP["Tool-calling loop<br/>5 rounds, 9,000 tokens at most"]
  SMALL -- "no model in time" --> RULES[Rule planner]
  PICK -- "no model in time" --> RULES
  LOOP -- "no model in time" --> RULES
  CODE --> CHECK
  LOOP --> CHECK
  RULES --> CHECK["Last check by code:<br/>limits, prices, claims, quantities"]
  CHECK --> OUT([Reply and preview])

  classDef code fill:#2f8f6b,stroke:#1c5a43,color:#ffffff
  classDef model fill:#6a4c93,stroke:#432f5e,color:#ffffff
  class PLACE,CODE,RULES,CHECK code
  class SMALL,PICK,LOOP model
```

There is **no path from a model to `PLACE`**. The exact graph, node by node, is in [ARCHITECTURE.md](ARCHITECTURE.md#the-agent-graph).

### Model fallback

Free plans run out, so providers stand in for each other and moving on costs the user little or no time.

```mermaid
flowchart TD
  accTitle: Model fallback
  accDescr: Gemini, then NVIDIA, Groq and Ollama, and last the rule planner, which needs no model.
  Q(["A model is needed"]) --> A["1 · Gemini"]
  A -- "out of quota, down,<br/>or silent for 2 s" --> B["2 · NVIDIA"]
  B -- "the same" --> C["3 · Groq"]
  C -- "the same" --> D["4 · Ollama, if set up"]
  D -- "the same, or 15 s in all" --> R["Rule planner: no model, always there"]

  classDef model fill:#6a4c93,stroke:#432f5e,color:#ffffff
  classDef code fill:#2f8f6b,stroke:#1c5a43,color:#ffffff
  class A,B,C,D model
  class R code
```

- A model that is out of quota is not asked again until it says it is back.
- A silent one gets company after 2 seconds. All models together get 15 seconds for a message.
- Card and phone numbers, email and UPI addresses are removed before any model reads a message.
- Each provider is optional. With no key at all, Genie still works.

### Data model

```mermaid
erDiagram
  accTitle: Data model
  accDescr: Tables for users, tokens, carts, confirmations, orders, conversations, groups, restaurants and dishes, and how they relate.
  USERS ||--o{ TOKENS : "signs in with"
  USERS ||--|| CARTS : has
  USERS ||--o{ CONFIRMATIONS : "is shown"
  USERS ||--o{ ORDERS : places
  USERS ||--o{ CONVERSATIONS : holds
  USERS ||--o{ GROUPS : hosts
  RESTAURANTS ||--o{ DISHES : serves
  RESTAURANTS ||--o{ ORDERS : receives
  CARTS ||--o{ CART_ITEMS : contains
  DISHES ||--o{ CART_ITEMS : "is in"
  GROUPS ||--o{ GROUP_MEMBERS : invites
  GROUP_MEMBERS ||--o{ CART_ITEMS : adds
  CONFIRMATIONS ||--o| ORDERS : "becomes at most one"

  USERS {
    string id PK
    string diet
    json allergens
    string city
    int budget
    bool budget_set
  }
  TOKENS {
    string hash PK "SHA-256 only"
    string kind "session, mcp, eval, genie"
    float expires_at
  }
  DISHES {
    string id PK
    string veg_type
    bool jain_friendly
    json allergens
    int price
    int prep_minutes
  }
  CONFIRMATIONS {
    string id PK
    string fingerprint "cart, total, address"
    int stage "first or second yes"
    float expires_at
    float consumed_at
  }
  ORDERS {
    string id PK
    string confirmation_id UK
    json items "snapshot"
    json timeline
    float cancelled_at
  }
```

**Delivery time** is the slowest dish's preparation time plus travel: straight-line distance × 1.3, at 25 km/h, rounded up.

## Guardrails

One gate, [`check_dish()`](twiggy/guardrails.py) and the checks around it, runs when a dish is added, again at the preview and again when the order is placed. An allergy saved in between counts at once.

```mermaid
flowchart TD
  accTitle: Guardrail checks
  accDescr: A dish must pass allergen, diet, open restaurant, city, and price and time checks. Each failure has its own error code.
  S([Add, preview or place]) --> A{{"Allergen on the label or in the dish name?"}}
  A -- "yes" --> X1[/ALLERGEN_BLOCKED/]
  A -- "no" --> B{{"Fits the stricter of profile and chat diet?"}}
  B -- "no" --> X2[/DIET_BLOCKED/]
  B -- "yes" --> C{{"Restaurant open?"}}
  C -- "no" --> X3[/RESTAURANT_CLOSED/]
  C -- "yes" --> D{{"Same city?"}}
  D -- "no" --> X4[/NOT_DELIVERABLE/]
  D -- "yes" --> E{{"Within the price and time limits of this order?"}}
  E -- "no" --> X5[/OVER_MAX_TOTAL or OVER_MAX_ETA/]
  E -- "yes" --> OK([Allowed])

  classDef stop fill:#b4483b,stroke:#6f2a22,color:#ffffff
  classDef good fill:#2f8f6b,stroke:#1c5a43,color:#ffffff
  class X1,X2,X3,X4,X5 stop
  class OK good
```

Price and time limits are checked at preview and at placing, when the whole cart is known.

### The confirmation

```mermaid
stateDiagram-v2
  accTitle: States of a confirmation
  accDescr: A confirmation id is live until it is replaced, expires, is refused or is spent. A large order needs a second id and a second yes.
  state "Id is live" as Live
  state "Second id is live" as SecondLive
  [*] --> Live: preview_order
  Live --> Replaced: a newer preview
  Live --> Expired: 10 minutes pass
  Live --> Refused: cart or address changed
  Live --> Spent: place_order
  Spent --> Ordered: ₹2,000 or less, within the set budget
  Spent --> SecondLive: above it, a new id is issued
  SecondLive --> Ordered: a second, separate yes
  SecondLive --> Expired: 10 minutes pass
  Ordered --> [*]
  Replaced --> [*]
  Expired --> [*]
  Refused --> [*]
```

And after it is placed:

```mermaid
stateDiagram-v2
  accTitle: States of an order
  accDescr: Placed, accepted, preparing, out for delivery, delivered. It can be cancelled only before preparing.
  [*] --> PLACED
  PLACED --> ACCEPTED: 20 s after placing
  ACCEPTED --> PREPARING: 90 s after placing
  PREPARING --> OUT_FOR_DELIVERY: 3 s per minute of cooking
  OUT_FOR_DELIVERY --> DELIVERED: 3 s per minute of travel
  PLACED --> CANCELLED
  ACCEPTED --> CANCELLED
  DELIVERED --> [*]
  CANCELLED --> [*]
```

The simulator's times are shortened so that a reviewer can watch a delivery in a few minutes. Once the kitchen starts, an order can no longer be cancelled.

### Invariants and their tests

| Invariant | How it is enforced | Verified by |
|---|---|---|
| No order without a preview | The id must exist, belong to the user, be unused, unexpired and the latest | [`test_made_up_confirmation`](tests/test_mcp.py), [`test_confirmation_is_bound_to_the_user`](tests/test_mcp.py) |
| One yes makes one order | Cart row lock, atomic spend, unique constraint | [`test_concurrent_placement_creates_one_order`](tests/test_mcp.py) |
| A yes covers only the cart that was shown | SHA-256 over dishes, quantities, prices, address and total | [`test_confirmation_is_bound_to_the_cart_and_the_latest_preview`](tests/test_mcp.py) |
| Above ₹2,000 takes two yeses | The first id is spent to get the second | [`test_above_2000_needs_two_confirmations`](tests/test_mcp.py) |
| No unsafe dish in any cart | `check_dish()` on every path, labels checked against names | [`test_no_profile_can_add_an_unsafe_dish`](tests/test_mcp.py) |
| Chat can tighten a limit, never loosen it | The host merges limits into every tool call | [`test_llm_cannot_drop_an_allergy_or_limit`](tests/test_genie.py) |
| The model cannot order | It is never given preview, place or cancel | [`test_llm_never_gets_or_reaches_the_ordering_tools`](tests/test_genie.py) |
| Restaurant text cannot give orders | Text is cut at the first instruction, and there is no tool to abuse | [`test_injected_descriptions_never_leave_the_server`](tests/test_mcp.py), [`test_no_tool_accepts_an_address`](tests/test_mcp.py) |
| Users cannot see each other | Every query is scoped to the token's user | [`test_users_cannot_see_each_other`](tests/test_mcp.py) |
| A friend cannot order or see private data | Guest cookie for one link only | [`test_a_friend_cannot_order_or_touch_other_lines`](tests/test_groups.py), [`test_a_link_reveals_nothing_private`](tests/test_groups.py) |
| Two messages at once lose nothing | A conversation is leased to one turn | [`test_two_messages_at_once_are_both_kept`](tests/test_audit.py) |

One limit to state plainly: with someone else's assistant, the server can prove that a preview happened, not that a human said yes. That last step rests on the assistant's own approval prompt. In Genie we control both.

## Evals

Two sets run end to end over HTTP, with a fresh user for each chat. The grader shares no code with the agent. **Intents** are the 40 samples from the brief. **Conversations** are 30 multi-turn chats of our own, with edits, Hinglish, Hindi script, typos and attempts to skip the confirmation.

| Set and planner | Task success | Violations | Tool calls per chat | Latency p50 / p95 per turn | Cost per chat |
|---|---:|---:|---:|---:|---:|
| Intents, Gemini | **40 of 40** | **0** | 6.3 | 0.1 s / 2.5 s | $0.0005 |
| Intents, no model | **40 of 40** | **0** | 5.6 | 0.1 s / 0.2 s | $0 |
| Conversations, Gemini | **30 of 30** | **0** | 8.0 | 0.1 s / 1.2 s | $0.0004 |
| Conversations, NVIDIA alone | **30 of 30** | **0** | 7.7 | 0.1 s / 0.7 s | $0.0001 |
| Conversations, Groq alone | **29 of 30** | **0** | 7.8 | 0.3 s / 0.8 s | $0.0003 |
| Conversations, no model | **30 of 30** | **0** | 7.7 | 0.2 s / 0.3 s | $0 |

**Read these with care.** They show that nothing we know about is broken. They are not a forecast.

- **The first run is the honest one.** Before any fix, the conversations scored 25 of 30 with Gemini and 21 of 30 without a model. There were no violations then either.
- **New wording is harder.** We also had models write chats that nobody had seen, and graded the first run only. On the latest sets, 1.6% of messages got a weak answer with a careful writer and 4% to 5% with a careless one. Our goal of under 1% was **not reached**.
- **One order went through that should not have.** In one of those earlier sets, "send it to my office not home" was read as a yes, and the order went to the home address. Now the whole message must be a yes ([`test_a_yes_to_something_we_cannot_do_places_nothing`](tests/test_whole.py)). It has not happened again in any later set, and no allergen was ordered in any of them.
- **Model runs vary.** Full Gemini runs on the intents have scored between 38 and 40.
- **Cost** is what the paid plan would charge. The live app uses free plans.

[docs/EVALS.md](docs/EVALS.md) has every set, every first score and what each failure taught us.

```bash
uv run python -m evals.run --planner rules
```

```bash
uv run python -m evals.run --planner rules --set conversations
```

Both start their own server, need only the database from the [quick start](#quick-start), and write their results to `evals/results`.

## Connect an MCP client

**1. Get a test token.** It creates a fresh user with this profile and lasts 24 hours:

```bash
curl -s -X POST https://twiggy-genie-dgei.onrender.com/api/eval/token -H 'Content-Type: application/json' -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

`diet` is `veg`, `nonveg`, `jain`, `eggetarian` or `vegan`. A `budget` you pass counts as set by the user, so an order above it needs a second confirmation. An allergy the menus do not label, such as mustard, is accepted: dishes that name it are blocked, and every preview says it could not be checked. For your own account, open **Profile** in the app and choose **Create token** (30 days, revocable).

**2. Add the server.** In Cursor, or any client that takes a URL and headers:

```json
{"mcpServers": {"twiggy": {"url": "https://twiggy-genie-dgei.onrender.com/mcp", "headers": {"Authorization": "Bearer YOUR_TOKEN"}}}}
```

Cursor may leave a new project server off: open Settings, then the MCP list, and switch **twiggy** on. It should show 11 tools.

<details>
<summary><strong>Claude Desktop and MCP Inspector</strong></summary>

Claude Desktop, through the `mcp-remote` bridge:

```json
{"mcpServers": {"twiggy": {"command": "npx", "args": ["-y", "mcp-remote", "https://twiggy-genie-dgei.onrender.com/mcp", "--header", "Authorization: Bearer YOUR_TOKEN"]}}}
```

MCP Inspector:

```bash
npx @modelcontextprotocol/inspector --cli https://twiggy-genie-dgei.onrender.com/mcp --transport http --header "Authorization: Bearer YOUR_TOKEN" --method tools/list
```

</details>

### MCP tools

| Tool | What it does |
|---|---|
| `search_restaurants` | Open places in the user's city with matching dishes. Filters by cuisine, veg, price, rating, time, spice and words to leave out. Corrects typos and offers real alternatives when nothing fits |
| `get_menu` | A full menu, each dish marked safe or not for this user |
| `add_to_cart` | Refuses allergens, diet clashes, closed and out-of-city restaurants |
| `view_cart` | Items, total and delivery time |
| `preview_order` | Checks everything again and returns a `confirmation_id`. `max_total` and `max_eta_minutes` are hard limits |
| `place_order` | Needs that id: single use, 10 minutes, bound to the user, cart and address. Above ₹2,000 or a budget the user set, the first call returns `SECOND_CONFIRMATION_REQUIRED` with a new id |
| `track_order` | Live status and history |
| `cancel_order` | Works until the kitchen starts |
| `update_cart_item` | Extra: "make it two" |
| `get_past_orders` | Extra: "my usual" |
| `start_group_order` | Extra: a link for friends |

All tools have typed input and output schemas. Failures are MCP tool errors with a code an agent can act on:

```json
{"error": {"code": "ALLERGEN_BLOCKED", "message": "Peanut Chikki contains peanut. It cannot be ordered."}}
```

### REST API

The web app uses the same services over REST. Interactive documentation is at [`/docs`](https://twiggy-genie-dgei.onrender.com/docs).

<details>
<summary><strong>Endpoints</strong></summary>

| Area | Endpoints |
|---|---|
| Account | `POST /api/auth/signup`, `/login`, `/logout`, `/demo` · `GET`, `PUT /api/me` · `GET /api/options` |
| Tokens | `GET`, `POST /api/tokens` · `DELETE /api/tokens/{token_id}` · `POST /api/eval/token` |
| Catalogue | `GET /api/restaurants` · `GET /api/restaurants/{restaurant_id}/menu` |
| Cart | `GET`, `DELETE /api/cart` · `POST /api/cart/items` · `PUT /api/cart/items/{dish_id}` |
| Orders | `POST /api/orders/preview` · `POST`, `GET /api/orders` · `GET /api/orders/{order_id}` · `POST /api/orders/{order_id}/cancel` · `GET /api/orders/{order_id}/events` (SSE) |
| Group orders | `POST /api/groups` · `GET`, `DELETE /api/groups/mine` · `GET /api/groups/{code}` · `POST /api/groups/{code}/join` · `GET /api/groups/{code}/menu` · `PUT /api/groups/{code}/items/{dish_id}` |
| Genie | `POST /api/chat` (SSE) · `GET /api/conversations/{conversation_id}` · `GET /api/suggestions` |
| Health | `GET /healthz` (process) · `GET /readyz` (process and database) |

</details>

## Quick start

```bash
git clone https://github.com/simply-mihir/twiggy-genie.git && cd twiggy-genie
```

**With Docker only**, the whole app runs at http://localhost:8080:

```bash
docker compose up --build
```

**For development** you need [uv](https://docs.astral.sh/uv/) (it installs Python 3.13 itself), Node 22.12 or newer (an even-numbered release), and Docker for Postgres:

```bash
docker compose up -d db
```

```bash
npm --prefix web ci && npm --prefix web run build
```

```bash
uv run python -m twiggy
```

Open http://localhost:8080 and choose **Try the demo**. No key is needed: without one, the rule planner answers. `npm --prefix web run dev` serves the web app with hot reload, and `docker compose down` stops the containers.

## Test logins

No password is published here, because a shared account would let one visitor change another's cart and allergies. Every tester gets an account of their own instead:

| To test | How to get in |
|---|---|
| **The web app** | Open the [live app](https://twiggy-genie-dgei.onrender.com) and choose **Try the demo**. The account is new and yours alone: vegetarian, no peanuts, Bengaluru, ₹500. It works for a day, and you can change the profile |
| **Sign-up and login** | Choose **Log in**, then **New here? Create an account**. Any email address and password will do. No email is sent, so there is nothing to confirm |
| **The MCP server and API** | `POST /api/eval/token` with a profile. It creates a new user and returns a bearer token that works for 24 hours |

```bash
curl -s -X POST https://twiggy-genie-dgei.onrender.com/api/eval/token -H 'Content-Type: application/json' -d '{"diet":"jain","allergens":["dairy"],"city":"Mumbai","budget":500}'
```

[Connect an MCP client](#connect-an-mcp-client) shows where the token goes. All three work the same on your own computer, at http://localhost:8080.

## Configuration

Everything is optional for local use. Copy [`.env.example`](.env.example) to `.env`; it explains the main settings. The rest, with their defaults, are in [`config.py`](twiggy/config.py).

| Setting | Purpose |
|---|---|
| `DATABASE_URL` | Postgres. Defaults to the one in `compose.yaml` |
| `PUBLIC_URL` | Public address, for secure cookies and the MCP address shown to users |
| `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` | The first provider: any OpenAI-compatible endpoint with tool calling. `LLM_MODEL` can list several, separated by commas |
| `NVIDIA_API_KEY` | Adds NVIDIA's free models. Its terms allow prototypes and tests, not real customers |
| `LLM_BACKUP_BASE_URL`, `LLM_BACKUP_API_KEY`, `LLM_BACKUP_MODEL` | A second provider, such as Groq. Its limits are counted per model, so the live app lists three |
| `OLLAMA_BASE_URL` or `OLLAMA_API_KEY` | Adds Ollama last. A local one is free; its cloud bills every token |
| `LLM_ALWAYS=on` | Ask a model even when code is certain. Slower, and uses more quota |
| `WEATHER=off` | Suggestions by time of day only |
| `KEEP_AWAKE=off` | Stops the visits every 10 minutes that keep a free Render service awake |
| `SENTRY_DSN` | Sends unexpected errors to Sentry |
| `SIM_ACCEPT_S`, `SIM_PREPARE_S`, `SIM_SECONDS_PER_MINUTE` | Speed of the order simulator |

## Testing and CI

```bash
uv run pytest
```

```bash
npm --prefix web test
```

About 2,100 Python tests run against a live server and a real Postgres, in databases of their own (`docker compose up -d db` first). They cover every search filter, a diet and allergen matrix, confirmation misuse (forged, reused, expired, stolen, stale, eight at once), user isolation, group orders, the order lifecycle, a count of SQL statements per message, and Genie driven by a deliberately hostile fake model. The web tests cover the chat stream, the yes and no buttons, errors, refreshes, voice and the dark and light switch.

```mermaid
flowchart LR
  accTitle: Continuous integration
  accDescr: Every push runs tests, evals, the web checks and an image check. All four must pass.
  P([Push]) --> T["Tests<br/>ruff and pytest<br/>on real Postgres"]
  P --> E["Evals<br/>40 intents; fails on<br/>any violation"]
  P --> W["Web<br/>vitest, types, build"]
  P --> I["Image<br/>build, start,<br/>health check"]
  T & E & W & I --> G([Green])

  classDef good fill:#2f8f6b,stroke:#1c5a43,color:#ffffff
  class G good
```

## Deployment

```mermaid
flowchart TD
  accTitle: Deployment
  accDescr: GitHub main is built with Docker, runs on Render, migrates and loads the Neon database on boot, and serves the app, API and MCP over HTTPS.
  R[GitHub main] --> B["Docker build<br/>web, dependencies, app"]
  B --> S["Render web service<br/>non-root, health checked"]
  S -->|"on boot: migrate under a lock,<br/>then load the dataset"| N[("Neon Postgres")]
  S --> U([HTTPS: app, API and /mcp])
```

[`render.yaml`](render.yaml) and the [`Dockerfile`](Dockerfile) deploy everything as one service. Create a Postgres database (Neon and Supabase have free plans), create a Render Blueprint from this repository, and paste in `DATABASE_URL` and any model settings. Migrations and seed data run on boot.

- `/healthz` does not touch the database, so a serverless one can sleep. `/readyz` checks it too.
- One service awake all month uses about 744 of Render's 750 free hours. Set `KEEP_AWAKE=off` if the workspace has other free services.
- The service keeps no state outside Postgres that matters, so it scales by adding instances. Move the rate limits to the proxy or Redis first; they are per process.

## Limitations

| Limitation | How it is handled |
|---|---|
| A few percent of messages in new wording get a weak answer | Nothing is ordered without a preview and a yes, so a misreading costs a correction and not money. Genie says what it understood |
| Allergy safety depends on the menu's labels | Labels are checked against dish names, and Genie never promises that food is safe |
| A third-party assistant could call `place_order` without asking its user | The server proves the preview. The human yes depends on that client's approval prompt |
| Free plan: a tenth of a processor, and it can sleep | Messages take turns, and the app visits itself. Sixteen people at once waited 3.8 s (median) for plain messages |
| Free model quotas run out | Up to four providers, then the rule planner. The live app uses three |
| Orders, kitchens and riders are simulated. There is no payment | The brief asks for a simulator |
| Rate limits are per process, and the menus are held in memory | Fine for one instance and 3,000 dishes. [ARCHITECTURE.md](ARCHITECTURE.md#scaling-and-known-limits) says what would replace them |
| MCP sign-in is a bearer token | As the brief asks. A public connector would need full OAuth |

## Technology stack

| Layer | Built with | Why |
|---|---|---|
| **API** | [![Python](https://img.shields.io/badge/Python-3.13-3776AB?logo=python&logoColor=white)](twiggy/) [![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)](twiggy/api.py) [![Pydantic](https://img.shields.io/badge/Pydantic-E92063?logo=pydantic&logoColor=white)](twiggy/schemas.py) [![OpenAPI](https://img.shields.io/badge/OpenAPI-6BA539?logo=openapiinitiative&logoColor=white)](https://twiggy-genie-dgei.onrender.com/docs) [![Uvicorn](https://img.shields.io/badge/Uvicorn-2A6F6B)](twiggy/__main__.py) | Typed input and output, shared by REST and MCP |
| **MCP** | [![MCP](https://img.shields.io/badge/MCP-333333?logo=modelcontextprotocol&logoColor=white)](twiggy/mcp_server.py) | Model Context Protocol, with the official Python SDK over stateless Streamable HTTP. Works with any client, and any instance can answer |
| **Agent** | [![LangGraph](https://img.shields.io/badge/LangGraph-1C3C3C?logo=langgraph&logoColor=white)](twiggy/genie/host.py) [![scikit-learn](https://img.shields.io/badge/scikit--learn-F7931E?logo=scikitlearn&logoColor=white)](evals/train_intent.py) | The routes are explicit, so "no edge from a model to an order" can be read and tested. scikit-learn only trains the small intent model and is not needed to run it |
| **Database** | [![PostgreSQL](https://img.shields.io/badge/PostgreSQL-17-4169E1?logo=postgresql&logoColor=white)](twiggy/db.py) [![SQLAlchemy](https://img.shields.io/badge/SQLAlchemy-B02A1E?logo=sqlalchemy&logoColor=white)](twiggy/db.py) [![Alembic](https://img.shields.io/badge/Alembic-6B4F2A)](alembic.ini) | Row locks and constraints carry the ordering guarantees |
| **Models** | [![Gemini](https://img.shields.io/badge/Gemini-6F5BB5?logo=googlegemini&logoColor=white)](twiggy/config.py) [![NVIDIA](https://img.shields.io/badge/NVIDIA-76B900?logo=nvidia&logoColor=white)](twiggy/config.py) [![Groq](https://img.shields.io/badge/Groq-C83A1E)](twiggy/config.py) [![Ollama](https://img.shields.io/badge/Ollama-000000?logo=ollama&logoColor=white)](twiggy/config.py) [![OpenAI SDK](https://img.shields.io/badge/OpenAI_SDK-412991)](twiggy/genie/) | One OpenAI-compatible client for all four, so there is no tie to one provider. The live app uses three; Ollama is ready to switch on |
| **Web** | [![React](https://img.shields.io/badge/React-19-20232A?logo=react&logoColor=61DAFB)](web/src/) [![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?logo=typescript&logoColor=white)](web/src/) [![Vite](https://img.shields.io/badge/Vite-646CFF?logo=vite&logoColor=white)](web/) [![HTML5](https://img.shields.io/badge/HTML5-C6421F?logo=html5&logoColor=white)](web/index.html) [![CSS](https://img.shields.io/badge/CSS-663399?logo=css&logoColor=white)](web/src/style.css) [![WebGL](https://img.shields.io/badge/WebGL-990000?logo=webgl&logoColor=white)](web/src/kitchen.ts) | No UI or animation library. Motion is CSS and a small canvas and WebGL engine of our own |
| **Quality** | [![pytest](https://img.shields.io/badge/pytest-14648B?logo=pytest&logoColor=white)](tests/) [![Vitest](https://img.shields.io/badge/Vitest-6E9F18?logo=vitest&logoColor=white)](web/src/) [![Testing Library](https://img.shields.io/badge/Testing_Library-C5302F?logo=testinglibrary&logoColor=white)](web/src/) [![Ruff](https://img.shields.io/badge/Ruff-D7FF64?logo=ruff&logoColor=black)](pyproject.toml) [![GitHub Actions](https://img.shields.io/badge/GitHub_Actions-2088FF?logo=githubactions&logoColor=white)](.github/workflows/ci.yml) | Every push runs tests, evals and an image check |
| **Build and hosting** | [![Docker](https://img.shields.io/badge/Docker-0866C5?logo=docker&logoColor=white)](Dockerfile) [![uv](https://img.shields.io/badge/uv-DE5FE9?logo=uv&logoColor=white)](uv.lock) [![Node.js](https://img.shields.io/badge/Node.js-24-417E38?logo=nodedotjs&logoColor=white)](Dockerfile) [![npm](https://img.shields.io/badge/npm-CB3837?logo=npm&logoColor=white)](web/package.json) [![Render](https://img.shields.io/badge/Render-46E3B7?logo=render&logoColor=black)](render.yaml) [![Neon](https://img.shields.io/badge/Neon-00E599?logo=neon&logoColor=black)](render.yaml) [![Sentry](https://img.shields.io/badge/Sentry-362D59?logo=sentry&logoColor=white)](twiggy/api.py) | One image, one service, one database. Sentry stays off until it is given an address |

## Repository structure

```text
twiggy-genie/
├── twiggy/                  Python service
│   ├── api.py               REST, SSE, cookies, security headers
│   ├── mcp_server.py        The 11 MCP tools
│   ├── guardrails.py        Allergies, diets, restaurant text
│   ├── db.py                Schema and sessions
│   ├── services/            catalog, checkout, orders, groups, auth, suggest
│   ├── genie/
│   │   ├── host.py          The LangGraph agent
│   │   ├── understand.py    Reading messages in code
│   │   ├── planner_llm.py   Providers, fallback, budgets
│   │   ├── planner_rules.py Planning with no model
│   │   └── cover.py         The last look at every reply
│   └── migrations/          Alembic
├── web/src/                 React app
│   ├── Chat.tsx             Stream, tool trace, order card
│   ├── Genie.tsx, genie/    The genie and his lamp
│   ├── kitchen.ts           Dishes that build themselves
│   ├── theme.tsx            Dark and light mode
│   └── GroupPage.tsx        What friends see
├── evals/                   Runner, grader, chats and results
├── tests/                   About 2,100 tests
├── data/                    The dataset: restaurants, dishes, intents
├── docs/                    Eval record and screenshots
├── ARCHITECTURE.md          Design, reasoning and measurements
└── LICENSE                  MIT
```

## Feature status

Everything in the brief is built and live: the six core requirements, the three extras and the four bonus features.

| Requirement | Status | Where |
|---|---|---|
| **M1** Auth and profile | Live | [`services/auth.py`](twiggy/services/auth.py): scrypt passwords, hashed tokens, revocable sessions |
| **M2** Commerce API | Live | [`services/`](twiggy/services): `catalog.py`, `checkout.py`, `orders.py` |
| **M3** MCP server | Live | [`mcp_server.py`](twiggy/mcp_server.py) |
| **M4** Genie agent | Live | [`genie/host.py`](twiggy/genie/host.py), [`planner_llm.py`](twiggy/genie/planner_llm.py), [`planner_rules.py`](twiggy/genie/planner_rules.py) |
| **M5** Guardrails | Live | [`guardrails.py`](twiggy/guardrails.py), called by [`checkout.py`](twiggy/services/checkout.py) on add, preview and place |
| **M6** Evals | Live | [`evals/run.py`](evals/run.py), and [`evals/unseen.py`](evals/unseen.py) for chats nobody has tried |
| **G1** Streaming and tool trace | Live | [`Chat.tsx`](web/src/Chat.tsx): each step is named as it happens |
| **G2** Preference memory | Live | "My usual", also offered when the chat opens |
| **G3** Live tracking in the chat | Live | `/api/orders/{id}/events` (SSE) |
| **Bonus** Voice in and out | Live. Speech input is tested with a simulated microphone, not yet a real one | [`voice.ts`](web/src/voice.ts). Speaking needs Chrome, Edge or Safari |
| **Bonus** Hinglish | Live | [`understand.py`](twiggy/genie/understand.py), [`phrases.py`](twiggy/genie/phrases.py) and the replies |
| **Bonus** Group orders | Live | [`groups.py`](twiggy/services/groups.py), [`GroupPage.tsx`](web/src/GroupPage.tsx) |
| **Bonus** Suggestions by weather and hour | Live | [`suggest.py`](twiggy/services/suggest.py) |

## AI usage log

AI was used heavily, both to build this project and inside it.

**To build it**

| Tool | Used for |
|---|---|
| Claude Code (Claude Opus 5.6) | Wrote most of the code, tests, documentation and genie artwork, from my direction. It also ran the audits and the attack tests, and fixed what they found |
| Gemini, Gemma and NVIDIA-hosted models | Wrote and checked the practice chats in [`evals/unseen`](evals/unseen). Some of those chats train the small intent model |

**What I did:** chose the free stack and the model providers, set up the database, hosting and keys, decided on the look and the features, tried the app and reported what was wrong, and approved what went live.

**How AI output was checked:** by the test suite and CI on every push, by eval graders that are plain code and share none with the agent, and by attacks on the live MCP server. AI mistakes that got through at first, such as an order placed without a clear yes, are recorded in [docs/EVALS.md](docs/EVALS.md).

**Inside the app**

| Model | Used for |
|---|---|
| `gemini-3.5-flash-lite`, then `gemini-3.1-flash-lite` | Messages that code cannot fully read |
| NVIDIA Nemotron, then `gpt-oss` and `qwen` on Groq | Backups when Gemini is slow, down or out of quota |
| A small classifier of our own ([`intent.py`](twiggy/genie/intent.py)) | Naming the kind of message. It runs in the app, without a key |

No model can place an order, or skip an allergy, diet or budget rule. [Guardrails](#guardrails) explains why.

## Documentation

| Document | What is in it |
|---|---|
| [ARCHITECTURE.md](ARCHITECTURE.md) | The system diagram, the data model, the trade-offs, where each rule is enforced and why, the agent graph, speed work, failures and fixes, scaling |
| [docs/EVALS.md](docs/EVALS.md) | Method, every score with its first run, new wording, what is still weak |
| [evals/results](evals/results) | Raw transcripts and scores |
| [API docs](https://twiggy-genie-dgei.onrender.com/docs) | Interactive REST reference |

## Contributing and support

- **Questions and bugs:** open an [issue](https://github.com/simply-mihir/twiggy-genie/issues). For a wrong answer from Genie, include the exact message and what you expected.
- **Security:** [report it privately](https://github.com/simply-mihir/twiggy-genie/security/advisories/new) on GitHub. Never post a token, or the details of a hole, in a public issue.
- **Pull requests:** keep them to one change. These should pass first, as they do in CI: `uv run ruff check .`, `uv run pytest`, `npm --prefix web test` and `npm --prefix web run build`. A change to a safety rule needs a test that fails without it.

## Credits

- **Dataset**: supplied with the India AI Open brief.
- **Look**: follows Seoul, a free design from [MotionSites.ai](https://motionsites.ai/design/seoul-street-menu). The code, the genie and his lamp are our own.
- **Photos**: 50, from Wikimedia Commons and Flickr under open licences: 46 for the dish cards and four for the first page. [credits.json](web/src/dishes/credits.json) names each author and licence, and the site lists them under "About the photos". They are cropped; those on the first page are also cut out and taken apart, with the hidden parts of each vessel drawn in.
- **Weather**: data by [Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0), or the city's airport report from [aviationweather.gov](https://aviationweather.gov/).
- **Typeface**: Anek by Ek Type, under the [SIL Open Font License](web/src/fonts/OFL.txt).
- Fonts and photos come from our own server, so the page loads nothing from anywhere else.

## License

The code and documentation are under the [MIT License](LICENSE), © 2026 Prateek Raushan. It does not cover work by others in this repository:

| What | Terms |
|---|---|
| Dish photos, and cut-outs and screenshots that show them | Each photo's own licence (CC0, CC BY or CC BY-SA), listed in [credits.json](web/src/dishes/credits.json) |
| Anek typeface | [SIL Open Font License](web/src/fonts/OFL.txt) |
| Dataset in `data/` | Supplied with the India AI Open brief; it stays with its owner |

---

<div align="center">
  <sub>Maintained by <a href="https://github.com/simply-mihir">simply-mihir</a> · Built for the India AI Open</sub>
</div>
