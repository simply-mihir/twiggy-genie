// All server text goes through textContent, never innerHTML: menus are third-party data.
const $ = (id) => document.getElementById(id);
const el = (tag, props = {}, ...kids) => {
  const n = Object.assign(document.createElement(tag), props);
  n.append(...kids.filter((k) => k != null));
  return n;
};
const rupees = (n) => "₹" + n.toLocaleString("en-IN");
const pretty = (s) => s.replaceAll("_", " ").toLowerCase().replace(/^./, (c) => c.toUpperCase());

let me, options, conversation = null, busy = false, orderStream = null, signingUp = false;

async function api(path, method = "GET", body) {
  const r = await fetch("/api" + path, {
    method, headers: body ? { "Content-Type": "application/json" } : {}, body: body && JSON.stringify(body),
  });
  const data = r.status === 204 ? null : await r.json().catch(() => ({}));
  if (!r.ok) throw Object.assign(new Error(data?.error?.message || "Twiggy did not respond. Try again."), { status: r.status });
  return data;
}

// --- account ---
const DIETS = { veg: "Vegetarian", eggetarian: "Vegetarian + egg", jain: "Jain", nonveg: "Non-vegetarian" };

function profileFields(p = { diet: "veg", allergens: [], city: "Bengaluru", address: "", budget: 500, name: "" }) {
  const select = (name, pairs, value) => el("select", { name }, ...pairs.map(([v, t]) => el("option", { value: v, textContent: t, selected: v === value })));
  return [
    el("label", {}, "Name", el("input", { name: "name", value: p.name, maxLength: 80, autocomplete: "name" })),
    el("label", {}, "City", select("city", options.cities.map((c) => [c, c]), p.city)),
    el("label", {}, "Delivery address", el("input", { name: "address", value: p.address, maxLength: 300, autocomplete: "street-address" })),
    el("label", {}, "Diet", select("diet", Object.entries(DIETS), p.diet)),
    el("fieldset", {}, el("legend", { textContent: "Allergies" }), ...options.allergens.map((a) =>
      el("label", {}, el("input", { type: "checkbox", name: "allergens", value: a, checked: p.allergens.includes(a) }), pretty(a)))),
    el("label", {}, "Usual budget per order (₹)", el("input", { name: "budget", type: "number", min: 1, max: 100000, value: p.budget })),
  ];
}
function readForm(form) {
  const f = new FormData(form), out = Object.fromEntries(f);
  if ("diet" in out) { out.allergens = f.getAll("allergens"); out.budget = Number(out.budget) || null; }
  return out;
}

$("auth-switch").onclick = () => {
  signingUp = !signingUp;
  $("signup-fields").hidden = !signingUp;
  $("signup-fields").replaceChildren(...(signingUp ? profileFields() : []));
  $("auth-form").querySelector(".primary").textContent = signingUp ? "Create account" : "Log in";
  $("auth-form").password.autocomplete = signingUp ? "new-password" : "current-password";
  $("auth-switch").textContent = signingUp ? "Have an account? Log in" : "New here? Create an account";
};
$("auth-form").onsubmit = async (e) => {
  e.preventDefault();
  const err = e.target.querySelector(".error");
  err.textContent = "";
  try { me = await api(signingUp ? "/auth/signup" : "/auth/login", "POST", readForm(e.target)); enter(); }
  catch (x) { err.textContent = x.message; }
};
$("logout").onclick = async () => { await api("/auth/logout", "POST"); location.reload(); };

$("open-profile").onclick = async () => {
  $("profile-fields").replaceChildren(...profileFields(me));
  $("mcp-url").textContent = options.mcp_url;
  $("new-token").hidden = true;
  $("profile").showModal();
  showTokens();
};
$("close-profile").onclick = () => $("profile").close();
$("profile-form").onsubmit = async (e) => {
  e.preventDefault();
  const err = e.target.querySelector(".error");
  err.textContent = "";
  try { me = await api("/me", "PUT", readForm(e.target)); showWho(); suggest(); refreshCart(); $("profile").close(); }
  catch (x) { err.textContent = x.message; }
};
$("make-token").onclick = async () => {
  const { token } = await api("/tokens", "POST", { label: "MCP client" });
  $("new-token").hidden = false;
  $("new-token").querySelector("code").textContent = token;
  showTokens();
};
async function showTokens() {
  const list = await api("/tokens");
  $("tokens").replaceChildren(...list.map((t) => el("li", {},
    `${t.label}, expires ${new Date(t.expires_at * 1000).toLocaleDateString("en-IN")}`,
    el("button", { type: "button", textContent: "Revoke", onclick: async () => { await api("/tokens/" + t.id, "DELETE"); showTokens(); } }))));
}

