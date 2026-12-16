"""Shared test fixtures and database configuration for PulseWatch.

Configuration & Environment Variables:
    TEST_DATABASE_URL: Connection URL for the PostgreSQL test database.
        Default: "postgresql+psycopg://postgres@127.0.0.1:5434/test_api_monitor"

Example Test Commands:
    # Run full test suite using default local PostgreSQL daemon on port 5434:
    pytest backend/tests

    # Run with custom PostgreSQL test database URL:
    $env:TEST_DATABASE_URL="postgresql+psycopg://postgres:password@127.0.0.1:5434/test_api_monitor"
    pytest backend/tests

Database Safety Guard:
    Before creating an engine or running destructive fixture operations (drop_all / create_all),
    the test runner strictly validates the database URL to ensure:
    1. The URL uses the PostgreSQL backend dialect (`url.get_backend_name() == "postgresql"`).
       SQLite and other non-PostgreSQL dialects are strictly rejected.
    2. An explicit test environment token ('test', 'tests', 'testing') is present,
       separated by '-', '_', or '.'.
    3. Exact unsafe environment tokens ('prod', 'production', 'stag', 'staging', 'stage',
       'dev', 'development', 'live', 'main', 'master') and reserved system names are
       rejected, even if the database name also contains 'test'.
    4. Ambiguous words containing 'test' as a substring (e.g. 'contest', 'latest', 'protest_db')
       are rejected, while legitimate words like 'product_test', 'device_test', and
       'stagecoach_test' are allowed.
"""

import os
import re
import threading
import time
import uuid
from collections.abc import Generator

import pytest
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.engine import URL, Engine
from sqlalchemy.engine.url import make_url
from sqlalchemy.orm import Session, sessionmaker

from app.core import rate_limit
from app.db.base import Base
from app.models import monitor as _monitor_model  # noqa: F401
from app.models import user as _user_model  # noqa: F401
from app.models import workspace as _workspace_model  # noqa: F401

DEFAULT_PG_TEST_URL = "postgresql+psycopg://postgres@127.0.0.1:5434/test_api_monitor"

PROHIBITED_STANDALONE = frozenset({
    "postgres",
    "template0",
    "template1",
    "defaultdb",
    "api_monitor",
})

PROHIBITED_SYSTEM_TOKENS = frozenset({
    "postgres",
    "template0",
    "template1",
    "defaultdb",
})

PROHIBITED_ENV_TOKENS = frozenset({
    "prod",
    "production",
    "stag",
    "staging",
    "stage",
    "dev",
    "development",
    "live",
    "main",
    "master",
})

ALLOWED_TEST_TOKENS = frozenset({"test", "tests", "testing"})


def get_test_database_url() -> str:
    """Read test database URL from environment with documented local default."""
    return os.getenv("TEST_DATABASE_URL", DEFAULT_PG_TEST_URL)


