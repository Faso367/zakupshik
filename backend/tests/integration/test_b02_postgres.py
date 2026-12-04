from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import text

from conftest import ALEMBIC_INI


def test_postgres_migrations_and_independent_connections(test_engine, db):
    with test_engine.connect() as observer:
        assert observer.dialect.name == "postgresql"
        assert observer.dialect.driver == "psycopg"
        schema = observer.scalar(text("SELECT current_schema()"))
        assert schema.startswith("goulash_test_")
        assert observer.scalar(text("SELECT current_setting('search_path')")) == schema

        migrations = ScriptDirectory.from_config(Config(str(ALEMBIC_INI)))
        assert MigrationContext.configure(observer).get_current_heads() == tuple(migrations.get_heads())

        db.execute(text("CREATE TABLE b02_probe (value INTEGER NOT NULL)"))
        db.execute(text("INSERT INTO b02_probe VALUES (42)"))
        db.commit()

        assert observer.scalar(text("SELECT value FROM b02_probe")) == 42
        assert observer.scalar(text("SELECT to_regclass('public.b02_probe')")) is None


def test_autogenerate_keeps_unmanaged_migration_tables(test_engine):
    changes = []

    def inspect_changes(_context, _revision, directives):
        changes.extend(directives[0].upgrade_ops.as_diffs())
        directives.clear()

    with test_engine.begin() as connection:
        connection.execute(text("CREATE TABLE b02_unmanaged (id INTEGER PRIMARY KEY)"))
        config = Config(str(ALEMBIC_INI))
        config.attributes["connection"] = connection
        command.check(config)

        connection.execute(text("ALTER TABLE categories ADD COLUMN b02_drift INTEGER"))
        command.revision(config, autogenerate=True, process_revision_directives=inspect_changes)
        assert [(action, table, column.name) for action, _, table, column in changes] == [
            ("remove_column", "categories", "b02_drift"),
        ]
        assert connection.scalar(text("SELECT to_regclass('b02_unmanaged')")) is not None