// --- cart and order panels ---
async function refreshCart() { renderCart(await api("/cart")); }
function renderCart(cart) {
  const box = $("cart");
  if (!cart.items.length) {
    return box.replaceChildren(el("h2", { textContent: "Cart" }), el("p", { className: "muted", textContent: "Empty for now. Ask Genie for something, or pick a suggestion." }));
  }
  const set = (id, q) => async () => {
    try { renderCart(await api("/cart/items/" + id, "PUT", { quantity: q })); } catch (x) { note(x.message); }
  };
  box.replaceChildren(
    el("h2", { textContent: cart.restaurant_name }),
    el("p", { className: "muted", textContent: `About ${cart.eta_minutes} min` }),
    ...cart.items.map((i) => el("div", { className: "line" },
      el("span", { textContent: i.name }), el("span", { className: "price", textContent: rupees(i.line_total) }),
      el("div", { className: "stepper" },
        el("button", { type: "button", textContent: "−", ariaLabel: `One less ${i.name}`, onclick: set(i.dish_id, i.quantity - 1) }),
        el("span", { textContent: i.quantity }),
        el("button", { type: "button", textContent: "+", ariaLabel: `One more ${i.name}`, onclick: set(i.dish_id, i.quantity + 1) })))),
    el("div", { className: "total" }, el("span", { textContent: "Total" }), el("span", { textContent: rupees(cart.total) })),
    el("button", { type: "button", className: "primary", textContent: "Review and order", style: "width:100%;margin-top:.8rem", onclick: () => send("checkout") }),
  );
}

const STEPS = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"];
const NEWS = { ACCEPTED: "accepted your order", PREPARING: "is cooking your food", OUT_FOR_DELIVERY: "has sent your order out", DELIVERED: "has delivered your order. Enjoy!" };
function renderOrder(o) {
  $("order").hidden = false;
  const reached = o.history.map((h) => h.status);
  const live = !["DELIVERED", "CANCELLED"].includes(o.status);
  $("order").replaceChildren(...[
    el("h2", { textContent: "Latest order" }),
    el("p", { className: "muted", textContent: `${o.restaurant_name}, ${rupees(o.total)}` }),
    el("span", { className: "state" + (o.status === "DELIVERED" ? " ok" : ""), textContent: pretty(o.status) }),
    o.status === "CANCELLED" ? null : el("ol", { className: "steps" }, ...STEPS.map((s) => el("li", { className: reached.includes(s) ? "done" : "", textContent: pretty(s) }))),
    live && o.can_cancel ? el("button", { type: "button", textContent: "Cancel order", onclick: async () => {
      try { renderOrder(await api(`/orders/${o.order_id}/cancel`, "POST")); } catch (x) { note(x.message); }
    } }) : null].filter(Boolean));
}
function follow(order) {
  renderOrder(order);
  orderStream?.close();
  if (["DELIVERED", "CANCELLED"].includes(order.status)) return;
  let last = order.status;
  orderStream = new EventSource(`/api/orders/${order.order_id}/events`);
  orderStream.onmessage = (e) => {
    const o = JSON.parse(e.data);
    renderOrder(o);
    if (o.status !== last && NEWS[o.status]) note(`${o.restaurant_name} ${NEWS[o.status]}`);
    last = o.status;
    if (["DELIVERED", "CANCELLED"].includes(o.status)) orderStream.close();
  };
}

// --- chat ---
const log = $("log");
const toEnd = () => { log.scrollTop = log.scrollHeight; };
function note(text) { log.append(el("div", { className: "msg update", textContent: text })); toEnd(); }
const TOOL = { search_restaurants: "Searched restaurants", get_menu: "Read a menu", add_to_cart: "Added to cart", update_cart_item: "Changed the cart",
  view_cart: "Checked the cart", preview_order: "Previewed the order", place_order: "Placed the order", track_order: "Checked the order",
  cancel_order: "Cancelled the order", get_past_orders: "Looked at past orders" };
const argText = (a) => Object.entries(a).map(([k, v]) => `${k.replaceAll("_", " ")} ${Array.isArray(v) ? v.join(", ") : v}`).join(", ");