def validate_test_database_url(url_or_str: str | URL) -> None:
    """Validate that the database URL points to an explicitly designated PostgreSQL test database.

    Enforces strict dialect and naming checks before any engine creation, connection,
    or destructive operation (drop_all / create_all):
    1. The URL must be a valid, parsable SQLAlchemy PostgreSQL URL.
    2. `url.get_backend_name()` must equal `'postgresql'` (rejects SQLite and other backends).
    3. The database name must be non-empty and must not match reserved or protected names.
    4. After splitting on '-', '_', or '.', the tokens must NOT contain exact unsafe
       environment or system tokens (even if a test token is also present).
    5. The tokens must contain at least one explicit test token ('test', 'tests', 'testing').
    """
    if isinstance(url_or_str, URL):
        url = url_or_str
        url_display = url.render_as_string(hide_password=True)
    else:
        if not url_or_str or not isinstance(url_or_str, str):
            raise RuntimeError("Safety Violation: Database URL must be a non-empty string.")
        try:
            url = make_url(url_or_str)
        except Exception as exc:
            raise RuntimeError(f"Safety Violation: Malformed database URL '{url_or_str}': {exc}") from exc
        url_display = url.render_as_string(hide_password=True)

    backend_name = url.get_backend_name()
    if backend_name != "postgresql":
        raise RuntimeError(
            f"Safety Violation: Unsupported database dialect '{backend_name}' in '{url_display}'. "
            "Integration tests require a PostgreSQL database URL (e.g. 'postgresql+psycopg://...')."
        )

    db_name = url.database
    if not db_name or not db_name.strip():
        raise RuntimeError(f"Safety Violation: Missing database name in URL '{url_display}'.")

    clean_db = db_name.strip().lower()
    if not re.fullmatch(r"[a-z0-9_.-]+", clean_db):
        raise RuntimeError(
            f"Safety Violation: Invalid or ambiguous database name '{db_name}' in URL '{url_display}'."
        )

    if clean_db in PROHIBITED_STANDALONE or clean_db in PROHIBITED_ENV_TOKENS:
        raise RuntimeError(
            f"Safety Violation: Database name '{db_name}' is a reserved or protected database. "
            "Please configure TEST_DATABASE_URL to point to an explicit test database (e.g. 'test_api_monitor')."
        )

    # Tokenize database name strictly by supported delimiters: -, _, .
    tokens = [t for t in re.split(r"[-_.]+", clean_db) if t]
    if not tokens:
        raise RuntimeError(f"Safety Violation: Ambiguous database name '{db_name}'.")

    for token in tokens:
        if token in PROHIBITED_SYSTEM_TOKENS:
            raise RuntimeError(
                f"Safety Violation: Database name '{db_name}' contains reserved token '{token}'."
            )
        if token in PROHIBITED_ENV_TOKENS:
            raise RuntimeError(
                f"Safety Violation: Database name '{db_name}' contains prohibited environment token '{token}'."
            )

    if not any(token in ALLOWED_TEST_TOKENS for token in tokens):
        raise RuntimeError(
            f"Safety Violation: Database name '{db_name}' lacks an explicit test-environment token "
            f"separated by '-', '_', or '.'. Recognized test tokens: {sorted(ALLOWED_TEST_TOKENS)}."
        )


def get_postgres_test_engine() -> Engine:
    """Connect to real PostgreSQL test database.

    Validates dialect and database name before creating the SQLAlchemy engine.
    Fails explicitly with an actionable error if PostgreSQL is unavailable.
    Does not silently fall back to SQLite.
    """
    url_str = get_test_database_url()
    validate_test_database_url(url_str)

    try:
        engine = create_engine(url_str, pool_pre_ping=True)
        with engine.connect() as conn:
            conn.execute(select(1))
        return engine
    except Exception as exc:
        safe_url = make_url(url_str).render_as_string(hide_password=True)
        raise RuntimeError(
            f"PostgreSQL test database is unavailable at '{safe_url}': {exc}\n"
            "Integration tests require a running PostgreSQL instance with proper transaction and locking support.\n"
            "To resolve this:\n"
            "  1. Ensure the local PostgreSQL test daemon is active.\n"
            "  2. Or set TEST_DATABASE_URL to an active PostgreSQL test database URL:\n"
            "     $env:TEST_DATABASE_URL='postgresql+psycopg://postgres@127.0.0.1:5434/test_api_monitor'\n"
            "     pytest backend/tests\n"
        ) from exc


TEST_SCHEMA_PREFIX = "pw_test_"
TEST_SCHEMA_PATTERN = re.compile(r"^pw_test_[0-9a-f]{12}$")


def _generate_test_schema_name() -> str:
    """Generate a unique internal PostgreSQL schema name for one test invocation."""
    return f"{TEST_SCHEMA_PREFIX}{uuid.uuid4().hex[:12]}"


def _validate_generated_schema_name(schema_name: str) -> str:
    """Ensure teardown only operates on an internally generated ephemeral test schema."""
    if not TEST_SCHEMA_PATTERN.fullmatch(schema_name):
        raise RuntimeError(
            f"Safety Violation: Refusing to operate on non-ephemeral schema '{schema_name}'."
        )
    return schema_name


