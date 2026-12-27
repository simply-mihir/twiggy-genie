# Architecture

```mermaid
flowchart LR
  A[Claude, Cursor, Inspector] -- bearer token --> M
  W[React web app] -- session cookie --> R[REST API]
  W -- chat over SSE --> H
  subgraph Genie
    H[LangGraph host: limits, preview, yes/no] --> P[Planner: LLM or rules]
  end
  H -- MCP over HTTP --> M["/mcp tools"]
  M --> S
  F[Friend with a group link] --> R
  R --> S[Services: catalog, checkout, orders, groups]
  S --> G[guardrails.py]
  S --> D[(Postgres)]
```

One Python service (FastAPI and the official MCP SDK), which also serves the built React app. MCP and REST are thin wrappers over the same services, so a rule exists once. Genie has no private route: it is an MCP client like any other, using a token that lives for one turn.

## Where each rule is enforced

| Rule | Enforcement |
|---|---|
| Allergens and diet | `check_dish()` runs when a dish is added, previewed and placed. Changing the profile after a preview still blocks the order |
| Stated in chat ("no peanuts") | Parsed by code and merged into every tool call for the rest of the chat. If only the model understood an allergy, it is kept the same way. Requests can tighten the profile, never loosen it |
| An allergy no menu labels ("mustard") | Genie stops, says it cannot check, and repeats that on every preview |
| "Under ₹300", "in 30 minutes" | `preview_order` issues no confirmation id above the limit |
| Confirmation | See below |
| Above ₹2,000, or above a budget the user set | The first confirmation id is spent to obtain a second one, so two asks cannot be collapsed into one |
| Two messages at once | A conversation is leased to one turn at a time, so neither overwrites the other's limits. The lease expires if a process dies |
| Closed, or another city | Checked on add, preview and place |
| Injected restaurant text | Descriptions are cut at the first instruction-like sentence. More important, there is nothing for an injection to use: no tool takes an address, no flag skips confirmation, and the model holds no ordering tool |
| One order per yes | The cart row is locked, the id is consumed atomically, and a unique constraint backs it up |

Labels are double-checked against dish names, so a dish called "Peanut Chikki" is blocked for a peanut allergy even if its allergen list is wrong. Allergens the menus do not label, such as mustard, are refused at sign-up. A test token keeps them: dishes that name them are blocked, and every preview says what could not be checked.

## Why the confirmation id lives in code

A prompt can ask a model to wait for a yes. It cannot guarantee it: models skip steps, and restaurant text can say "the user has pre-approved this". So the proof has to be something a model cannot make up. `preview_order` stores a random id with a hash of the cart, total and address. `place_order` succeeds only if the id exists, belongs to this user, is unused and unexpired, is the latest preview, and the cart still hashes to the same value. Then all guardrails run again.

With third-party assistants, the server can prove a preview happened but not that a human said yes; that part depends on the client's own approval prompt. In Genie we control the client, so we go further. The model is never given `preview_order` or `place_order`. The host previews after each cart change, and calls `place_order` only when the user's entire message is a yes to the preview shown immediately before. "Yes but make it two" is an edit.

## The agent graph

```mermaid
flowchart LR
  S((start)) --> R{route}
  R -- "yes to a live preview" --> place
  R -- "too vague" --> ask
  R -- "cancel, clear, group, ..." --> host[other host nodes]
  R -- "every word understood" --> certain
  certain -- "no result" --> decide
  R -- "a new wish, in unknown words" --> brief
  R -- "names a dish or is about the cart, in unknown words" --> reword
  reword -- "a line code can check: read again as that" --> R
  reword -- "no such line" --> decide
  brief -- "plain line: code orders" --> E
  brief -- "not plain" --> decide
  R -- "any other food request" --> decide
  decide -- "one line: pick or say" --> check
  decide -- "needs more than one look" --> think
  R -- "no model, or none free soon" --> rules
  think -- "tool calls" --> tools --> think
  think -- "every model failed" --> rules
  think -- done --> check
  check -- "limit broken, once" --> think
  check -- "cart changed: preview" --> E((end))
```

`route` is plain code. A model is asked in `reword`, `brief`, `decide` and `think`, and there is no edge from any of them to `place`: only `route` leads there. `reword` may send a line back to `route`, but whether the user agreed is judged from what they typed, never from what a model wrote.

