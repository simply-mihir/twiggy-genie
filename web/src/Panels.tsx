import { useState, type CSSProperties } from "react";
import { finished, pretty, rupees, type Cart, type Group, type Line, type Order } from "./api";
import { DishPhoto } from "./Dish";
import thali from "./thali.webp";
import { useCount, useLeaving } from "./motion";

type CartProps = {
  cart: Cart; group: Group | null; onQuantity: (line: Line, quantity: number) => void;
  onReview: () => void; onShare: () => void; onUnshare: () => void;
};

const lineKey = (i: Line) => i.dish_id + (i.added_by ?? "");

/** Counts to the new sum for the eye; a screen reader gets the sum itself. */
function Sum({ amount }: { amount: number }) {
  const shown = useCount(amount);
  return <span><span aria-hidden="true">{rupees(shown)}</span><span className="sr">{rupees(amount)}</span></span>;
}

export function CartPanel({ cart, group, onQuantity, onReview, onShare, onUnshare }: CartProps) {
  const lines = useLeaving(cart.items, lineKey);
  if (!cart.items.length) {
    return (
      <section aria-label="Cart" className="empty">
        <h2>Cart</h2>
        <img className="plate" src={thali} alt="" width={360} height={360} />
        <p className="muted">Empty for now. Ask Genie for something, or pick a suggestion.</p>
        {group && <Share group={group} onUnshare={onUnshare} />}
      </section>
    );
  }
  return (
    <section aria-label="Cart">
      <h2>{cart.restaurant_name}</h2>
      <p className="muted">About {cart.eta_minutes} min</p>
      {lines.map(({ item: i, leaving }) => (
        <div className={"line" + (leaving ? " leaving" : "")} key={lineKey(i)} inert={leaving}>
          <DishPhoto name={i.name} />
          <span>{i.name}{i.added_by && <em className="by">{i.added_by}</em>}</span>
          <span className="price">{rupees(i.line_total)}</span>
          <Stepper name={i.name} quantity={i.quantity} onChange={(q) => onQuantity(i, q)} />
        </div>
      ))}
      <div className="total"><span>Total</span><Sum amount={cart.total} /></div>
      <Split items={cart.items} mine="You" />
      <button type="button" className="primary wide" onClick={onReview}>Review and order</button>
      {group ? <Share group={group} onUnshare={onUnshare} />
        : <button type="button" className="wide" onClick={onShare}>Order with friends</button>}
    </section>
  );
}

export function Stepper({ name, quantity, onChange, max = 50 }: { name: string; quantity: number; onChange: (q: number) => void; max?: number }) {
  return (
    <div className="stepper">
      <button type="button" aria-label={`One less ${name}`} onClick={() => onChange(quantity - 1)}>−</button>
      <span className="count" key={quantity}>{quantity}</span>
      <button type="button" aria-label={`One more ${name}`} disabled={quantity >= max} onClick={() => onChange(quantity + 1)}>+</button>
    </div>
  );
}

/** Who owes what, once more than one person has ordered. */
export function Split({ items, mine }: { items: Line[]; mine: string }) {
  const owed = new Map<string, number>();
  for (const i of items) owed.set(i.added_by ?? mine, (owed.get(i.added_by ?? mine) ?? 0) + i.line_total);
  if (!items.some((i) => i.added_by)) return null;
  return <p className="muted">{[...owed].map(([who, sum]) => `${who} ${rupees(sum)}`).join(" · ")}</p>;
}

function Share({ group, onUnshare }: { group: Group; onUnshare: () => void }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="share">
      <strong>Order with friends</strong>
      <p className="muted">{group.members.length ? `Joined: ${group.members.join(", ")}` : `Friends can add dishes from ${group.restaurant_name}. Only you can order.`}</p>
      <code>{group.url}</code>
      <div className="row">
        <button type="button" onClick={() => navigator.clipboard.writeText(group.url).then(() => setCopied(true), () => {})}>
          {copied ? "Copied" : "Copy link"}</button>
        <button type="button" onClick={onUnshare}>Close link</button>
      </div>
    </div>
  );
}

const STEPS = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"];

export function OrderPanel({ order, onCancel }: { order: Order; onCancel: () => void }) {
  const reached = order.history.map((h) => h.status);
  const at = Math.max(0, STEPS.indexOf(order.status));
  return (
    <section aria-label="Latest order">
      <h2>Latest order</h2>
      <p className="muted">{order.restaurant_name}, {rupees(order.total)}</p>
      <Split items={order.items} mine="You" />
      <span key={order.status} className={"state" + (order.status === "DELIVERED" ? " ok" : "")}>{pretty(order.status)}</span>
      {order.status !== "CANCELLED" && (
        <div className={"route" + (order.status === "DELIVERED" ? " there" : order.status === "OUT_FOR_DELIVERY" ? " out" : "")} style={{ "--at": at / (STEPS.length - 1) } as CSSProperties} aria-hidden="true">
          <i /><div className="rider"><b /><b /><b /><svg viewBox="0 0 32 24"><g fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
            <circle cx="7" cy="19.5" r="3" /><circle cx="26" cy="19.5" r="3" />
            <path d="M10 19.5h9c.5-5 2-7.5 5-8.5L21.5 4H18M24 11l1.5 5.5M3.5 17c.3-3 2-4.5 4.5-4.5h7.5" /><path d="M4 4h8v6H4z" fill="currentColor" /></g></svg></div>
        </div>
      )}
      {order.status !== "CANCELLED" && (
        <ol className="steps">{STEPS.map((s) => <li key={s} className={(reached.includes(s) ? "done" : "") + (s === order.status && !finished(s) ? " now" : "")}>{pretty(s)}</li>)}</ol>
      )}
      {!finished(order.status) && order.can_cancel && <button type="button" onClick={onCancel}>Cancel order</button>}
    </section>
  );
}
