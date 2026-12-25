"""Cart, preview and order placement: the only code that can create an order.

preview() -> confirmation bound to (user, exact cart, address, total) -> place()
"""

import hashlib
import json
import secrets
import time

from sqlalchemy import insert, select, update

from ..config import settings
from ..db import Cart, CartItem, Confirmation, Dish, Group, Order, User, read, write
from ..errors import TwiggyError
from ..geo import travel_minutes
from ..guardrails import ALLERGENS, check_dish, stricter_diet
from ..schemas import CartLine, CartOut, OrderOut, PreviewOut
from . import orders


def _lock_cart(s, user_id: str) -> Cart:
    return s.scalar(select(Cart).where(Cart.user_id == user_id).with_for_update())


def _lock(s, user_id: str) -> tuple[Cart, User]:
    """The cart, locked, and its owner as they are now. Both rows are locked, so a wait for the cart cannot leave us with
    an older profile: Postgres reads a locked row again after waiting, but not one that was only joined."""
    return s.execute(select(Cart, User).join(User, User.id == Cart.user_id).where(Cart.user_id == user_id)
                     .with_for_update(key_share=True)).one()._tuple()


def _cart_out(items: list[CartItem], user: User) -> CartOut:
    if not items:
        return CartOut(restaurant_id=None, restaurant_name=None, items=[], total=0, eta_minutes=None)
    r = items[0].dish.restaurant
    lines = [
        CartLine(dish_id=i.dish_id, name=i.dish.name, unit_price=i.dish.price, quantity=i.quantity,
                 line_total=i.dish.price * i.quantity, spice_level=i.dish.spice_level,
                 added_by=i.member.name if i.member else None)
        for i in items
    ]
    eta = max(i.dish.prep_minutes for i in items) + travel_minutes((r.lat, r.lng), (user.lat, user.lng))
    return CartOut(restaurant_id=r.id, restaurant_name=r.name, items=lines, total=sum(x.line_total for x in lines),
                   eta_minutes=eta)


def _assert_orderable(dish: Dish, user: User, diet: str, allergens: set[str]) -> None:
    """The guardrail gate. Runs on add, again on preview and again on place."""
    reasons = check_dish(dish, diet, allergens, user.diet)
    if reasons:
        code = "ALLERGEN_BLOCKED" if reasons[0]["rule"] == "allergen" else "DIET_BLOCKED"
        raise TwiggyError(code, f"{dish.name} {'; '.join(r['message'] for r in reasons)}. It cannot be ordered.",
                          422, dish_id=dish.id)
    r = dish.restaurant
    if not r.is_open:
        raise TwiggyError("RESTAURANT_CLOSED", f"{r.name} is closed and cannot take orders.", 409)
    if r.city != user.city:
        raise TwiggyError("NOT_DELIVERABLE", f"{r.name} is in {r.city}; your address is in {user.city}.", 409)


def end_group(s, user_id: str, order_id: str | None = None, keep_restaurant: str = "") -> None:
    s.execute(update(Group).where(Group.user_id == user_id, Group.closed_at.is_(None), Group.restaurant_id != keep_restaurant)
              .values(closed_at=time.time(), order_id=order_id))


def view_cart(user: User) -> CartOut:
    with read() as s:
        return _cart_out(list(s.scalars(select(CartItem).where(CartItem.user_id == user.id).order_by(CartItem.added_at))), user)