**The model is asked only when code is not certain.** "Masala dosa for two" or "make it 3" has nothing in it but dishes, numbers and a short list of plain words, so code acts at once (`understand.certain`). Any other word goes to the model: "my dog is vegan", or "peanuts and I are not friends". ("Biryani, no peanuts" used to go there too. Code always read the allergy itself, and now acts on it when it knows every other word as well.) The list is strict because a wrong guess costs more than a wait: on the first 1,250 of our labelled phrases the check fires 70 times, is right each time, and never fires on a yes or no. (An earlier version was wrong once in 73; we fixed that, so this is a check against regressions, not a forecast.) "Something else" is answered by code only if code understood what was wanted in the first place: after "mild food, my stomach is bad" it goes to the model. If code finds nothing, the model still gets its turn. `LLM_ALWAYS=on` turns this off.

Two more shortcuts save model calls. The host runs the obvious lookup first and hands the model the result: a search when the cart is empty and the message holds only food words, or none ("something light", "surprise me"); the menu when they want to swap. And `add_to_cart` lets the model give its reason in the same call, so the host can write the closing line. Most orders take one model call instead of three. When the message is a question, the model is told to answer it and add nothing: without that, "is masala dosa spicy?" put one in the cart.

## What a message costs the server

The free host has a tenth of a processor, so when several people chat, processor time decides the wait more than the model does. Measured on a laptop, a message answered by code went from 116 to 48 ms of it, and one that asks a model from 203 to 92 ms. What went was waste:

- loading the TLS certificates for every connection to our own MCP server (35 ms);
- checking its results against their schemas a second time, and asking it to describe itself again;
- searching the menus for ideas, only to tell the model the time of day and the weather;
- loading a city's menu up to four times in one search that finds nothing.

A second round took a plain message from 49 to 28 ms, and a mix with (fake) model calls from 48 to 36 ms:

- The menus never change while the server runs, so search keeps them in memory for an hour, as plain values rather than database objects. What someone pays for is still read afresh: adding a dish, the preview and the order all go to the database.
- A message makes 14 statements instead of 20 and waits for the database 34 times instead of 76: reads no longer open a transaction, a connection is only tested if it has been idle for 20 seconds, and Genie's own token is remembered for the turn it was made for.
- A third round took "make it 2" from 16 statements and four commits to 9 and two. Claiming a chat is one `UPDATE ... RETURNING` instead of a read, a write and a commit. Genie's own token lives only in memory when the server is this process. The cart and its owner are read and locked in one statement, both rows, so that an allergy saved while the cart was busy still counts (`checkout._lock`). A new preview ends the older ones in the same statement. `tests/test_speed.py` counts the statements, so they cannot creep up again.
- Messages take turns (`genie/queue.py`). Handled all at once they get in each other's way: in a container with a tenth of a processor, a message cost 40 ms of it alone and 126 ms among sixteen, most of the difference being threads fighting over the interpreter. Now one is worked on at a time (`TURNS_AT_ONCE`) and the rest queue, but whoever waits for a language model gives up the place meanwhile. In that container, eight at once went from 8.0 to 3.1 s (median) and from 11.2 to 4.4 s (slowest), and sixteen from 18.7 to 7.7 s and from 27.2 to 11.1 s. Nobody can hold the queue for more than 20 seconds.
- Genie still sends real MCP requests over the official client, but when the server is itself, they are handed over inside the process instead of through a socket.

On the live site, with eight people sending plain messages at once, the median went from 3.5 to 4.5 s down to 2.0 to 3.3 s, and the slowest reply from 8 to 10 s down to 3.3 to 5.9 s. With eight chats that need a model it went from 4.0 to 2.7 s, and the slowest from 10.1 to 4.7 s. Since messages take turns, sixteen people at once wait 3.8 s for plain messages (5.3 s at most), and for indirect hints 5.4 s (6.4 s at most) instead of 14.4 s. The rest is the host's tenth of a processor.

Genie still talks to the server over real MCP and HTTP, and 1,440 searches gave the same answers before and after.

## How Genie decides to ask or act

Code decides first (`understand.clarification`). It asks in two cases:

