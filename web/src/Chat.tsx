import { useCallback, useEffect, useImperativeHandle, useRef, useState, type CSSProperties, type Ref } from "react";
import { api, ApiError, chat, messageOf, rupees, type Cart, type Group, type Order, type Preview, type Profile, type Starters } from "./api";
import { DishPhoto, photoOf } from "./Dish";
import { Genie, Lamp } from "./Genie";
import { canSpeak, speak, useListening } from "./voice";

type Step = { text: string; label: string; ok: boolean };
type Message = { id: number; from: "user" | "genie" | "update"; text: string; steps: Step[]; working?: boolean; ask?: boolean; fixes?: string[]; preview?: Preview };
export type ChatHandle = { send: (text: string) => void; note: (text: string) => void; restart: () => void };
type Props = {
  me: Profile; onCart: (c: Cart) => void; onOrder: (o: Order) => void; onGroup: (g: Group) => void; ref: Ref<ChatHandle>;
};

const TOOL: Record<string, string> = {
  search_restaurants: "Searched restaurants", get_menu: "Read a menu", add_to_cart: "Added to cart", update_cart_item: "Changed the cart",
  view_cart: "Checked the cart", preview_order: "Previewed the order", place_order: "Placed the order", track_order: "Checked the order",
  cancel_order: "Cancelled the order", get_past_orders: "Looked at past orders", start_group_order: "Made a group link",
};
const describe = (args: Record<string, unknown>) =>
  Object.entries(args).map(([k, v]) => `${k.replaceAll("_", " ")} ${Array.isArray(v) ? v.join(", ") : v}`).join(", ");

let nextId = 1;
const message = (from: Message["from"], text: string, extra: Partial<Message> = {}): Message => ({ id: nextId++, from, text, steps: [], ...extra });
/** Where the order is listed in the text, the card goes instead: what stands before it, and what comes after. */
function around(text: string, p: Preview): [string, string] {
  const lines = text.split("\n"), from = lines.indexOf(p.restaurant_name);
  const to = lines.findIndex((l, i) => i > from && l.startsWith("Total ₹"));
  if (from < 0 || to < 0) return ["", text];
  return [lines.slice(0, from).join("\n").trim(), lines.slice(to + 1).join("\n").trim()];
}

function PreviewCard({ order }: { order: Preview }) {
  return (
    <div className="card" role="group" aria-label={`Order from ${order.restaurant_name}`}>
      <div className="card-head"><strong>{order.restaurant_name}</strong><span className="muted">about {order.eta_minutes} min</span></div>
      <ul>
        {order.items.map((i, n) => (
          <li key={i.dish_id + (i.added_by ?? "")} style={{ animationDelay: `${Math.min(n, 6) * 70}ms` }}>
            <DishPhoto name={i.name} />
            <span>{i.quantity} × {i.name}{i.added_by && <em className="by">{i.added_by}</em>}</span>
            <span className="price">{rupees(i.line_total)}</span>
          </li>
        ))}
      </ul>
      <div className="total"><span>Total</span><span>{rupees(order.total)}</span></div>
      <p className="muted">To {order.delivery_address}</p>
    </div>
  );
}

/** Only an idea that names one dish has a photo. "Biryani" could be anybody's, and "vada pav for two" is a vada pav. */
export const pictured = (idea: string) => photoOf(idea.replace(/ (?:for|under|in|from) .*$/, ""));
function Idea({ text, idea, onPick, n }: { text: string; idea: string; onPick: () => void; n: number }) {
  const src = pictured(idea);
  return (
    <button type="button" className={src ? "pictured" : undefined} style={{ "--i": n } as CSSProperties} onClick={onPick}>
      {src && <img className="dish" src={src} alt="" width={160} height={160} />}{text}
    </button>
  );
}

const SAVED = "twiggy-conversation";

