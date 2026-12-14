from datetime import datetime, timezone

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from .config import get_settings


def now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


settings = get_settings()
settings.data_dir.mkdir(parents=True, exist_ok=True)
engine = create_engine(
    settings.db_url,
    connect_args={"check_same_thread": False, "timeout": 30} if settings.db_url.startswith("sqlite") else {},
    pool_pre_ping=True,
)
if settings.db_url.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def sqlite_options(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA busy_timeout=30000")

SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def init_db():
    from . import models  # noqa: F401
    from .migrations import migrate, needs_backup
    # API and worker can start together on an empty database. Serialize the DDL
    # across processes; checkfirst alone is not an atomic create-if-absent.
    if engine.dialect.name == "postgresql":
        from sqlalchemy import text
        with engine.connect() as connection:
            connection.execute(text("SELECT pg_advisory_lock(734520091)"))
            try:
                migrate(connection)
                connection.commit()
            finally:
                connection.rollback()
                connection.execute(text("SELECT pg_advisory_unlock(734520091)"))
                connection.commit()
    else:
        import fcntl
        from pathlib import Path
        database = engine.url.database
        lock = Path(database + ".schema.lock") if database and database != ":memory:" else settings.data_dir / ".schema.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        with lock.open("a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            try:
                with engine.connect() as connection:
                    needs_upgrade = needs_backup(connection)
                if needs_upgrade and database and database != ":memory:":
                    import sqlite3
                    backup_dir = settings.data_dir / "backups"
                    backup_dir.mkdir(parents=True, exist_ok=True)
                    target = backup_dir / f"schema-upgrade-{now():%Y%m%d-%H%M%S-%f}.sqlite"
                    with sqlite3.connect(database) as source, sqlite3.connect(target) as destination:
                        source.backup(destination)
                with engine.begin() as connection:
                    # sqlite3 legacy transaction mode otherwise auto-commits DDL.
                    connection.exec_driver_sql("BEGIN IMMEDIATE")
                    migrate(connection)
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)


def reserve_sqlite_writer(db):
    """SQLite ignores FOR UPDATE. Reserve the writer before a read/modify/write."""
    if db.get_bind().dialect.name == "sqlite":
        connection = db.connection()
        if not connection.connection.driver_connection.in_transaction:
            connection.exec_driver_sql("BEGIN IMMEDIATE")


def session_dependency():
    with SessionLocal() as session:
        yield session
