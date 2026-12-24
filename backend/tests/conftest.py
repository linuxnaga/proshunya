import os

import pytest

TEST_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+psycopg://proshunya:proshunya@localhost:5432/proshunya_test",
)
# Tests delete all data, so they never use the app's own database setting.
assert TEST_URL.endswith("_test"), "TEST_DATABASE_URL must name a database ending in _test"
os.environ["DATABASE_URL"] = TEST_URL
os.environ["ALPACA_KEY_ID"] = ""
os.environ["ALPACA_SECRET_KEY"] = ""
os.environ["ANTHROPIC_API_KEY"] = ""

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app import auth  # noqa: E402
from app.db import Base, engine  # noqa: E402
from app.main import app  # noqa: E402

OWNER = {"email": "owner@example.com", "password": "a long test password"}


@pytest.fixture(scope="session")
def database():
    config = Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))
    command.upgrade(config, "head")


@pytest.fixture
def client(database):
    tables = ", ".join(t.name for t in Base.metadata.sorted_tables)
    with engine.begin() as connection:
        connection.execute(text(f"truncate {tables} restart identity cascade"))
    auth.failures.clear()
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def owner(client):
    assert client.post("/api/auth/setup", json=OWNER).status_code == 204
    return client
