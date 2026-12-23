"""Bring the schema up to date and load the dataset. Safe to run on every boot."""

import json

from alembic import command
from alembic.config import Config
from sqlalchemy import func, inspect, select, text

from .config import ROOT
from .db import Dish, Restaurant, engine, write


def migrate() -> None:
    cfg = Config()
    cfg.set_main_option("script_location", str(ROOT / "twiggy/migrations"))
    with engine.begin() as conn:
        # Two instances booting together must not race on the schema.
        conn.execute(text("SELECT pg_advisory_xact_lock(727274)"))
        cfg.attributes["connection"] = conn
        tables = inspect(conn).get_table_names()
        if "users" in tables and "alembic_version" not in tables:
            command.stamp(cfg, "0001")  # created by the first release, before there were migrations
        command.upgrade(cfg, "head")


def seed() -> None:
    migrate()
    with write() as s:
        s.execute(text("SELECT pg_advisory_xact_lock(727274)"))
        if s.scalar(select(func.count()).select_from(Dish)):
            return
        s.add_all(Restaurant(**r) for r in json.loads((ROOT / "data/restaurants.json").read_text()))
        s.flush()
        s.add_all(Dish(**d) for d in json.loads((ROOT / "data/dishes.json").read_text()))


if __name__ == "__main__":
    seed()
    print("Seeded.")
