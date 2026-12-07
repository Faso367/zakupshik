"""Alembic migration environment for the application and test databases."""

from alembic import context
from sqlalchemy.engine import Connection

from goulash.bootstrap import Settings, create_db_engine
from goulash.infrastructure.postgres import catalog_models, jobs_models, purchase_models
from goulash.infrastructure.postgres.base import Base
from goulash.infrastructure.postgres.session import metadata as session_metadata

config = context.config
# Model imports populate the shared declarative registry.
target_metadata = [Base.metadata, session_metadata]
managed_tables = {name for metadata in target_metadata for name in metadata.tables}


def include_name(name: str | None, type_: str, parent_names: dict[str, str | None]) -> bool:
    # SQL-only migrations may own tables outside these registries.
    # Autogenerate must never propose dropping those tables.
    return type_ != "table" or parent_names["schema_qualified_table_name"] in managed_tables


def include_object(obj, name: str | None, type_: str, reflected: bool, compare_to) -> bool:
    if type_ != "foreign_key_constraint" or not reflected or compare_to is not None:
        return True
    # Revision 0002 adds these cross-registry foreign keys to catalog tables.
    # Exclude precisely their reflected definitions from removal proposals.
    if (obj.table.name, name) not in {
        ("categories", "fk_category_author"),
        ("manual_candidates", "fk_manual_candidate_author"),
    }:
        return True
    target = f"{obj.table.schema}.buyers.id" if obj.table.schema else "buyers.id"
    return (
        [(element.parent.name, element.target_fullname) for element in obj.elements] != [("author_id", target)]
        or obj.ondelete not in (None, "NO ACTION")
        or obj.onupdate not in (None, "NO ACTION")
        or bool(obj.deferrable)
    )


def run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection, target_metadata=target_metadata,
        include_name=include_name, include_object=include_object,
    )
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    context.configure(
        url=Settings.from_env().database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()
else:
    supplied_connection = config.attributes.get("connection")
    if supplied_connection is not None:
        run_migrations(supplied_connection)
    else:
        engine = create_db_engine(Settings.from_env().database_url)
        try:
            with engine.connect() as connection:
                run_migrations(connection)
        finally:
            engine.dispose()