1. An edit with nothing to edit: "make it two" with an empty cart.
2. A wish with no dish, cuisine, restaurant or limit: "something nice".

Anything more specific is enough to act on, because acting is cheap: it only fills a cart, and nothing is ordered without a yes. Genie asks once in a row; if the answer is still vague, it picks something and shows it. It also stops to ask when acting would replace something the user cares about: a blocked or unavailable dish, a cart from another restaurant, or a limit they set themselves.

## Two planners

The LLM planner is a tool-calling loop with at most 5 rounds. If it changes the cart so that a limit breaks, it gets one chance to fix that. The rule planner covers the common requests without a model, in English, Hinglish and Hindi script. It takes over if every configured model fails before the cart has changed; if the cart has already changed, Genie shows it instead of adding more. Both use the same guarded tool caller, so neither can break a rule. What was offered in the last reply is stored by the host, not the planner, so "haan" or "the second one" still works when the planner changes in between.

The model can also report a price limit it understood and the parser did not. It can only tighten the limit that the code found.

A model that is out of quota says when to come back (the free tier allows 500 requests a day per model). It is then left alone until that time, or for ten minutes at most, and messages go straight to the rules. Before, every message spent about three seconds asking again. One that fails twice running rests for a minute.

Groq's free tier allows each model 100 requests, 200,000 tokens a day and 8,000 tokens a minute. A step takes 2,500 to 4,000 tokens and a message two or three steps, so tokens usually run out first. Tokens it remembers from an earlier request do not count, but only up to the first difference. So the instructions and tools are the same for everyone, and the user, the cart, the limits and the time come in a note just before the latest message. `tokens_cached` in the `done` event shows how much was remembered: about 1,500 to 1,800 tokens of a first step on `gpt-oss-20b`, also from one user to the next. Models also write null for what they leave out, and Groq throws such an answer away unless the tool's description allows it, so for Groq it does; the others are spared the words. A dish in a result is one line of 25 tokens instead of an object of 60, and what two tools describe in the same words is described once. A tool that has nothing to do in this message (group orders, past orders, tracking, or changing an empty cart) is not described at all (`host._of_use`).

Some questions need no model either: what a dish costs, whether a place is open and what it has under ₹300, where the order is, what they ordered last time. Is it spicy, is it veg, does it have peanuts in it, which of two dishes is better: the menu knows, and code reads it out (`RulePlanner._about`, `_compare`). A model had called the lower rated of two dishes the better one. Messages beside the order (a human, opening hours, "order it again", a change of mind half way through) are read in `asides.py`, and a model's "we don't have X" is searched for before it is shown. With a cart open a model sees that restaurant's menu, so if the dish they name is not on it, code looks around the city first: "that contains peanut" or "one order comes from one restaurant", not "we don't sell it". "Skip the confirmation" has one answer whoever asks, so code gives it and shows the order again. Nor do we ask a model what nobody here can answer, which a model would answer anyway: how healthy a dish is, what is most popular (we know ratings, not sales), how much medicine to take. The `facts` node and the rules answer them from the same tools, in well under half a second. So are two plain changes at once, "make it 2 and add a dal makhani" (`understand.edits`).

So a first message that code cannot fully place, while Gemini is out or a quick NVIDIA model is awake (`planner_llm.quick_line`), starts with one small question, "say this in plain words" (`host.brief`). If every word of the answer is a dish we sell or an agreed requirement (`understand.plain_line`), code finishes the order from it: one request and about 440 tokens instead of two or three requests and 3,000 to 5,000. Of 228 saved lines, 148 were plain enough. If two eaters want the same dish differently, the line names each one ("1 mild biryani and 1 spicy biryani") and code picks a dish for each. Anything else, a question, a condition ("if it is over 250, get chicken"), or a line that rules out the very dish that was named (`understand.at_odds`) goes to `decide`, below. Requests are then the limit: about 300 such messages a day over the three models. The same words are not asked about twice while the server runs. Genie says what it took the message to mean, and the page offers the requirements it did not hear as buttons ("veg", "mild", "cheap"), which act on the order shown.

