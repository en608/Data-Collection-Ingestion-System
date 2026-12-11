import os
import tempfile

_test_dir = tempfile.TemporaryDirectory(prefix="fieldnotes-tests-")
os.environ["DATA_DIR"] = _test_dir.name
os.environ["DATABASE_URL"] = f"sqlite:///{_test_dir.name}/test.db"
os.environ["SERVICE_TOKEN"] = ""

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings

# Sample providers are a test fixture, never a deployable APP_MODE switch.
# Inject before importing modules that capture the shared settings instance.
get_settings().app_mode = "demo"

from app.db import Base, SessionLocal, engine, init_db
from app.main import app


@pytest.fixture(autouse=True)
def clean_database():
    init_db()
    with engine.begin() as connection:
        for table in reversed(Base.metadata.sorted_tables):
            connection.execute(table.delete())
    yield


@pytest.fixture
def client():
    with TestClient(app) as value:
        yield value

