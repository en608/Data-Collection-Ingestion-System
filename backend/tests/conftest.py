import atexit
import os
import socket
import tempfile
from contextlib import ExitStack

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import make_url

# Database settings must be in place before importing any application modules.
_resources = ExitStack()
atexit.register(_resources.close)  # Also clean up if importing the suite fails.
_data_dir = _resources.enter_context(tempfile.TemporaryDirectory(prefix="fieldnotes-tests-"))
_postgres = os.environ.get("ZHIYU_TEST_POSTGRES") == "1"
if _postgres:
    from isolated_postgres import isolated_postgres
    _test_url = _resources.enter_context(isolated_postgres())
else:
    _test_url = f"sqlite:///{_data_dir}/test.db"
os.environ.update(DATA_DIR=_data_dir, DATABASE_URL=_test_url, SERVICE_TOKEN="")

from app.config import get_settings

# Sample providers are a test fixture, never a deployable APP_MODE switch.
get_settings().app_mode = "demo"

from app.db import Base, engine, init_db
from app.main import app

_resources.callback(engine.dispose)


def pytest_unconfigure():
    _resources.close()


@pytest.fixture(autouse=True)
def clean_database(monkeypatch):
    if engine.url != make_url(_test_url):
        raise RuntimeError("Refusing to reset a database outside the isolated test environment")
    if _postgres:
        # The driver uses libpq with an explicit loopback address. HTTP and
        # browser providers must be simulated in this suite.
        def no_network(*args, **kwargs):
            raise AssertionError("Unexpected network call in isolated PostgreSQL tests")

        monkeypatch.setattr(socket, "getaddrinfo", no_network)
        monkeypatch.setattr(socket.socket, "connect", no_network)

    init_db()
    with engine.begin() as connection:
        for table in reversed(Base.metadata.sorted_tables):
            if table.name != "schema_migrations":
                connection.execute(table.delete())
    yield


@pytest.fixture
def client():
    with TestClient(app) as value:
        yield value