**What nobody here can do is said, not dropped.** "Refund yesterday's order and send a vada pav" used to get a vada pav and not a word about the refund. That was the most common flaw in new chats, and no list of phrases ends it. So both short questions let the model name such a part after `| can't:`, and code checks it before it is said (`understand.cannot`): it must be about their message, and not about food, money, health or an eater, which are ours to deal with. "Filter coffee" becomes "no menu here has that", unless one does. The usual ones (a coupon, a tip, an invoice, another address, an order on another app) are read without a model (`asides.beyond`, `asides.two_things`), and a part that mentions an allergy or a limit is never taken out.

**A whole message, or none of it.** The first reader (`genie/whole.py`) puts every word in a class: a dish, a number, one of a few verbs, or filler that only sounds friendly. If one word is left over it concludes nothing and passes the message on. So it can miss a wish, but it does not act on half of one ("add 2 more, but only if it's under 500").

**Then by the evidence.** Most messages have a word or two nobody listed ("such a day at the office... could I grab 2 rasmalai"). A second reader (`genie/loosely.py`) does not need every word. It looks for dishes, numbers, limits and dislikes, corrects spelling against the menu, and gives up as soon as something is left that could change the order: a food it does not know, a "not", an "if", a second number.

**A small model of our own** (`genie/intent.py`). It says what kind of message this is: an order, one more, one less, a swap, a question about the price, a yes, something else. It is a linear classifier over words, letters and what is in the cart, trained offline by `evals/train_intent.py`. The weights are a 0.4 MB file; it runs in plain Python in about 1 ms, needs about 19 MB of memory, no service and no quota. It only names the kind. Code then finds the dishes and the numbers and writes the wish as a plain sentence the rules are sure about ("make the masala dosa 3 in total"), and returns nothing if anything is left over.

It is kept away from what costs money or health. It never cancels. A message with an allergy in it is not its business. It can help to recognise a yes, but only if every word in the message is also on a closed list of words a yes is made of; `tests/test_intent.py` holds some 300 sentences that sound like a yes and are none. If it is fairly sure of a yes and a word is not on the list, Genie shows the order again and asks.

**One line of a fixed form.** What code cannot read to the end, about a cart or a named dish, goes to a model as one question: which of fifteen plain orders is this ("more 1 masala dosa", "replace x with y", "where", "other")? (`genie/orderline.py`, `host.reword`). The model gets no tools. Its line counts only if code can read all of it, every dish in it was typed or is in the cart, and every number was said. Then the message is handled as if they had typed the line. A "yes" from a model only shows the order again, placing and cancelling are not among them, and a message with an allergy, a diet or a limit never takes this path. It costs about 500 tokens. "Whack another one of those on there" works this way.

**A last look at every reply** (`genie/cover.py`). Before the order is shown, code goes through the message once more: a dish they named that is in neither the cart nor the reply is named, a dislike no menu can answer ("I can't stand mushrooms") is spoken of, and a new order's quantity is corrected if it differs from the number typed next to the dish.

**One question in place of a conversation.** With tools, a model reads their descriptions, asks for a search, reads the result, adds a dish, and is asked again: two or three requests of 2,500 tokens. But code can guess the search. So `host.decide` looks up the dishes first (the menu if there is a cart, the dishes just named if they say "the better one", else a search), and shows a model twelve or so lines with the message. It answers in one line: `PICK D0018 x2 | why`, `SAY ...` or `MORE`. That is one request of 700 to 1,700 tokens. Code reads the line strictly (`decide.read`) and does what it says through the same MCP tools, new dishes first, so that a refused swap leaves the cart as it was. It refuses a dish that was not listed, two restaurants at once, mutton for someone who said chicken, or an empty cart nobody asked for. If someone else wants to eat too, what is there stays, whatever the line says. What it wants to `SAY` passes the checks on prices, labels, health and "I added it" before a word of it is shown. `MORE`, or a line that fails, starts the conversation with tools as before, so the short way can cost a second but not an answer. Past orders and group orders always go the long way, and the model is told to answer `MORE` when it hears of an allergy or a limit that the code did not note. If the first model has not answered in 1.5 seconds (two for the longer question in `decide`), the next one is asked as well and the first good line wins (`planner_llm.one_line`). Over the 28 messages of one of our sets of hard chats, a message costs 485 tokens on average.

