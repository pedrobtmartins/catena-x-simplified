from datetime import UTC, datetime

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from catenax_simplified.storage import Base, BlockPartRow, init_schema, make_engine
from catenax_simplified.storage.db import MIGRATIONS
from catenax_simplified.storage.tables import PartRow


def test_migrations_produce_the_current_schema(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path}/fresh.db")
    init_schema(engine)
    with engine.connect() as connection:
        context = MigrationContext.configure(connection, opts={"compare_type": True})
        assert compare_metadata(context, Base.metadata) == []
        assert context.get_current_revision() is not None


def test_init_schema_is_idempotent(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path}/twice.db")
    init_schema(engine)
    init_schema(engine)


def test_database_from_before_migrations_is_adopted(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path}/legacy.db")
    PartRow.__table__.create(engine)  # an early database: some tables, no alembic_version
    init_schema(engine)
    tables = set(inspect(engine).get_table_names())
    assert {"parts", "notifications", "alembic_version"} <= tables


BLOCK_TABLES = {"block_notifications", "block_parts", "block_messages"}


def _alembic(engine, command_name: str, revision: str) -> None:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS))
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        getattr(command, command_name)(config, revision)


def _assert_current_schema(engine) -> None:
    with engine.connect() as connection:
        context = MigrationContext.configure(connection, opts={"compare_type": True})
        assert compare_metadata(context, Base.metadata) == []


def test_block_notifications_migration_downgrades_and_upgrades_again(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path}/block.db")
    init_schema(engine)
    assert set(inspect(engine).get_table_names()) >= BLOCK_TABLES

    _alembic(engine, "downgrade", "0004")
    tables = set(inspect(engine).get_table_names())
    assert not BLOCK_TABLES & tables
    assert {"notifications", "partner_sync_runs"} <= tables

    _alembic(engine, "upgrade", "head")
    assert set(inspect(engine).get_table_names()) >= BLOCK_TABLES
    _assert_current_schema(engine)


def test_every_migration_downgrades_to_base_and_upgrades_again(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path}/roundtrip.db")
    init_schema(engine)
    _alembic(engine, "downgrade", "base")
    assert set(inspect(engine).get_table_names()) <= {"alembic_version"}
    _alembic(engine, "upgrade", "head")
    _assert_current_schema(engine)


def test_only_one_active_block_per_part_problem_and_partner(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path}/active.db")
    init_schema(engine)

    def part(notification_pk: int, status: str) -> BlockPartRow:
        return BlockPartRow(
            notification_pk=notification_pk,
            direction="inbound",
            partner_bpnl="BPNL000000000T2A",
            problem_id="P-1",
            catenax_id="urn:uuid:cccccccc-aaaa-4bbb-8ccc-000000000001",
            part_key="urn:uuid:cccccccc-aaaa-4bbb-8ccc-000000000001",
            block_status=status,
            data={},
            updated_at=datetime.now(UTC),
        )

    with Session(engine) as session, session.begin():
        session.add_all([part(1, "CANCELED"), part(2, "PART_BLOCKED"), part(3, "ACTIVE")])
    with pytest.raises(IntegrityError), Session(engine) as session, session.begin():
        session.add(part(4, "ACTIVE"))
