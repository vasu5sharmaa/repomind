"""SQLAlchemy engine, declarative base, and session management."""

from pathlib import Path

from sqlalchemy import Connection, Engine, create_engine, event, inspect, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


class Base(DeclarativeBase):
    """Declarative base class for all ORM models."""


def create_db_engine(database_url: str) -> Engine:
    """Create a configured SQLAlchemy engine for SQLite or compatible backends."""
    connect_args: dict[str, object] = {}
    if database_url.startswith("sqlite"):
        connect_args["check_same_thread"] = False
        connect_args["timeout"] = 15.0
        # Ensure parent directory exists for file-backed SQLite databases
        if database_url.startswith("sqlite:///") and not database_url.endswith(":memory:"):
            raw_path = database_url.removeprefix("sqlite:///")
            if raw_path:
                Path(raw_path).parent.mkdir(parents=True, exist_ok=True)

    engine = create_engine(
        database_url,
        connect_args=connect_args,
        future=True,
    )

    if database_url.startswith("sqlite"):
        @event.listens_for(engine, "connect")
        def _enable_sqlite_foreign_keys(dbapi_connection, _connection_record) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    return engine


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create a bound SQLAlchemy sessionmaker."""
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def init_db(engine: Engine) -> None:
    """Create all registered ORM tables safely if they do not exist."""
    import app.models.architecture  # noqa: F401
    import app.models.code_analysis  # noqa: F401
    import app.models.embeddings  # noqa: F401
    import app.models.rag  # noqa: F401
    import app.models.repository  # noqa: F401

    if engine.dialect.name == "sqlite":
        with engine.connect() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            try:
                Base.metadata.create_all(bind=conn)
                _ensure_m6_lease_columns_on_conn(conn)
                _ensure_m8_repo_inflight_index_on_conn(conn)
                _ensure_m8_index_lease_columns_on_conn(conn)
                conn.exec_driver_sql("COMMIT")
            except Exception:
                conn.exec_driver_sql("ROLLBACK")
                raise
        return

    with engine.begin() as conn:
        Base.metadata.create_all(bind=conn)
        _ensure_m6_lease_columns_on_conn(conn)


def _ensure_m8_repo_inflight_index_on_conn(conn: Connection) -> None:
    """Reconcile legacy repo rows, add lease columns, and enforce in-flight uniqueness."""
    inspector = inspect(conn)
    if "repositories" not in inspector.get_table_names():
        return

    existing_cols = {col["name"] for col in inspector.get_columns("repositories")}
    if "owner_token" not in existing_cols:
        conn.execute(text("ALTER TABLE repositories ADD COLUMN owner_token VARCHAR(64)"))
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_repositories_owner_token "
                "ON repositories (owner_token)"
            )
        )
    if "lease_expires_at" not in existing_cols:
        conn.execute(text("ALTER TABLE repositories ADD COLUMN lease_expires_at DATETIME"))
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_repositories_lease_expires_at "
                "ON repositories (lease_expires_at)"
            )
        )

    # Resolve any legacy duplicate in-flight rows deterministically before creating unique index
    conn.execute(
        text(
            "UPDATE repositories "
            "SET status = 'failed', "
            "    local_path = NULL, "
            "    owner_token = NULL, "
            "    lease_expires_at = NULL, "
            "    error_message = COALESCE(error_message, "
            "      'Resolved duplicate legacy in-flight repository record during migration.') "
            "WHERE status IN ('pending', 'cloning', 'scanning') "
            "  AND id NOT IN ("
            "    SELECT id FROM ("
            "      SELECT r1.id FROM repositories r1 "
            "      WHERE r1.status IN ('pending', 'cloning', 'scanning') "
            "        AND NOT EXISTS ("
            "          SELECT 1 FROM repositories r2 "
            "          WHERE r2.status IN ('pending', 'cloning', 'scanning') "
            "            AND r2.url = r1.url "
            "            AND COALESCE(r2.default_branch, '') = COALESCE(r1.default_branch, '') "
            "            AND (r2.created_at > r1.created_at "
            "                 OR (r2.created_at = r1.created_at AND r2.id > r1.id))"
            "        )"
            "    )"
            "  )"
        )
    )

    conn.execute(
        text(
            "CREATE UNIQUE INDEX IF NOT EXISTS ix_one_inflight_repo_per_url_branch "
            "ON repositories (url, COALESCE(default_branch, '')) "
            "WHERE status IN ('pending', 'cloning', 'scanning')"
        )
    )


def _ensure_m8_index_lease_columns_on_conn(conn: Connection) -> None:
    """Add M8 lease columns to legacy index_generations tables cleanly."""
    inspector = inspect(conn)
    if "index_generations" not in inspector.get_table_names():
        return
    existing_cols = {col["name"] for col in inspector.get_columns("index_generations")}
    if "owner_token" not in existing_cols:
        conn.execute(text("ALTER TABLE index_generations ADD COLUMN owner_token VARCHAR(64)"))
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_index_generations_owner_token "
                "ON index_generations (owner_token)"
            )
        )
    if "lease_expires_at" not in existing_cols:
        conn.execute(text("ALTER TABLE index_generations ADD COLUMN lease_expires_at DATETIME"))
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_index_generations_lease_expires_at "
                "ON index_generations (lease_expires_at)"
            )
        )


def _build_m6_lease_migration_statements(existing_columns: set[str]) -> list[str]:
    """Return additive DDL statements needed to add M6 lease columns and indexes."""
    statements: list[str] = []
    if "owner_token" not in existing_columns:
        statements.append("ALTER TABLE repository_analysis_runs ADD COLUMN owner_token VARCHAR(64)")
    if "heartbeat_at" not in existing_columns:
        statements.append("ALTER TABLE repository_analysis_runs ADD COLUMN heartbeat_at DATETIME")
    if "lease_expires_at" not in existing_columns:
        statements.append(
            "ALTER TABLE repository_analysis_runs ADD COLUMN lease_expires_at DATETIME"
        )
    if not statements:
        return []
    statements.append(
        "CREATE INDEX IF NOT EXISTS ix_repository_analysis_runs_owner_token "
        "ON repository_analysis_runs (owner_token)"
    )
    statements.append(
        "CREATE INDEX IF NOT EXISTS ix_repository_analysis_runs_lease_expires_at "
        "ON repository_analysis_runs (lease_expires_at)"
    )
    return statements


def _ensure_m6_lease_columns_on_conn(conn: Connection) -> None:
    """Inspect and apply missing M6 lease columns within the caller's active write transaction."""
    inspector = inspect(conn)
    if "repository_analysis_runs" not in inspector.get_table_names():
        return
    existing = {col["name"] for col in inspector.get_columns("repository_analysis_runs")}
    for stmt in _build_m6_lease_migration_statements(existing):
        conn.execute(text(stmt))


def _ensure_m6_lease_columns(engine: Engine) -> None:
    """Acquire write lock before inspecting and additively migrating M6 lease columns."""
    if engine.dialect.name == "sqlite":
        with engine.connect() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            try:
                _ensure_m6_lease_columns_on_conn(conn)
                conn.exec_driver_sql("COMMIT")
            except Exception:
                conn.exec_driver_sql("ROLLBACK")
                raise
        return

    with engine.begin() as conn:
        _ensure_m6_lease_columns_on_conn(conn)