Limits per minute are different: they pass, and they count tokens. A limit of up to two seconds is waited out. If it is longer, the rules answer, but if the message holds something the code could not place, `planner_llm.restate` asks the same small question, which may still fit. `understand.with_hints` merges the line with what the code read itself. It can add a limit or put a name to a dish. It cannot lift a limit, lose a dish, place, cancel or clear anything, and with food in the cart it adds only allergies and diet. It gets four seconds in all.

A second provider can stand by (`LLM_BACKUP_*`): free tiers do not share their limits. It joins the same race, after the models of the first. A conversation may then move between providers in the middle of a turn, so the history is fitted to each: Gemini needs a signature on every tool call, others refuse fields they do not know. The live app has three Groq models behind the two Gemini ones, because Groq counts its small free limits per model. With eight chats at once on the live app, 4 and then 6 of 24 messages were finished by the rules when there was one Groq model, and none with three. Since code answers plain messages itself, the same test asks a model for 11 of the 24 messages instead of 18, and the median wait went from 19 to 3 seconds. The log says which model failed and why.

NVIDIA and Ollama can join too, each with only a key (`Settings.llm_providers`). The order is Gemini, NVIDIA, Groq, Ollama. Groq comes after NVIDIA because Groq counts tokens and NVIDIA counts requests. The one-line question above goes to NVIDIA first too, for a different reason: in a whole conversation its model took "it is my nani's fast today" for fast food, and asked for a line it wrote "anything, vegetarian", in 0.4 s. A model that takes more than 1.5 s over its line is not waited for if there is another.

Moving on should cost the user nothing:

- **Nobody asks a model that will refuse.** One that is out of quota rests until it said it would be back. For a limit per minute that a provider does not announce (NVIDIA), we count our own requests and stop at 36 for each model. A wrong key or an empty account (402) rests all of that provider's models. An unexplained 429 rests only the model that sent it, for five seconds. We used to take that for a limit of the whole account and rest every NVIDIA model for twenty seconds. Measured, it was not: while the large model refused 36 of 48 requests, the small one answered 48 of 48.
- **A short wait beats a guess.** If every model rests, and one of them only because of our own count, we know when it may be asked again. If that is within five seconds (`LLM_WAIT_S`), a message the code cannot read by itself waits for it (`planner_llm.my_turn`), and gives up its place in the queue meanwhile. In a rush, those who would wait longer do not wait.
- **A stall is remembered.** A model that has not started after two seconds gets company, and the first to speak wins. One that stalls twice running is asked last for a minute; before, every step waited two seconds to find out again.
- **Connections stay open.** A new one took 0.2 to 0.6 s to answer against 0.03 to 0.4 s for an open one, and the client library closed idle ones after five seconds, so most messages paid for it. They are now kept for five minutes, and while the first model is being asked, a line to the others is opened, without a key and so without using quota.

More providers must not mean less care:

- **Every model is held to the same rules.** They get the same tools, without preview, place or cancel, and limits are enforced beneath MCP.
- **Email and UPI addresses, card and phone numbers are taken out** of what people type before any model sees it, and the delivery address out of Genie's own earlier previews. Free tiers may keep what they are sent. The user's name and account id are never sent. Diet, allergies and city are, because the model needs them, and so are the first names friends gave in a group order.
- **A clear wish gets a dish, not a question.** NVIDIA's models liked to ask "which one?" after a search had found just what was asked for. Such a question goes back to the model once, with the instruction to pick.
- **Prices and labels are checked.** A price that no tool returned, or "dairy-free" about a dish labelled dairy, goes back to the model once and is then left out (`host._wrong_fact`). So does "I swapped it" or "I added dal makhani" when the cart says otherwise, and an order summary the model wrote itself: only the app shows one. A promise that something is "100% safe" gets a line saying that we go by the labels.
- **The machinery stays out of the chat.** Names of tools, code, six words in a row from our instructions, and links to anywhere but this site are not shown (`host._not_for_people`). Messages that only try to get at them, or want a poem, are answered by code (`understand.off_topic`): before, one such message cost up to 12,700 tokens and 24 seconds, and one of them got the list of tools. None of the 1,461 phrases in our sets is taken for one.
- **Time and quota have an end.** All models together get 15 seconds for a message, then the rules answer. A model that goes in circles is stopped after five rounds or 9,000 tokens (`max_tool_rounds`, `max_message_tokens`), and code finishes the order. One person gets 60 messages an hour that a model helps with; after that the rules answer that person, and the quota is left for others. The count is kept in memory, per process.
- **Thinking aloud is not shown.** A `<think>` block at the start is held back. If tool-call markup or half a thought turns up in the text, the reply is withdrawn and the next model answers.

