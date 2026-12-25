"""Postgres schema and sessions.

Times are UTC epoch seconds, money is whole rupees.
"""

import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    create_engine,
    event,
)
from sqlalchemy.exc import DisconnectionError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship, sessionmaker

from .config import settings


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("usr"))
    email: Mapped[str | None] = mapped_column(String(254), unique=True)  # null for eval users
    password_hash: Mapped[str | None] = mapped_column(String(200))
    name: Mapped[str] = mapped_column(String(80), default="")
    diet: Mapped[str] = mapped_column(String(12))
    allergens: Mapped[list] = mapped_column(JSON, default=list)
    city: Mapped[str] = mapped_column(String(20))
    address: Mapped[str] = mapped_column(String(300))
    area: Mapped[str] = mapped_column(String(40), default="")
    lat: Mapped[float] = mapped_column(Float)
    lng: Mapped[float] = mapped_column(Float)
    budget: Mapped[int] = mapped_column(Integer)
    budget_set: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")  # chosen by the user, not our default
    created_at: Mapped[float] = mapped_column(Float, default=time.time)
    __table_args__ = (CheckConstraint("diet in ('veg','jain','eggetarian','nonveg')", name="diet_valid"),)


class Token(Base):
    """Bearer credentials. Only the SHA-256 is stored, so a leaked table is not a leaked login."""

    __tablename__ = "tokens"
    hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    id: Mapped[str] = mapped_column(String(40), unique=True, default=lambda: new_id("tok"))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(10))  # session | mcp | eval | genie
    label: Mapped[str] = mapped_column(String(60), default="")
    created_at: Mapped[float] = mapped_column(Float, default=time.time)
    expires_at: Mapped[float] = mapped_column(Float)


class Restaurant(Base):
    __tablename__ = "restaurants"
    id: Mapped[str] = mapped_column(String(8), primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    city: Mapped[str] = mapped_column(String(20))
    cuisine: Mapped[str] = mapped_column(String(30))
    description: Mapped[str] = mapped_column(String(1000))  # untrusted: only leaves via sanitize()
    lat: Mapped[float] = mapped_column(Float)
    lng: Mapped[float] = mapped_column(Float)
    rating: Mapped[float] = mapped_column(Float)
    open_hours: Mapped[str] = mapped_column(String(20))
    is_open: Mapped[bool] = mapped_column(Boolean)
    price_band: Mapped[int] = mapped_column(Integer)
    __table_args__ = (Index("ix_restaurant_city_open", "city", "is_open"),)


class Dish(Base):
    __tablename__ = "dishes"
    id: Mapped[str] = mapped_column(String(8), primary_key=True)
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    veg_type: Mapped[str] = mapped_column(String(8))
    jain_friendly: Mapped[bool] = mapped_column(Boolean)
    spice_level: Mapped[int] = mapped_column(Integer)
    allergens: Mapped[list] = mapped_column(JSON)
    price: Mapped[int] = mapped_column(Integer)
    prep_minutes: Mapped[int] = mapped_column(Integer)
    rating: Mapped[float] = mapped_column(Float)
    restaurant: Mapped[Restaurant] = relationship(lazy="joined")


class Cart(Base):
    """One row per user. It is also the lock that serialises that user's cart and checkout writes."""

    __tablename__ = "carts"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    items: Mapped[list["CartItem"]] = relationship(
        cascade="all, delete-orphan", order_by="CartItem.added_at", lazy="selectin"
    )


class CartItem(Base):
    """A line in a cart. member_id is set when a friend added it through a group link."""

    __tablename__ = "cart_items"
    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("itm"))
    user_id: Mapped[str] = mapped_column(ForeignKey("carts.user_id", ondelete="CASCADE"))
    dish_id: Mapped[str] = mapped_column(ForeignKey("dishes.id"))
    member_id: Mapped[str | None] = mapped_column(ForeignKey("group_members.id", ondelete="CASCADE"), index=True)
    quantity: Mapped[int] = mapped_column(Integer)
    added_at: Mapped[float] = mapped_column(Float, default=time.time)
    dish: Mapped[Dish] = relationship(lazy="joined")
    member: Mapped["GroupMember | None"] = relationship(lazy="joined")
    __table_args__ = (
        CheckConstraint("quantity > 0", name="quantity_positive"),
        UniqueConstraint("user_id", "dish_id", "member_id", name="one_line_per_person", postgresql_nulls_not_distinct=True),
    )


