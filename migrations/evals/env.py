"""Alembic environment for the eval plugin's tables (eval_*). Own version table; ignores every other table."""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine

from vidgen.config import Settings
from vidgen_evals.models import EvalBase as Target
from vidgen_evals.settings import EvalSettings

config = context.config
if config.config_file_name:
    fileConfig(config.config_file_name)

VERSION_TABLE = "alembic_version_evals"


def database_url() -> str:
    return EvalSettings().eval_database_url(Settings())


def include_name(name, type_, parent_names):
    if type_ == "table":
        return name.startswith("eval_")
    return True


def run_migrations_offline() -> None:
    context.configure(url=database_url(), target_metadata=Target.metadata, literal_binds=True,
                      version_table=VERSION_TABLE, include_name=include_name, render_as_batch=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(database_url())
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=Target.metadata, version_table=VERSION_TABLE,
                          include_name=include_name, render_as_batch=True)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
