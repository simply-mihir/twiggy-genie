import { useState } from "react";
import { finished, pretty, rupees, type Cart, type Group, type Line, type Order } from "./api";

type CartProps = {
  cart: Cart; group: Group | null; onQuantity: (line: Line, quantity: number) => void;
  onReview: () => void; onShare: () => void; onUnshare: () => void;
};

export function CartPanel({ cart, group, onQuantity, onReview, onShare, onUnshare }: CartProps) {
  if (!cart.items.length) {
    return (
      <section aria-label="Cart">
        <h2>Cart</h2>
        <p className="muted">Empty for now. Ask Genie for something, or pick a suggestion.</p>
        {group && <Share group={group} onUnshare={onUnshare} />}
      </section>
    );
  }
  return (
    <section aria-label="Cart">
      <h2>{cart.restaurant_name}</h2>
      <p className="muted">About {cart.eta_minutes} min</p>
      {cart.items.map((i) => (
        <div className="line" key={i.dish_id + (i.added_by ?? "")}>
          <span>{i.name}{i.added_by && <em className="by">{i.added_by}</em>}</span>
          <span className="price">{rupees(i.line_total)}</span>
          <Stepper name={i.name} quantity={i.quantity} onChange={(q) => onQuantity(i, q)} />
        </div>
      ))}
      <div className="total"><span>Total</span><span>{rupees(cart.total)}</span></div>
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
      <span>{quantity}</span>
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
  return (
    <section aria-label="Latest order">
      <h2>Latest order</h2>
      <p className="muted">{order.restaurant_name}, {rupees(order.total)}</p>
      <Split items={order.items} mine="You" />
      <span className={"state" + (order.status === "DELIVERED" ? " ok" : "")}>{pretty(order.status)}</span>
      {order.status !== "CANCELLED" && (
        <ol className="steps">{STEPS.map((s) => <li key={s} className={reached.includes(s) ? "done" : ""}>{pretty(s)}</li>)}</ol>
      )}
      {!finished(order.status) && order.can_cancel && <button type="button" onClick={onCancel}>Cancel order</button>}
    </section>
  );
}
