import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError, finished, messageOf, type Cart, type Group, type Options, type Order, type Profile } from "./api";
import { Auth } from "./Auth";
import { CartPanel, OrderPanel } from "./Panels";
import { Chat, type ChatHandle } from "./Chat";
import { ProfileDialog } from "./ProfileDialog";
import { DIETS } from "./ProfileFields";
import { photoOf } from "./Dish";
import { ThemeToggle } from "./theme";
import { plates, toCart, toScooter, turn, type Spot } from "./motion";

const EMPTY: Cart = { restaurant_name: null, items: [], total: 0, eta_minutes: null };
const NEWS: Record<string, string> = {
  ACCEPTED: "accepted your order", PREPARING: "is cooking your food",
  OUT_FOR_DELIVERY: "has sent your order out", DELIVERED: "has delivered your order. Enjoy!",
};

export function App() {
  const [options, setOptions] = useState<Options>();
  const [me, setMe] = useState<Profile | null>();
  const [error, setError] = useState("");

  useEffect(() => {
    api<Options>("/options").then(setOptions).catch((e) => setError(messageOf(e)));
    api<Profile>("/me").then(setMe).catch((e) => (e instanceof ApiError && e.status === 401 ? setMe(null) : setError(messageOf(e))));
  }, []);

  if (error) return <p className="center" role="alert">{error}</p>;
  if (!options || me === undefined) return null;
  return me ? <Home key={me.id} me={me} setMe={setMe} options={options} /> : <Auth options={options} onDone={(p) => turn(() => setMe(p))} />;
}

function Home({ me, setMe, options }: { me: Profile; setMe: (p: Profile) => void; options: Options }) {
  const [cart, setCart] = useState(EMPTY);
  const [order, setOrder] = useState<Order>();
  const [group, setGroup] = useState<Group | null>(null);
  const [profileOpen, setProfileOpen] = useState(false);
  const chat = useRef<ChatHandle>(null);
  const note = useCallback((text: string) => chat.current?.note(text), []);

  const refresh = useCallback(async () => {
    try {
      const [c, g] = await Promise.all([api<Cart>("/cart"), api<Group | null>("/groups/mine")]);
      setCart(c);
      setGroup(g);
    } catch { /* the next refresh will catch up */ }
  }, []);

  useEffect(() => {
    refresh();
    api<{ orders: Order[] }>("/orders").then(({ orders }) => orders[0] && setOrder(orders[0])).catch(() => {});
    // The cart can change elsewhere: another tab, Claude, or a friend.
    window.addEventListener("focus", refresh);
    return () => window.removeEventListener("focus", refresh);
  }, [refresh]);

  const sharing = !!group;
  useEffect(() => {
    if (!sharing) return;
    const timer = setInterval(() => document.hidden || refresh(), 3000);
    return () => clearInterval(timer);
  }, [sharing, refresh]);

  // Live tracking: the server pushes each status change.
  const orderId = order?.order_id;
  useEffect(() => {
    if (!order || finished(order.status)) return;
    let last = order.status;
    const source = new EventSource(`/api/orders/${order.order_id}/events`);
    source.onmessage = (e) => {
      const o: Order = JSON.parse(e.data);
      setOrder(o);
      if (o.status !== last && NEWS[o.status]) note(`${o.restaurant_name} ${NEWS[o.status]}`);
      last = o.status;
      if (finished(o.status)) source.close();
    };
    return () => source.close();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- one stream per order, not one per status
  }, [orderId, note]);

  // What Genie does to the cart can be seen: a dish flies in from the chat, and an order leaves on the scooter.
  const was = useRef(cart), cargo = useRef<Spot[]>([]);
  was.current = cart;
  const fill = useCallback((next: Cart) => {
    const before = new Map(was.current.items.map((i) => [i.dish_id + (i.added_by ?? ""), i.quantity]));
    const more = next.items.filter((i) => i.quantity > (before.get(i.dish_id + (i.added_by ?? "")) ?? 0)).flatMap((i) => photoOf(i.name) ?? []);
    cargo.current = next.items.length ? [] : plates();
    was.current = next;
    setCart(next);
    if (more.length) requestAnimationFrame(() => toCart(more));
  }, []);
  const placed = (o: Order) => {
    const load = o.order_id === orderId ? [] : cargo.current;
    cargo.current = [];
    setOrder(o);
    refresh();
    if (load.length) requestAnimationFrame(() => toScooter(load));
  };

  const attempt = async (work: () => Promise<void>) => { try { await work(); } catch (e) { note(messageOf(e)); } };

  return (
    <div className="app">
      <header>
        <strong className="brand">Twiggy</strong>
        <span className="who">{[DIETS[me.diet], me.allergens.length > 0 && "no " + me.allergens.map((a) => a.replace("_", " ")).join(", "),
          me.area ? `${me.area}, ${me.city}` : me.city].filter(Boolean).join(" · ")}</span>
        <ThemeToggle />
        <button type="button" className="quiet" onClick={() => chat.current?.restart()}>New chat</button>
        <button type="button" className="quiet" onClick={() => setProfileOpen(true)}>Profile</button>
      </header>
      <main>
        <Chat ref={chat} me={me} onCart={fill} onOrder={placed} onGroup={setGroup} />
        <aside>
          <CartPanel cart={cart} group={group}
            onQuantity={(line, quantity) => attempt(async () =>
              setCart(await api<Cart>(`/cart/items/${line.dish_id}`, "PUT", { quantity, added_by: line.added_by ?? "" })))}
            onReview={() => chat.current?.send("checkout")}
            onShare={() => attempt(async () => setGroup(await api<Group>("/groups", "POST")))}
            onUnshare={() => attempt(async () => { await api("/groups/mine", "DELETE"); setGroup(null); })} />
          {order && <OrderPanel key={order.order_id} order={order} onCancel={() => attempt(async () =>
            setOrder(await api<Order>(`/orders/${order.order_id}/cancel`, "POST")))} />}
        </aside>
      </main>
      {profileOpen && <ProfileDialog me={me} options={options} onClose={() => setProfileOpen(false)}
        onSaved={(p) => { setMe(p); refresh(); setProfileOpen(false); }} />}
    </div>
  );
}
