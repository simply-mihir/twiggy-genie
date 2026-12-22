"""Group orders: friends add dishes to one user's cart through a link.

A friend's dish is a normal cart line, so the total, the preview and the confirmation fingerprint cover it
with no extra code: if a friend adds something after the preview, the owner's yes no longer counts.
Everything arrives in one bag, so a dish must be safe for the friend who picked it and for the owner.
"""

import re
import secrets
import time

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from ..config import settings
from ..db import CartItem, Dish, Group, GroupMember, Order, User, read, write
from ..errors import TwiggyError
from ..geo import travel_minutes
from ..guardrails import check_dish, normalize_allergens, normalize_diet, sanitize
from ..schemas import GroupOut
from . import auth, catalog, checkout, orders


def _out(s, g: Group) -> GroupOut:
    names = list(s.scalars(select(GroupMember.name).where(GroupMember.group_id == g.id).order_by(GroupMember.name)))
    return GroupOut(url=f"{settings.public_url}/g/{g.code}", code=g.code, restaurant_name=g.restaurant.name, members=names,
                    expires_in_seconds=max(0, int(g.expires_at - time.time())))


def _current(s, user_id: str) -> Group | None:
    return s.scalar(select(Group).where(Group.user_id == user_id, Group.closed_at.is_(None), Group.expires_at > time.time()))


def start(user: User) -> GroupOut:
    """Open a link for the current cart, or return the one that is already open."""
    with write() as s:
        cart = checkout._lock_cart(s, user.id)
        if not cart.items:
            raise TwiggyError("CART_EMPTY", "Add one dish first. That sets the restaurant your friends order from.", 409)
        rid = cart.items[0].dish.restaurant_id
        g = _current(s, user.id)
        if not g or g.restaurant_id != rid:
            checkout.end_group(s, user.id)
            g = Group(code=secrets.token_urlsafe(12), user_id=user.id, restaurant_id=rid,
                      expires_at=time.time() + settings.group_ttl_s)
            s.add(g)
            s.flush()
        return _out(s, g)


def mine(user: User) -> GroupOut | None:
    with read() as s:
        g = _current(s, user.id)
        return _out(s, g) if g else None


def stop(user: User) -> None:
    with write() as s:
        checkout._lock_cart(s, user.id)
        checkout.end_group(s, user.id)


# --- the friend's side ------------------------------------------------------------------------

def _find(s, code: str) -> Group:
    g = s.scalar(select(Group).where(Group.code == code[:32]))
    if not g:
        raise TwiggyError("GROUP_NOT_FOUND", "This group link does not exist.", 404)
    return g


def _assert_open(g: Group) -> None:
    if g.closed_at is not None or g.expires_at <= time.time():
        raise TwiggyError("GROUP_CLOSED", "This group order is closed, so dishes can no longer be changed.", 409)


def _member(s, g: Group, token: str | None) -> GroupMember | None:
    return s.scalar(select(GroupMember).where(
        GroupMember.group_id == g.id, GroupMember.token_hash == auth._digest(token))) if token else None


def _need_member(s, g: Group, token: str | None) -> GroupMember:
    m = _member(s, g, token)
    if not m:
        raise TwiggyError("NOT_IN_GROUP", "Join the group first.", 401)
    return m


def join(code: str, name: str, diet: str, allergens: list[str]) -> str:
    name = " ".join(name.split())
    # Names reach other people's screens and assistants, so they get the same suspicion as menu text.
    if not re.fullmatch(r"[^\W_][\w\u0900-\u097f .'-]{0,23}", name) or sanitize(name)[1]:
        raise TwiggyError("INVALID_NAME", "Use a short name of letters and numbers.", 422)
    d = normalize_diet(diet)
    if not d:
        raise TwiggyError("INVALID_DIET", "Diet must be veg, jain, eggetarian or nonveg.", 422)
    known, unknown = normalize_allergens(allergens)
    if unknown:
        raise TwiggyError("UNSUPPORTED_ALLERGEN", f"Our menus do not label {', '.join(unknown)}.", 422)
    raw = secrets.token_urlsafe(24)
    try:
        with write() as s:
            g = _find(s, code)
            checkout._lock_cart(s, g.user_id)
            s.refresh(g)
            _assert_open(g)
            if s.scalar(select(func.count()).select_from(GroupMember).where(GroupMember.group_id == g.id)) >= settings.group_max_members:
                raise TwiggyError("GROUP_FULL", "This group is full.", 409)
            s.add(GroupMember(group_id=g.id, name=name, diet=d, allergens=known, token_hash=auth._digest(raw)))
    except IntegrityError:
        raise TwiggyError("NAME_TAKEN", "Someone in this group already uses that name.", 409) from None
    return raw


