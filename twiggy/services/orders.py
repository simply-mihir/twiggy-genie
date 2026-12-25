"""Order lifecycle.

The simulator is a schedule written when the order is placed; status is that schedule read against
the clock. There is no worker to crash or scale, every instance agrees, and restarts lose nothing.
"""

import time
from collections import Counter

from sqlalchemy import select

from ..config import settings
from ..db import Dish, Order, User, read, write
from ..errors import TwiggyError
from ..guardrails import check_dish
from ..schemas import CartLine, CartOut, OrderOut, PastOrders
from .catalog import tokens

LIFECYCLE = ("PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED")
CANCELLABLE = ("PLACED", "ACCEPTED")


def create(s, user: User, cart: CartOut, confirmation_id: str, now: float, prep: int) -> Order:
    per_min = settings.sim_seconds_per_minute
    preparing = now + settings.sim_prepare_s
    order = Order(
        user_id=user.id, restaurant_id=cart.restaurant_id, confirmation_id=confirmation_id,
        items=[i.model_dump() for i in cart.items], total=cart.total, address=user.address,
        eta_minutes=cart.eta_minutes, placed_at=now,
        timeline={
            "PLACED": now, "ACCEPTED": now + settings.sim_accept_s, "PREPARING": preparing,
            "OUT_FOR_DELIVERY": preparing + prep * per_min, "DELIVERED": preparing + cart.eta_minutes * per_min,
        },
    )
    s.add(order)
    s.flush()
    return order


def status_at(order: Order, now: float) -> str:
    if order.cancelled_at is not None:
        return "CANCELLED"
    return [st for st in LIFECYCLE if order.timeline[st] <= now][-1]


def order_out(o: Order, now: float | None = None) -> OrderOut:
    now = now or time.time()
    end = o.cancelled_at if o.cancelled_at is not None else now
    history = [{"status": st, "at": o.timeline[st]} for st in LIFECYCLE if o.timeline[st] <= end]
    if o.cancelled_at is not None:
        history.append({"status": "CANCELLED", "at": o.cancelled_at})
    status = status_at(o, now)
    return OrderOut(
        order_id=o.id, status=status, restaurant_id=o.restaurant_id, restaurant_name=o.restaurant.name,
        items=o.items, total=o.total, delivery_address=o.address, eta_minutes=o.eta_minutes,
        placed_at=o.placed_at, history=history, can_cancel=status in CANCELLABLE,
    )


def _find(s, user: User, order_id: str | None, lock: bool = False) -> Order:
    q = select(Order).where(Order.user_id == user.id)
    q = q.where(Order.id == order_id.strip()) if order_id else q.order_by(Order.placed_at.desc()).limit(1)
    order = s.scalar(q.with_for_update(of=Order) if lock else q)
    if not order:
        raise TwiggyError("ORDER_NOT_FOUND", "You have no such order.", 404)
    return order


def track(user: User, order_id: str | None = None) -> OrderOut:
    with read() as s:
        return order_out(_find(s, user, order_id))


def cancel(user: User, order_id: str) -> OrderOut:
    with write() as s:
        order = _find(s, user, order_id, lock=True)
        now = time.time()
        status = status_at(order, now)
        if status not in CANCELLABLE:
            raise TwiggyError("CANNOT_CANCEL", f"The order is {status}. Orders can be cancelled only before "
                              "the kitchen starts preparing.", 409, order_status=status)
        order.cancelled_at = now
        s.flush()
        return order_out(order, now)


def past(user: User, limit: int = 5, restaurant: str = "") -> PastOrders:
    with read() as s:
        rows = list(s.scalars(
            select(Order).where(Order.user_id == user.id, Order.cancelled_at.is_(None))
            .order_by(Order.placed_at.desc()).limit(50)
        ))
        if place := set(tokens(restaurant.replace("'s", ""))):
            rows = [o for o in rows if place <= set(tokens(o.restaurant.name))]
        counts = Counter(i["dish_id"] for o in rows for i in o.items if not i.get("added_by"))
        times = {}  # dish -> how many they usually take
        for o in rows:
            for i in o.items:
                if not i.get("added_by"):
                    times.setdefault(i["dish_id"], Counter())[i["quantity"]] += 1
        usual = []
        often = [dish_id for dish_id, _ in counts.most_common(10)]
        dishes = {d.id: d for d in s.scalars(select(Dish).where(Dish.id.in_(often)))} if often else {}
        for d in map(dishes.get, often):
            # The profile may have changed since that order, so memory is filtered too.
            if d and d.restaurant.is_open and d.restaurant.city == user.city \
                    and not check_dish(d, user.diet, user.allergens):
                usual.append(CartLine(dish_id=d.id, name=f"{d.name} from {d.restaurant.name}", unit_price=d.price,
                                      quantity=(n := times[d.id].most_common(1)[0][0]), line_total=n * d.price, spice_level=d.spice_level))
        return PastOrders(orders=[order_out(o) for o in rows[:limit]], usual=usual[:3])