def add_to_cart(user: User, dish_id: str, quantity: int = 1, *, replace_cart: bool = False,
                diet: str | None = None, exclude_allergens: list[str] | None = None) -> CartOut:
    if not 1 <= quantity <= settings.max_quantity:
        raise TwiggyError("INVALID_QUANTITY", f"Quantity must be 1 to {settings.max_quantity}.", 422)
    with write() as s:
        dish = s.get(Dish, dish_id.strip().upper())
        if not dish:
            raise TwiggyError("DISH_NOT_FOUND", f"No dish with id {dish_id[:20]}.", 404)
        cart, user = _lock(s, user.id)
        _assert_orderable(dish, user, stricter_diet(user.diet, diet), {*user.allergens, *(exclude_allergens or [])})
        if cart.items and cart.items[0].dish.restaurant_id != dish.restaurant_id:
            if not replace_cart:
                current = cart.items[0].dish.restaurant.name
                raise TwiggyError(
                    "DIFFERENT_RESTAURANT",
                    f"The cart has items from {current}. One order is one restaurant. "
                    "Ask the user, then retry with replace_cart=true to start over.", 409)
            cart.items.clear()
            s.flush()
        end_group(s, user.id, keep_restaurant=dish.restaurant_id)  # friends were invited to that place, not this one
        line = next((i for i in cart.items if i.dish_id == dish.id and not i.member_id), None)
        if line:
            if line.quantity + quantity > settings.max_quantity:
                raise TwiggyError("INVALID_QUANTITY", f"At most {settings.max_quantity} of one dish.", 422)
            line.quantity += quantity
        else:
            cart.items.append(CartItem(dish_id=dish.id, dish=dish, quantity=quantity))
        s.flush()
        return _cart_out(cart.items, user)


def set_quantity(user: User, dish_id: str, quantity: int, added_by: str | None = None) -> CartOut:
    if not 0 <= quantity <= settings.max_quantity:
        raise TwiggyError("INVALID_QUANTITY", f"Quantity must be 0 to {settings.max_quantity}.", 422)
    with write() as s:
        cart, user = _lock(s, user.id)
        # The user's own line first; otherwise a friend's, since the owner has the last word on the cart.
        lines = [i for i in cart.items if i.dish_id == dish_id.strip().upper()]
        line = min(lines, key=lambda i: i.member_id is not None, default=None)
        if added_by is not None:
            line = next((i for i in lines if (i.member.name if i.member else "") == added_by), None)
        if not line:
            raise TwiggyError("NOT_IN_CART", f"{dish_id[:20]} is not in the cart.", 404)
        if quantity:
            line.quantity = quantity
        else:
            cart.items.remove(line)
        s.flush()
        return _cart_out(cart.items, user)


def clear_cart(user: User) -> CartOut:
    with write() as s:
        cart = _lock_cart(s, user.id)
        cart.items.clear()
        s.flush()
        return _cart_out(cart.items, user)


def _fingerprint(cart: CartOut, address: str) -> str:
    lines = sorted((i.dish_id, i.quantity, i.unit_price, i.added_by or "") for i in cart.items)
    return hashlib.sha256(json.dumps([lines, address, cart.total]).encode()).hexdigest()


def _confirm(s, user: User, cart: CartOut, constraints: dict, stage: int) -> Confirmation:
    now = time.time()
    new = dict(
        id=f"cnf_{secrets.token_urlsafe(24)}", user_id=user.id, fingerprint=_fingerprint(cart, user.address),
        constraints=constraints, total=cart.total, stage=stage, created_at=now,
        expires_at=now + settings.confirmation_ttl_s,
    )
    # Only the newest preview is live, so an old "yes" can never refer to a different cart. One statement does both.
    older = update(Confirmation).where(
        Confirmation.user_id == user.id, Confirmation.consumed_at.is_(None), Confirmation.expires_at > now
    ).values(expires_at=now).returning(Confirmation.id).cte("older")
    s.execute(insert(Confirmation).values(**new).add_cte(older))
    return Confirmation(**new)


def _validated_cart(cart: Cart, user: User, constraints: dict) -> CartOut:
    if not cart.items:
        raise TwiggyError("CART_EMPTY", "The cart is empty.", 409)
    diet = stricter_diet(user.diet, constraints.get("diet"))
    allergens = {*user.allergens, *constraints.get("exclude_allergens", [])}
    for i in cart.items:
        _assert_orderable(i.dish, user, diet, allergens)
        if i.member and check_dish(i.dish, i.member.diet, i.member.allergens):
            raise TwiggyError("ALLERGEN_BLOCKED", f"{i.dish.name} is not safe for {i.member.name}.", 422, dish_id=i.dish_id)
    out = _cart_out(cart.items, user)
    cap, eta = constraints.get("max_total"), constraints.get("max_eta_minutes")
    if cap is not None and out.total > cap:
        raise TwiggyError("OVER_MAX_TOTAL", f"The cart is ₹{out.total}, over the ₹{cap} limit for this order.", 409,
                          total=out.total, max_total=cap)
    if eta is not None and out.eta_minutes > eta:
        raise TwiggyError("OVER_MAX_ETA", f"Delivery takes {out.eta_minutes} min, over the {eta} min limit.", 409,
                          eta_minutes=out.eta_minutes, max_eta_minutes=eta)
    return out


