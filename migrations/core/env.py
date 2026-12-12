"""Alembic environment for the core schema. Shares the database with the other history, so it keeps its own
version table and only looks at its own tables."""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine

from vidgen.config import Settings
from vidgen.domain import Base as Target

config = context.config
if config.config_file_name:
    fileConfig(config.config_file_name)

VERSION_TABLE = "alembic_version"


def include_name(name, type_, parent_names):
    if type_ == "table":
        return not name.startswith(("chat_", "eval_", "alembic_version"))
    return True


def run_migrations_offline() -> None:
    context.configure(url=Settings().database_url, target_metadata=Target.metadata, literal_binds=True,
                      version_table=VERSION_TABLE, include_name=include_name, render_as_batch=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(Settings().database_url)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=Target.metadata, version_table=VERSION_TABLE,
                          include_name=include_name, render_as_batch=True)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
