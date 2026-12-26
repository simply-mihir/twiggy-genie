import { useCallback, useEffect, useState, type FormEvent } from "react";
import { api, messageOf, pretty, rupees, type Dish, type GroupView, type Options } from "./api";
import { DishPhoto } from "./Dish";
import { Split, Stepper } from "./Panels";
import { DietFields } from "./ProfileFields";
import { ThemeToggle } from "./theme";

/** What a friend sees after opening a shared link. No account, and no way to place the order. */
export function GroupPage({ code }: { code: string }) {
  const [group, setGroup] = useState<GroupView>();
  const [options, setOptions] = useState<Options>();
  const [menu, setMenu] = useState<{ dishes: Dish[]; hidden: number }>();
  const [filter, setFilter] = useState("");
  const [error, setError] = useState("");
  const base = `/groups/${code}`;

  const refresh = useCallback(() => api<GroupView>(base).then(setGroup), [base]);
  useEffect(() => {
    refresh().catch((e) => setError(messageOf(e)));
    api<Options>("/options").then(setOptions).catch(() => {});
    const timer = setInterval(() => document.hidden || refresh().catch(() => {}), 3000);
    return () => clearInterval(timer);
  }, [refresh]);

  const joined = !!group?.me, open = !!group?.open;
  useEffect(() => {
    if (joined && open) api<{ dishes: Dish[]; hidden: number }>(`${base}/menu`).then(setMenu).catch((e) => setError(messageOf(e)));
  }, [joined, open, base]);

  async function join(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    setError("");
    try {
      setGroup(await api<GroupView>(`${base}/join`, "POST", { name: f.get("name"), diet: f.get("diet"), allergens: f.getAll("allergens") }));
    } catch (x) { setError(messageOf(x)); }
  }
  async function set(dish: string, quantity: number) {
    setError("");
    try { setGroup(await api<GroupView>(`${base}/items/${dish}`, "PUT", { quantity })); } catch (x) { setError(messageOf(x)); }
  }

  if (!group || !options) return <p className="center" role="alert">{error}</p>;
  const mine = (id: string) => group.items.find((i) => i.mine && i.dish_id === id)?.quantity ?? 0;
  const shown = menu?.dishes.filter((d) => d.name.toLowerCase().includes(filter.trim().toLowerCase())) ?? [];

  return (
    <div className="group">
      <div className="top"><strong className="brand">Twiggy</strong><ThemeToggle /></div>
      <h1>{group.host}'s order from {group.restaurant_name}</h1>
      {!group.open ? (
        <section>
          <p>{group.order_status ? "The order is in. It is now:" : "This group order is closed."}</p>
          {group.order_status && <span className={"state" + (group.order_status === "DELIVERED" ? " ok" : "")}>{pretty(group.order_status)}</span>}
        </section>
      ) : !group.me ? (
        <section>
          <form onSubmit={join} noValidate>
            <p>Add what you want. {group.host} places the order when everyone is done.</p>
            <label>Your name <input name="name" maxLength={24} autoComplete="given-name" required /></label>
            <DietFields allergens={options.allergens} diet="veg" avoid={[]} />
            <button className="primary">Join</button>
          </form>
        </section>
      ) : (
        <section aria-label="Menu">
          <label>Find a dish <input type="search" value={filter} onChange={(e) => setFilter(e.target.value)} /></label>
          {shown.map((d) => (
            <div className="line" key={d.id}>
              <DishPhoto name={d.name} />
              <span>{d.name}<span className="muted dish-note">Spice {d.spice_level}/5, rated {d.rating}</span></span>
              <span className="price">{rupees(d.price)}</span>
              {mine(d.id) ? <Stepper name={d.name} quantity={mine(d.id)} max={5} onChange={(q) => set(d.id, q)} />
                : <div className="stepper"><button type="button" className="add" aria-label={`Add ${d.name}`} onClick={() => set(d.id, 1)}>Add</button></div>}
            </div>
          ))}
          {menu && !shown.length && <p className="muted">Nothing matches.</p>}
          {!!menu?.hidden && <p className="muted">{menu.hidden} dishes are hidden because they don't suit everyone in this order.</p>}
        </section>
      )}
      <p className="error" role="alert">{error}</p>
      {group.me && group.items.length > 0 && (
        <section aria-label="Everyone's dishes">
          <h2>So far</h2>
          {group.items.map((i) => (
            <div className="line" key={i.dish_id + (i.added_by ?? "")}>
              <DishPhoto name={i.name} />
              <span>{i.quantity} × {i.name}<em className="by">{i.mine ? "You" : i.added_by ?? group.host}</em></span>
              <span className="price">{rupees(i.line_total)}</span>
            </div>
          ))}
          <div className="total"><span>Total</span><span>{rupees(group.total)}</span></div>
          <Split items={group.items} mine={group.host} />
        </section>
      )}
    </div>
  );
}