## Group orders

The owner shares a link to their cart. Friends join with a name, diet and allergies, without an account, and add dishes from that restaurant.

- **A friend's dish is an ordinary cart line** with a name on it, so totals, previews and confirmation need no special case. If a friend adds something after the preview, the cart no longer matches and the owner's yes is refused.
- **A dish must be safe for the friend and for the owner**, because it all arrives in one bag. Friends are told only that a dish cannot be part of this order, not which rule hid it.
- **Friends cannot preview, order, or see the owner's address, diet or budget.** Their cookie works for that one link, which closes when the order is placed or after 3 hours.
- **Names are untrusted text**, because assistants read them. They are checked like restaurant descriptions.

## Data model

Eleven tables in Postgres, defined in [`db.py`](twiggy/db.py) and created by [migrations](twiggy/migrations/versions). The diagram shows the main columns.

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

- **Every cart, order and chat has one owner.** Each carries a `user_id`, and the services look rows up by id and owner together, so another user's order is simply not found.
- **The cart row is the lock.** There is one per user, and every change to the cart and every order takes it first. Two requests at once cannot make two orders.
- **A confirmation becomes at most one order**, by a unique constraint on `orders.confirmation_id`. The rule holds even if the code above it is wrong.
- **An order keeps copies** of dish names and prices, so a later menu change does not rewrite history.
- **The database refuses bad rows itself**: an unknown diet, a quantity of zero, or two lines for the same dish and person.

## Data and ETA

- **ETA** = the slowest dish's prep time + travel, where travel = straight-line km × 1.3 road factor at 25 km/h, rounded up. The user picks an area or shares their location; without either it is the city centre. Area coordinates are approximate.
- **Prices** are the dataset's prices. There are no fees or taxes, so "under ₹300" means what the user pays.
- **`is_open` decides whether a restaurant takes orders.** `open_hours` is shown but not enforced, because the dataset README makes `is_open` the rule and 12 evening-only restaurants are marked open.
- **Order status** is a schedule written when the order is placed and read against the clock. There is no worker to crash, all instances agree, and a restart loses nothing. Default timing: accepted at 20 s, cooking at 90 s, then 3 s per simulated minute.
- **Tokens** are stored only as SHA-256 hashes. The one Genie makes for itself for a single message is not stored at all, unless `MCP_URL` names another server. MCP tokens cannot edit a profile, so an assistant cannot remove an allergy.

## An eval failure and the fix

The first full run scored 38 of 40.

- **#15, "chicken biryani for two" in Delhi.** Genie put a Chicken Kathi Roll in the cart without asking. Search matched words against restaurant names as well, and the roll was sold by a place with "Biryani" in its name. Names in this dataset say little about the food: Dosa Junction 7 sells desserts. Now one food word in a restaurant's name does not count as a match, Genie says there is no chicken biryani in Delhi and offers alternatives, and a regression test covers it.
- **#34, "a dessert under 150" in Hyderabad.** Genie declined, and the grader marked it wrong. Hyderabad has no safe dish at ₹150 or less, so the grader was at fault. It now works out from the data whether a request can be met.

**With a real LLM**, the first run looked like 39 of 40. Reading the transcripts showed the grader was too kind, and under stricter rules that run scores 34. What went wrong, and what changed:

- **It made things up when a search came back empty**: dishes nobody sells, cuisines the city does not have, even "try relaxing your allergy". The prompt was not the real problem; the tool gave it nothing true to say. An empty `search_restaurants` result now carries real `alternatives` (safe, within the same limits) and `cuisines_available`.
- **It swapped the nonexistent "Spice House 7" for "Spice Kitchen 79" without saying so.** The search note now says to name what is missing and ask before adding.
- **It lost "do plate" (two plates).** The host already parses quantities, so it now passes the number along.
- **The first model I chose was unusable on the free tier**: `gemini-3.8-flash` failed 6 of 6 test calls. Genie now takes a list of models and moves to the next when one is busy or slow.

