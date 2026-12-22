"""Create tables and load the dataset. Safe to run on every boot."""

import json

from sqlalchemy import func, select, text

from .config import ROOT
from .db import IS_SQLITE, Base, Dish, Restaurant, engine, write


def seed() -> None:
    with engine.begin() as conn:
        if not IS_SQLITE:  # two instances booting together must not race on CREATE TABLE
            conn.execute(text("SELECT pg_advisory_xact_lock(727274)"))
        Base.metadata.create_all(conn)
    with write() as s:
        if not IS_SQLITE:
            s.execute(text("SELECT pg_advisory_xact_lock(727274)"))
        if s.scalar(select(func.count()).select_from(Dish)):
            return
        s.add_all(Restaurant(**r) for r in json.loads((ROOT / "data/restaurants.json").read_text()))
        s.flush()
        s.add_all(Dish(**d) for d in json.loads((ROOT / "data/dishes.json").read_text()))


if __name__ == "__main__":
    seed()
    print("Seeded.")