async function send(text) {
  text = text.trim();
  if (!text || busy) return;
  busy = true;
  $("chips").replaceChildren();
  log.querySelectorAll(".confirm").forEach((n) => n.remove());
  $("message").value = "";
  log.append(el("div", { className: "msg user", textContent: text }));
  const steps = el("ul"), summary = el("summary", { textContent: "" });
  const trace = el("details", { className: "trace", hidden: true }, summary, steps);
  const body = el("div", { className: "typing" });
  const bubble = el("div", { className: "msg genie" }, trace, body);
  log.append(bubble);
  toEnd();
  let ask = false, reply = "";
  try {
    const r = await fetch("/api/chat", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ message: text, conversation_id: conversation }) });
    if (r.status === 401) return location.reload();
    if (!r.ok) throw new Error((await r.json()).error?.message);
    const reader = r.body.pipeThrough(new TextDecoderStream()).getReader();
    let buffer = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += value;
      const parts = buffer.split("\n\n");
      buffer = parts.pop();
      for (const p of parts) if (p.startsWith("data: ")) handle(JSON.parse(p.slice(6)));
      toEnd();
    }
  } catch (x) {
    body.textContent = reply + (reply ? "\n\n" : "") + (x.message || "The connection dropped. Check the order panel before trying again.");
  } finally {
    body.classList.remove("typing");
    busy = false;
  }
  if (ask) {
    bubble.append(el("div", { className: "confirm" },
      el("button", { type: "button", className: "primary", textContent: "Yes, place it", onclick: () => send("yes") }),
      el("button", { type: "button", textContent: "No", onclick: () => send("no") })));
    toEnd();
  }
  speak(reply);
  $("message").focus({ preventScroll: true });

  function handle(e) {
    if (e.type === "meta") conversation = e.conversation_id;
    if (e.type === "delta") { reply += e.text; body.classList.remove("typing"); body.textContent = reply; ask = /\(yes \/ no\)\s*$/.test(reply); }
    if (e.type === "replace") { reply = e.text; body.textContent = reply; body.classList.toggle("typing", !reply); }
    if (e.type === "tool") {
      trace.hidden = false;
      const args = argText(e.args);
      steps.append(el("li", { className: e.ok ? "" : "bad", textContent: `${TOOL[e.name] || e.name}${args ? ` (${args})` : ""}: ${e.summary}` }));
      summary.textContent = `${steps.children.length} step${steps.children.length > 1 ? "s" : ""}: ${(TOOL[e.name] || e.name).toLowerCase()}`;
    }
    if (e.type === "cart") renderCart(e.cart);
    if (e.type === "order") follow(e.order);
    if (e.type === "error") body.textContent = reply + (reply ? "\n\n" : "") + e.message;
  }
}
$("composer").onsubmit = (e) => { e.preventDefault(); send($("message").value); };
$("new-chat").onclick = () => { conversation = null; log.replaceChildren(); suggest(); };

async function suggest() {
  const s = await api("/suggestions");
  if (!log.children.length) log.append(el("div", { className: "msg genie", textContent: `${s.greeting}${me.name ? ", " + me.name : ""}! What are you in the mood for?` }));
  $("chips").replaceChildren(...s.ideas.map((i) => el("button", { type: "button", textContent: i, onclick: () => send(i) })));
}

// --- voice ---
const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
if (Recognition) {
  const rec = new Recognition();
  rec.lang = "en-IN";
  rec.interimResults = true;
  let on = false;
  const mark = (v) => { on = v; $("mic").setAttribute("aria-pressed", v); };
  $("mic").hidden = false;
  $("mic").onclick = () => { if (on) return rec.stop(); window.speechSynthesis?.cancel(); $("speak").checked = true; try { rec.start(); mark(true); } catch { mark(false); } };
  rec.onresult = (e) => {
    const said = [...e.results].map((r) => r[0].transcript).join("");
    $("message").value = said;
    if (e.results[e.results.length - 1].isFinal) send(said);
  };
  rec.onerror = (e) => { mark(false); if (e.error === "not-allowed") note("Allow the microphone in your browser to speak your order."); };
  rec.onend = () => mark(false);
}
if (window.speechSynthesis) $("speak-label").hidden = false;
function speak(text) {
  if (!text || !window.speechSynthesis || !$("speak").checked) return;
  speechSynthesis.cancel();
  const u = new SpeechSynthesisUtterance(text.replaceAll("₹", "rupees ").replace("(yes / no)", "").replaceAll("•", ""));
  u.lang = "en-IN";
  speechSynthesis.speak(u);
}

// --- start ---
function showWho() { $("who").textContent = [DIETS[me.diet], me.allergens.length ? "no " + me.allergens.map((a) => a.replace("_", " ")).join(", ") : null, me.city].filter(Boolean).join(" · "); }
async function enter() {
  $("auth").hidden = true;
  $("app").hidden = false;
  showWho();
  refreshCart();
  suggest();
  const { orders } = await api("/orders");
  if (orders.length) follow(orders[0]);
}
options = await api("/options");
try { me = await api("/me"); await enter(); } catch (x) { if (x.status !== 401) console.error(x); if (!me) $("auth").hidden = false; }