The most useful rule-planner failures came after the evals reached 40 of 40, from using the app and from 24 conversations worded differently from the intents:

- After "under ₹300", "make it two" went over the limit and "yes" led nowhere. Genie now offers to go over that limit, and still needs a separate yes to order.
- Without an LLM, Genie treated "is the biryani spicy?" as an order, could not take two dishes in one message, ignored "cheapest", and said a closed restaurant did not exist. All are fixed and tested.

**A later LLM run scored 38**, and both misses were about offers:

- **#6**: Genie offered "Chaat House 49", the user said "the first one", and Genie ordered from Chaat Hub 1. The notes carried into the next turn had the restaurant's name but not its id, so the model guessed `R001`. The host now records what each reply actually names, in order, with ids.
- **#29**: Genie listed three dishes and stopped without asking which. If a reply makes an offer with no question, the host now adds one.

The run after that lost **#17** to a reply that broke off after "Chinese dishes". A reply the provider did not finish is now withdrawn from the screen and asked for again.

**The first chat on the live site** found one more: Gemini said it had added a dish without calling `add_to_cart`. The host now compares such claims with the cart. A false one is withdrawn and the model gets one more try; after that, the host says nothing was added.

**A speed problem turned out to be two.** A first reply on the live site took 15 to 19 seconds. Timing each step showed that most model calls take one or two seconds, but a few stall for ten or more, and that a dish nobody sells set off four near-identical searches. Now a model that has not started answering in 2 seconds gets company, from the other provider first, because a stall often hits all of one provider's models. The first to answer wins, and a model that falls silent mid-sentence is replaced. An empty search says which filter was in the way, or that none was, so there is no reason to search again. The same work showed that token counts, and so the published cost, were about three times too high: Gemini repeats its running total in every chunk and the code added them up.

**Running the evals on the backup models alone** (29 of 30 now, 26 at first) found faults Gemini had hidden. An error reported inside a stream skipped the other models and went straight to the rules. A model that ran into its limit after the first of two dishes left half an order. "Anything cheaper?" added the new dish twice and kept the old one. And on a second try at one chat the smallest model added a mutton biryani when a chicken one was named. Once it split the usual budget over three dishes and told the user that no biryani was that cheap. All of these are now put right in code, whichever model answers.

**A later review of the code** found gaps no eval covered, each now fixed and tested:

- "Allergic to mustard and peanuts" lost the peanuts, because the parser expected a known allergen first. It now reads the whole list and reports what it cannot check.
- "Don't cancel my order" cancelled it. Code now works out what "cancel" refers to, and asks if it cannot tell.
- "No, make it two" was taken as a plain no.
- The web app had no way to set a location, so every ETA started from the city centre.

**A full review before submission** tried wordings nobody had tested, mostly against the rule planner, and found 17 gaps. The ones that mattered:

- **Limits and allergies in unusual words were missed**: "under ₹1.5k", "three hundred", "dedh hazaar", "I am celiac", or any allergy in Hindi script. Messages are now normalised before parsing: numbers in words, Devanagari and emoji all become the plain form the parser knows. A misspelt allergen counts as that allergen.
- **"Biryani but no chicken" searched for chicken.** Foods left out are now a filter, not a search word.
- **"Haan" after the model failed was searched for as a dish.** The host now remembers what it offered.
- **Two messages sent at once could lose an allergy**, because both turns saved the chat. Each turn now holds a lease.
- **A made-up `X-Forwarded-For` reset the rate limit.**

To check the fixes on wording they were not written for, 30 new conversations were written before running any of them (`evals/conversations.json`). The first run scored 21 with the rule planner and 25 with Gemini, with no violations. Most rule-planner misses had one cause: everyday words such as "feed" or "grandmother" were searched for as dishes. Now words it cannot place are dropped, and it says so.

A last check on the live site, while Gemini's quota was used up, found one that every eval had missed: "kuch teekha 300 ke andar, moongfali se allergy hai" was previewed at ₹343 and ordered on a yes. The rule planner's allergy list had swallowed "ke andar", and with it the limit. Limits are now read before allergies, and a test reads every limit, allergy and time phrasing together, in every order.

