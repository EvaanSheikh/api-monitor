"""Verification tests proving PostgreSQL per-test schema isolation in conftest."""

from __future__ import annotations

import concurrent.futures
import re

import conftest
import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker


def test_generated_schema_validation_rejects_public_and_arbitrary_names():
    """Unit test: only internal `pw_test_<12-hex>` schema identifiers are accepted."""
    for bad in ("public", "", "pg_catalog", "pw_test_short", "pw_test_; DROP TABLE users;"):
        with pytest.raises(RuntimeError, match="Safety Violation"):
            conftest._validate_generated_schema_name(bad)

    generated = conftest._generate_test_schema_name()
    assert conftest._validate_generated_schema_name(generated) == generated
    assert re.fullmatch(r"pw_test_[0-9a-f]{12}", generated)


def test_db_engine_and_threaded_sessions_use_isolated_schema_without_public(
    db_engine, db_session
):
    """PostgreSQL integration test: every connection reports the generated schema
    with `public` excluded from search_path and ORM tables created only in that schema."""
    schema_name = db_session.execute(text("SELECT current_schema()")).scalar()
    assert isinstance(schema_name, str)
    assert re.fullmatch(r"pw_test_[0-9a-f]{12}", schema_name)

    # 1. Primary fixture connection verification
    schema_exists = db_session.execute(
        text("SELECT 1 FROM information_schema.schemata WHERE schema_name = :name"),
        {"name": schema_name},
    ).scalar()
    assert schema_exists == 1

    search_path = db_session.execute(text("SHOW search_path")).scalar()
    active_schemas = db_session.execute(text("SELECT current_schemas(false)")).scalar()
    assert search_path == schema_name
    assert active_schemas == [schema_name]
    assert "public" not in active_schemas

    # 2. ORM tables live inside generated schema, not public
    isolated_tables = set(
        db_session.execute(
            text("SELECT tablename FROM pg_tables WHERE schemaname = :name"),
            {"name": schema_name},
        ).scalars()
    )
    assert {"monitors", "executions", "incidents", "outbox_events"} <= isolated_tables

    # 3. Independent threaded sessions created via sessionmaker(bind=db_engine)
    SessionMaker = sessionmaker(bind=db_engine, expire_on_commit=False)

    def inspect_thread_connection() -> tuple[str, str, list[str]]:
        with SessionMaker() as thread_db:
            cur = thread_db.execute(text("SELECT current_schema()")).scalar_one()
            sp = thread_db.execute(text("SHOW search_path")).scalar_one()
            schemas = thread_db.execute(text("SELECT current_schemas(false)")).scalar_one()
            return str(cur), str(sp), list(schemas)

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        results = [
            f.result()
            for f in [
                pool.submit(inspect_thread_connection),
                pool.submit(inspect_thread_connection),
            ]
        ]

    for cur, sp, schemas in results:
        assert cur == schema_name
        assert sp == schema_name
        assert schemas == [schema_name]
        assert "public" not in schemas


def test_db_engine_teardown_drops_only_generated_schema():
    """PostgreSQL integration test: fixture teardown drops only its own ephemeral schema."""
    gen = conftest.db_engine.__wrapped__()
    engine = next(gen)
    with engine.connect() as conn:
        schema_name = conn.execute(text("SELECT current_schema()")).scalar_one()
        assert re.fullmatch(r"pw_test_[0-9a-f]{12}", schema_name)
        public_tables_before = set(
            conn.execute(
                text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
            ).scalars()
        )

    # Trigger fixture finally block (teardown)
    with pytest.raises(StopIteration):
        next(gen)

    check_engine = conftest.get_postgres_test_engine()
    try:
        with check_engine.connect() as conn:
            remaining = conn.execute(
                text("SELECT 1 FROM information_schema.schemata WHERE schema_name = :name"),
                {"name": schema_name},
            ).scalar()
            assert remaining is None
            public_exists = conn.execute(
                text("SELECT 1 FROM information_schema.schemata WHERE schema_name = 'public'")
            ).scalar()
            assert public_exists == 1
            public_tables_after = set(
                conn.execute(
                    text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
                ).scalars()
            )
            assert public_tables_after == public_tables_before
    finally:
        check_engine.dispose()


def test_db_engine_teardown_cleans_up_after_failed_test_exception():
    """PostgreSQL integration test: injecting an exception into the yielded fixture
    propagates the failure while still dropping only the ephemeral schema."""
    gen = conftest.db_engine.__wrapped__()
    schema_name: str | None = None
    public_tables_before: set[str] = set()

    try:
        engine = next(gen)
        with engine.connect() as conn:
            schema_name = conn.execute(text("SELECT current_schema()")).scalar_one()
            assert re.fullmatch(r"pw_test_[0-9a-f]{12}", schema_name)
            public_tables_before = set(
                conn.execute(
                    text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
                ).scalars()
            )

        with pytest.raises(RuntimeError, match="simulated test failure"):
            gen.throw(RuntimeError("simulated test failure"))
    finally:
        gen.close()

    assert schema_name is not None
    check_engine = conftest.get_postgres_test_engine()
    try:
        with check_engine.connect() as conn:
            remaining = conn.execute(
                text("SELECT 1 FROM information_schema.schemata WHERE schema_name = :name"),
                {"name": schema_name},
            ).scalar()
            assert remaining is None
            public_exists = conn.execute(
                text("SELECT 1 FROM information_schema.schemata WHERE schema_name = 'public'")
            ).scalar()
            assert public_exists == 1
            public_tables_after = set(
                conn.execute(
                    text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
                ).scalars()
            )
            assert public_tables_after == public_tables_before
    finally:
        check_engine.dispose()