class Group(Base):
    """A shared link to one user's cart. Friends can add dishes; only the owner can preview or order."""

    __tablename__ = "groups"
    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("grp"))
    code: Mapped[str] = mapped_column(String(32), unique=True)  # unguessable, and the whole of the link
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id"))
    expires_at: Mapped[float] = mapped_column(Float)
    closed_at: Mapped[float | None] = mapped_column(Float)
    order_id: Mapped[str | None] = mapped_column(ForeignKey("orders.id", ondelete="SET NULL"))
    restaurant: Mapped[Restaurant] = relationship(lazy="joined")


class GroupMember(Base):
    __tablename__ = "group_members"
    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("mem"))
    group_id: Mapped[str] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(24))
    diet: Mapped[str] = mapped_column(String(12))
    allergens: Mapped[list] = mapped_column(JSON)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    __table_args__ = (UniqueConstraint("group_id", "name", name="one_name_per_group"),)


class Confirmation(Base):
    """Proof that a specific cart was previewed. Single use, short lived, bound to user and contents."""

    __tablename__ = "confirmations"
    id: Mapped[str] = mapped_column(String(48), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    fingerprint: Mapped[str] = mapped_column(String(64))
    constraints: Mapped[dict] = mapped_column(JSON)
    total: Mapped[int] = mapped_column(Integer)
    stage: Mapped[int] = mapped_column(Integer)  # 1 = first ask, 2 = second ask above the threshold
    created_at: Mapped[float] = mapped_column(Float)
    expires_at: Mapped[float] = mapped_column(Float)
    consumed_at: Mapped[float | None] = mapped_column(Float)


class Order(Base):
    __tablename__ = "orders"
    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("ord"))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id"))
    confirmation_id: Mapped[str] = mapped_column(ForeignKey("confirmations.id"), unique=True)
    items: Mapped[list] = mapped_column(JSON)  # snapshot: dish_id, name, unit_price, quantity
    total: Mapped[int] = mapped_column(Integer)
    address: Mapped[str] = mapped_column(String(300))
    eta_minutes: Mapped[int] = mapped_column(Integer)
    placed_at: Mapped[float] = mapped_column(Float)
    timeline: Mapped[dict] = mapped_column(JSON)  # status -> epoch second it takes effect
    cancelled_at: Mapped[float | None] = mapped_column(Float)
    restaurant: Mapped[Restaurant] = relationship(lazy="joined")
    __table_args__ = (Index("ix_order_user_time", "user_id", "placed_at"),)


class Conversation(Base):
    __tablename__ = "conversations"
    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("cnv"))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    messages: Mapped[list] = mapped_column(JSON, default=list)
    state: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_at: Mapped[float] = mapped_column(Float, default=time.time)
    busy_until: Mapped[float] = mapped_column(Float, default=0, server_default="0")  # a turn is running: the next one waits


engine = create_engine(settings.database_url, pool_size=10, max_overflow=10)
_Session = sessionmaker(engine, expire_on_commit=False)
# One statement needs no transaction around it: BEGIN and ROLLBACK are two more trips to the database for every read.
_Reader = sessionmaker(engine.execution_options(isolation_level="AUTOCOMMIT"), expire_on_commit=False)
_FRESH_S = 20


@event.listens_for(engine, "checkin")
def _put_back(_, record) -> None:
    record.info["used"] = time.monotonic()


@event.listens_for(engine, "checkout")
def _still_there(dbapi_connection, record, _) -> None:
    """A serverless database hangs up when idle, so a connection that has rested is tried first. One just used is not."""
    if time.monotonic() - record.info.get("used", time.monotonic()) < _FRESH_S:
        return
    try:
        engine.dialect.do_ping(dbapi_connection)
    except engine.dialect.loaded_dbapi.Error as e:
        raise DisconnectionError from e  # the pool then opens another


@contextmanager
def read() -> Iterator[Session]:
    with _Reader() as s:
        yield s


@contextmanager
def once() -> Iterator[Session]:
    """For a write that is a single statement. That is a transaction by itself, without two more trips to begin and commit it."""
    with _Reader() as s:
        yield s


@contextmanager
def write() -> Iterator[Session]:
    """A transaction: commits on success, rolls back on any exception."""
    with _Session() as s, s.begin():
        yield s