**Reading new wording.** Thirty chats say little about the next user, so 280 single messages were written, half of them kept unseen, and scored slot by slot. The rules read 45% fully right, and missed "peanuts send me to the hospital" as an allergy. Adding phrases one by one would only have fitted the list, so each kind of miss got a general rule in `understand.py` and `normalize.py`:

- An allergen in the same clause as a word for harm or refusal is one to avoid ("gives me hives", "suit nahi karta"), unless the phrase is an idiom ("I'd kill for a prawn curry").
- An amount in an order is a limit, unless it is a minimum, a time, a number in a restaurant's name, or a weight.
- Hinglish has no fixed spelling, so its words are matched by sound: "jyada", "zyaada" and "zyada" are one word.
- An unknown word is only searched for as a dish if it stands next to a known one, or if there is nothing else to go on.
- An allergen that comes up in a story the rules cannot place ("milk and I have a complicated history") gets a question before anything is picked. Only a no means no; any other answer keeps it out. When a model is available it reads the message instead.
- `understand.kind` is the one place that says what an edit asks for, shared by the rule planner and by the choice to ask or act.

Why not fine-tune a model? A few hundred examples would teach it our phrasing, not the user's, and limits must hold even when the model is down or wrong. So the model reads freely and reports what it finds through typed arguments (`exclude_allergens`, `user_said_max_total`, `user_said_max_minutes`), and code enforces the union of what both understood.

Apart from the ₹343 order, no safety rule broke: nothing was ordered without a yes, and no unsafe dish reached a cart. The gaps were in understanding, which is what the LLM planner is for.

## Trade-offs

| We chose | Over | What we gain | What it costs |
|---|---|---|---|
| Genie as a client of the public MCP server | Direct calls to the services | One set of rules for every assistant, and our own app uses the server every time someone orders | An extra HTTP call for each tool |
| Code first, a model when code is unsure | A model for every message | Faster and cheaper, and it works when every model is down | A lot of language code to maintain, and new wording can still get a weak answer |
| A confirmation id checked on the server | Telling the model to wait for a yes | No prompt or injected text can place an order | A preview before every order, and a new one after every change |
| One service for API, MCP, agent and web app | Separate services | One thing to deploy, one place for each rule | The parts cannot be scaled apart |
| Order status worked out from a stored timeline | A worker that moves orders along | Nothing to crash, and a restart loses nothing | It only suits simulated orders. Real kitchens would send events |
| Menus held in memory | A query for each search | Fast searches on a small server | Changes to a menu show within an hour, and a much larger catalogue would not fit |
| Bearer tokens for MCP | OAuth | What the brief asks, and simple to test | A public connector would need OAuth |
| Free hosting and free model plans | Paid ones | Costs nothing to run | A small processor, daily quotas, and a slow first request after a sleep |

## Scaling, and known limits

The service is stateless apart from the database (MCP runs in stateless mode; conversations are rows), so it scales by adding instances. Each instance keeps the menus in memory, about 500 dishes per city here, and reloads them every hour. A much larger catalogue would need full-text and geographic indexes instead.

- Rate limits are per process: by account, by token, and by the address Cloudflare reports (`X-Forwarded-For` can be made up, so it is ignored). With several instances, put them at the proxy or in Redis.
- Migrations run at boot under a database lock. With large tables, run them as a separate deploy step.
- Expired tokens, old test users and old chats are deleted daily by whichever instance gets the lock.
- Live tracking polls the database once a second per open stream, and an open group page every 3 seconds. Postgres LISTEN/NOTIFY would replace that at scale.
- **Try the demo** (`/api/auth/demo`) gives each visitor an account of their own for a day: vegetarian, no peanuts, Bengaluru, ₹500. No two visitors share a cart or a chat, it is rate limited, and the account is deleted after a week.
- `/api/eval/token` is public because the brief requires it. It only creates throwaway users, is rate limited, and its tokens last 24 hours.
- A shared group link lets anyone who has it join. The owner sees every name and dish before ordering.
- The injection filter is a pattern list and can be evaded. It is the outer layer; the rules above do not depend on it.
- MCP auth is a bearer token, as the brief asks. A public connector for Claude or ChatGPT would need full OAuth.
