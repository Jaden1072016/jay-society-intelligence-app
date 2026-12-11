from alembic import context
from sqlalchemy import create_engine, pool

from jsi.config import get_settings
from jsi.models import Base

target_metadata = Base.metadata


def run() -> None:
    url = get_settings().database_url
    if not url:
        raise SystemExit("DATABASE_URL is not set")
    eng = create_engine(url, poolclass=pool.NullPool)
    with eng.connect() as conn:
        context.configure(connection=conn, target_metadata=target_metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()


run()