export function Chat({ me, onCart, onOrder, onGroup, ref }: Props) {
  const [messages, setMessages] = useState<Message[]>([]);
  const [starters, setStarters] = useState<Starters>();
  const [draft, setDraft] = useState("");
  const [aloud, setAloud] = useState(false);
  const [busy, setBusy] = useState(false);
  const conversation = useRef<string | null>(sessionStorage.getItem(SAVED));
  const [resuming, setResuming] = useState(!!conversation.current); // no greeting that the old chat would replace a moment later
  const working = useRef(false);
  const aloudNow = useRef(false);
  aloudNow.current = aloud;
  const log = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLInputElement>(null);

  const note = useCallback((text: string) => setMessages((m) => [...m, message("update", text)]), []);

  useEffect(() => {
    let current = true;
    api<Starters>("/suggestions").then((s) => current && setStarters(s)).catch(() => {});
    return () => { current = false; };
  }, [me]);

  // Pick the chat up again after a refresh.
  useEffect(() => {
    const id = conversation.current;
    if (!id) return;
    let current = true;
    api<{ messages: { role: string; content: string }[]; awaiting_yes: boolean }>(`/conversations/${id}`).then((c) => {
      if (!current) return;
      const old = c.messages.map((m) => message(m.role === "user" ? "user" : "genie", m.content));
      if (old.length) old[old.length - 1].ask = c.awaiting_yes;
      setMessages((now) => (now.some((m) => m.from !== "update") ? now : [...old, ...now]));
    }).catch(() => { conversation.current = null; sessionStorage.removeItem(SAVED); }).finally(() => current && setResuming(false));
    return () => { current = false; };
  }, []);

  useEffect(() => {
    const box = log.current!, down = () => box.scrollTo?.({ top: box.scrollHeight });
    down();
    if (typeof ResizeObserver === "undefined") return;
    const sizes = new ResizeObserver(down); // on a phone the cart takes room from the chat when it fills
    sizes.observe(box);
    return () => sizes.disconnect();
  }, [messages]);

  async function send(raw: string) {
    const text = raw.trim();
    if (!text || working.current) return;
    working.current = true;
    setBusy(true);
    setDraft("");
    const reply = message("genie", "", { working: true });
    setMessages((m) => [...m.map((x) => ({ ...x, ask: false, fixes: undefined })), message("user", text), reply]);
    const change = (f: (m: Message) => Partial<Message>) => setMessages((all) => all.map((m) => (m.id === reply.id ? { ...m, ...f(m) } : m)));
    let said = "";
    const show = (next: string) => { said = next; change(() => ({ text: next, working: !next })); };
    try {
      await chat(text, conversation.current, (e) => {
        switch (e.type) {
          case "meta": conversation.current = e.conversation_id; sessionStorage.setItem(SAVED, e.conversation_id); break;
          case "delta": show(said + e.text); break;
          case "replace": show(e.text); break;
          case "preview": change(() => ({ preview: e.preview })); break;
          case "ask": change(() => ({ ask: true })); break;
          case "fixes": change(() => ({ fixes: e.replies })); break;
          case "cart": onCart(e.cart); break;
          case "order": onOrder(e.order); break;
          case "group": onGroup(e.group); break;
          case "error": show([said, e.message].filter(Boolean).join("\n\n")); break;
          case "tool": {
            const done = TOOL[e.name] ?? e.name, label = e.ok ? done : `${done}: not yet`, args = describe(e.args);
            change((m) => ({ steps: [...m.steps, { label, ok: e.ok, text: `${label}${args && ` (${args})`}: ${e.summary}` }] }));
          }
        }
      });
    } catch (x) {
      if (x instanceof ApiError && x.status === 401) return location.reload();
      const why = x instanceof ApiError ? messageOf(x) : "The connection dropped. Check the order panel before trying again.";
      show([said, why].filter(Boolean).join("\n\n"));
    }
    change(() => ({ working: false }));
    working.current = false;
    setBusy(false);
    if (aloudNow.current) speak(said);
    input.current?.focus({ preventScroll: true });
  }

  const voice = useListening((text, final) => { setDraft(text); if (final) send(text); }, note);

  useImperativeHandle(ref, () => ({
    send, note,
    restart: () => {
      if (working.current) return;
      conversation.current = null;
      sessionStorage.removeItem(SAVED);
      setMessages([]);
    },
  }));

  const started = messages.some((m) => m.from !== "update"), welcome = !started && !resuming && starters;
  const greeted = useRef(false); // once shown, the genie stays, so that he can go back into his lamp
  greeted.current ||= !!welcome;
  return (
    <section className={"chat" + (started ? "" : " new")} aria-label="Chat with Genie">
      {greeted.current && <Genie here={!started} reading={!!draft} />}
      <div className="log" ref={log} role="log" aria-live="polite">
        {welcome && (
          <div className="hello">{welcome.greeting.replace("?", "")}{me.name && `, ${me.name}`}{welcome.greeting.endsWith("?") ? "?" : "!"} {welcome.reason} What are you in the mood for?</div>
        )}
        {messages.map((m) => {
          const [before, rest] = m.preview ? around(m.text, m.preview) : ["", m.text];
          return (
          <div key={m.id} className={`msg ${m.from}${m.working ? " working" : ""}`}>
            {m.working && m.steps.length > 0 && (
              <ol className="live">{m.steps.map((s, i) => <li key={i} className={s.ok ? "" : "bad"}>{s.label}</li>)}</ol>
            )}
            {!m.working && m.steps.length > 0 && (
              <details className="trace">
                <summary>{m.steps.length} step{m.steps.length > 1 && "s"}: {m.steps[m.steps.length - 1].label.toLowerCase()}</summary>
                <ul>{m.steps.map((s, i) => <li key={i} className={s.ok ? "" : "bad"}>{s.text}</li>)}</ul>
              </details>
            )}
            {m.working ? <div className="typing"><Lamp />Genie is working on it<i /><i /><i /></div> : <>
              {before && <div>{before}</div>}
              {m.preview && <PreviewCard order={m.preview} />}
              <div>{rest}</div>
            </>}
            {m.ask && !busy && (
              <div className="confirm">
                <button type="button" className="primary" onClick={() => send("yes")}>Yes, place it</button>
                <button type="button" onClick={() => send("no")}>No</button>
              </div>
            )}
            {m.fixes && !busy && (
              <div className="fixes" role="group" aria-label="Change it to">
                {m.fixes.map((f) => <button key={f} type="button" onClick={() => send(f)}>{f}</button>)}
              </div>
            )}
          </div>
          );
        })}
      </div>
      {welcome && (
        <div className="chips">
          {welcome.usual && <Idea n={0} text={`My usual: ${welcome.usual}`} idea={welcome.usual} onPick={() => send("my usual")} />}
          {welcome.ideas.map((i, n) => <Idea key={i} n={n + 1} text={i} idea={i} onPick={() => send(i)} />)}
        </div>
      )}
      <form className="composer" onSubmit={(e) => { e.preventDefault(); send(draft); }}>
        {voice.supported && (
          <button type="button" className="icon mic" aria-label="Speak your order" aria-pressed={voice.listening}
            onClick={() => { setAloud(true); voice.toggle(); }}>
            <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
              <rect x="9" y="3" width="6" height="11" rx="3" /><path d="M5 11a7 7 0 0 0 14 0M12 18v3" /></svg>
          </button>
        )}
        <input ref={input} value={draft} onChange={(e) => setDraft(e.target.value)} maxLength={1000} autoComplete="off"
          placeholder={voice.listening ? "Listening…" : "Something spicy under ₹300, no peanuts"} aria-label="Message" />
        {canSpeak && (
          <button type="button" className="icon" aria-label="Read replies aloud" aria-pressed={aloud}
            onClick={() => { if (aloud) speechSynthesis.cancel(); setAloud(!aloud); }}>
            <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d="M4 9v6h4l5 4V5L8 9H4Z" />{aloud ? <path d="M16.5 9a4 4 0 0 1 0 6M19 6.5a8 8 0 0 1 0 11" /> : <path d="m17 9.5 5 5m0-5-5 5" />}</svg>
          </button>
        )}
        <button className="primary" disabled={busy}>Send</button>
      </form>
    </section>
  );
}
