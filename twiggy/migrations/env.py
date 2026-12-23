from alembic import context

from twiggy.db import Base, engine


def _run(connection) -> None:
    context.configure(connection=connection, target_metadata=Base.metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


if given := context.config.attributes.get("connection"):  # from seed(), which holds the boot lock
    _run(given)
else:
    with engine.begin() as conn:
        _run(conn)