@pytest.fixture
def db_engine() -> Generator[Engine, None, None]:
    """Shared PostgreSQL engine fixture using an isolated per-test schema.

    Creates a temporary schema (`pw_test_<hex>`) with `search_path` pinned
    exclusively to that schema (excluding `public` and `$user`). Preserves real
    PostgreSQL commits, multi-connection pooling, row locking, and SKIP LOCKED
    while leaving pre-existing `public` tables and data untouched.
    """
    admin_engine = get_postgres_test_engine()
    validate_test_database_url(admin_engine.url)

    schema_name = _validate_generated_schema_name(_generate_test_schema_name())
    isolated_engine: Engine | None = None

    try:
        with admin_engine.begin() as conn:
            conn.execute(text(f'CREATE SCHEMA "{schema_name}"'))

        isolated_engine = create_engine(
            admin_engine.url,
            pool_pre_ping=True,
            connect_args={"options": f"-c search_path={schema_name}"},
        )

        @event.listens_for(isolated_engine, "connect")
        def _enforce_isolated_search_path(dbapi_connection, _connection_record) -> None:
            with dbapi_connection.cursor() as cursor:
                cursor.execute(f'SET search_path TO "{schema_name}"')

        Base.metadata.create_all(bind=isolated_engine)
        yield isolated_engine
    finally:
        if isolated_engine is not None:
            isolated_engine.dispose()
        validate_test_database_url(admin_engine.url)
        _validate_generated_schema_name(schema_name)
        with admin_engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE'))
        admin_engine.dispose()


@pytest.fixture
def db_session(db_engine: Engine) -> Generator[Session, None, None]:
    """Shared PostgreSQL database session fixture for integration tests."""
    TestingSession = sessionmaker(
        bind=db_engine,
        autocommit=False,
        autoflush=True,
        expire_on_commit=False,
    )
    session = TestingSession()
    try:
        yield session
    finally:
        session.close()


class InMemoryRateLimitRedis:
    """Thread-safe in-memory Redis subset supporting atomic Lua windows & JTI TTLs for unit tests."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counters: dict[str, tuple[int, float]] = {}
        self._strings: dict[str, tuple[str, float | None]] = {}

    def eval(self, _script: str, numkeys: int, key: str, window_seconds: str) -> list[int]:
        if int(numkeys) != 1:
            raise ValueError("Expected single Redis key")
        window = max(1, int(window_seconds))
        now = time.monotonic()
        with self._lock:
            entry = self._counters.get(key)
            if entry is None or entry[1] <= now:
                expires_at = now + window
                self._counters[key] = (1, expires_at)
                return [1, window]
            count = entry[0] + 1
            self._counters[key] = (count, entry[1])
            ttl = max(1, int(entry[1] - now))
            return [count, ttl]

    def set(self, key: str, value: str, ex: int | None = None) -> bool:
        expires_at = (time.monotonic() + max(1, int(ex))) if ex is not None else None
        with self._lock:
            self._strings[key] = (value, expires_at)
        return True

    def exists(self, key: str) -> int:
        now = time.monotonic()
        with self._lock:
            entry = self._strings.get(key)
            if entry is None:
                return 0
            _, expires_at = entry
            if expires_at is not None and expires_at <= now:
                self._strings.pop(key, None)
                return 0
            return 1


@pytest.fixture(autouse=True)
def _isolated_in_memory_rate_limit_redis(
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[InMemoryRateLimitRedis, None, None]:
    """Provide an isolated in-memory Redis store unless a test overrides `_get_redis_client`."""
    store = InMemoryRateLimitRedis()
    rate_limit.reset_rate_limiter_state()
    monkeypatch.setattr(rate_limit, "_get_redis_client", lambda: store)
    try:
        yield store
    finally:
        rate_limit.reset_rate_limiter_state()