def _needs_second_yes(total: int, user: User) -> str | None:
    """Why this order takes two separate confirmations, or None. A budget the user never chose is only mentioned."""
    if total > settings.reconfirm_above:
        return f"₹{total} is above ₹{settings.reconfirm_above}"
    if user.budget_set and total > user.budget:
        return f"₹{total} is over the ₹{user.budget} budget the user set"
    return None


def preview(user: User, *, max_total: int | None = None, max_eta_minutes: int | None = None,
            diet: str | None = None, exclude_allergens: list[str] | None = None) -> PreviewOut:
    constraints = {"max_total": max_total, "max_eta_minutes": max_eta_minutes, "diet": diet,
                   "exclude_allergens": exclude_allergens or []}
    with write() as s:
        cart, user = _lock(s, user.id)
        out = _validated_cart(cart, user, constraints)
        row = _confirm(s, user, out, constraints, stage=1)
        twice, over = _needs_second_yes(out.total, user), out.total > user.budget
        unchecked = [a for a in user.allergens if a not in ALLERGENS]
        warnings = []
        if over:
            warnings.append(f"₹{out.total} is above the user's usual budget of ₹{user.budget}. Point this out.")
        if twice:
            warnings.append(f"{twice}: place_order will ask the user a second time.")
        if unchecked:
            warnings.append(f"No menu labels {', '.join(unchecked)}: tell the user this allergy could not be checked.")
        return PreviewOut(
            **out.model_dump(), confirmation_id=row.id, expires_in_seconds=settings.confirmation_ttl_s,
            delivery_address=user.address, over_budget=over, requires_second_confirmation=bool(twice), warnings=warnings,
            unchecked_allergens=unchecked,
        )


def place(user: User, confirmation_id: str) -> OrderOut:
    """Turn a confirmation into an order, exactly once."""
    second_ask = None
    with write() as s:
        cart, user = _lock(s, user.id)
        row = s.get(Confirmation, confirmation_id.strip()[:48])
        now = time.time()
        # Someone else's id gets the same answer as a made-up one.
        if not row or row.user_id != user.id:
            raise TwiggyError("CONFIRMATION_INVALID", "Unknown confirmation id. Call preview_order first.", 409)
        if row.consumed_at is not None:
            done = s.scalar(select(Order.id).where(Order.confirmation_id == row.id))
            raise TwiggyError("CONFIRMATION_USED", "This confirmation was already used.", 409, order_id=done)
        if row.expires_at <= now:
            raise TwiggyError("CONFIRMATION_EXPIRED",
                              "This preview expired or was replaced. Call preview_order and ask again.", 409)
        out = _validated_cart(cart, user, row.constraints)
        if _fingerprint(out, user.address) != row.fingerprint:
            raise TwiggyError("CART_CHANGED", "The cart or address changed after the preview. Preview again.", 409)
        claimed = s.execute(
            update(Confirmation).where(Confirmation.id == row.id, Confirmation.consumed_at.is_(None))
            .values(consumed_at=now)
        )
        if claimed.rowcount != 1:
            raise TwiggyError("CONFIRMATION_USED", "This confirmation was already used.", 409)
        why = _needs_second_yes(out.total, user)
        if why and row.stage == 1:
            second_ask = _confirm(s, user, out, row.constraints, stage=2)
        else:
            order = orders.create(s, user, out, row.id, now, prep=max(i.dish.prep_minutes for i in cart.items))
            end_group(s, user.id, order.id)
            cart.items.clear()
            s.flush()
            return orders.order_out(order, now)
    # Raised after commit: the first id is spent and the second one exists.
    raise TwiggyError(
        "SECOND_CONFIRMATION_REQUIRED",
        f"Not placed yet. {why}. Ask the user to confirm this amount "
        "again; only if they say yes, call place_order with the new confirmation_id.",
        409, confirmation_id=second_ask.id, total=out.total, expires_in_seconds=settings.confirmation_ttl_s,
    )