def view(code: str, token: str | None) -> dict:
    """What a friend sees. Never the owner's address, diet, allergies or budget."""
    with read() as s:
        g = _find(s, code)
        me, owner = _member(s, g, token), s.get(User, g.user_id)
        order = s.get(Order, g.order_id) if g.order_id else None
        is_open = g.closed_at is None and g.expires_at > time.time()
        out = {"host": sanitize(owner.name.split()[0])[0] if owner.name.strip() else "A friend", "restaurant_name": g.restaurant.name, "open": is_open,
               "me": me and {"name": me.name, "diet": me.diet, "allergens": me.allergens},
               "order_status": orders.status_at(order, time.time()) if order else None, "items": [], "total": 0}
        if not me:
            return out
        if order:
            lines = order.items
        elif is_open:
            lines = [i.model_dump() for i in checkout.view_cart(owner).items]
        else:
            lines = []
        keep = ("dish_id", "name", "quantity", "line_total", "added_by")
        out["items"] = [{k: i.get(k) for k in keep} | {"mine": i.get("added_by") == me.name} for i in lines]
        out["total"] = sum(i["line_total"] for i in lines)
        return out


def menu(code: str, token: str | None) -> dict:
    """Dishes this friend may add. Hidden ones are counted without saying whose rule hid them."""
    with read() as s:
        g = _find(s, code)
        me, owner = _need_member(s, g, token), s.get(User, g.user_id)
        dishes = list(s.scalars(select(Dish).where(Dish.restaurant_id == g.restaurant_id).order_by(Dish.name)))
        travel = travel_minutes((g.restaurant.lat, g.restaurant.lng), (owner.lat, owner.lng))
        ok = [d for d in dishes if not check_dish(d, me.diet, me.allergens) and not check_dish(d, owner.diet, owner.allergens)]
        return {"dishes": [catalog.dish_out(d, travel, []).model_dump() for d in ok], "hidden": len(dishes) - len(ok)}


def set_item(code: str, token: str | None, dish_id: str, quantity: int) -> dict:
    if not 0 <= quantity <= settings.group_max_quantity:
        raise TwiggyError("INVALID_QUANTITY", f"Up to {settings.group_max_quantity} of one dish each.", 422)
    with write() as s:
        g = _find(s, code)
        cart = checkout._lock_cart(s, g.user_id)  # the same lock as place(): an order never misses a late add
        s.refresh(g)
        _assert_open(g)
        me, owner = _need_member(s, g, token), s.get(User, g.user_id)
        dish = s.get(Dish, dish_id.strip().upper()[:8])
        if not dish or dish.restaurant_id != g.restaurant_id:
            raise TwiggyError("DISH_NOT_FOUND", f"That dish is not on {g.restaurant.name}'s menu.", 404)
        line = next((i for i in cart.items if i.dish_id == dish.id and i.member_id == me.id), None)
        if quantity == 0:
            if line:
                cart.items.remove(line)
        else:
            if check_dish(dish, me.diet, me.allergens):
                raise TwiggyError("ALLERGEN_BLOCKED", f"{dish.name} is not safe for you.", 422)
            if check_dish(dish, owner.diet, owner.allergens):
                raise TwiggyError("NOT_IN_THIS_ORDER", f"{dish.name} can't be part of this shared order.", 422)
            if not dish.restaurant.is_open:
                raise TwiggyError("RESTAURANT_CLOSED", f"{g.restaurant.name} is closed.", 409)
            if line:
                line.quantity = quantity
            else:
                cart.items.append(CartItem(dish_id=dish.id, dish=dish, member_id=me.id, member=me, quantity=quantity))
        s.flush()
    return view(code, token)
