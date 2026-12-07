"""Test harness: a dedicated PostgreSQL database migrated with Alembic, per-test transaction rollback."""

from __future__ import annotations

import os

os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("TEST_DATABASE_URL", "postgresql+psycopg://above:above@localhost:5432/above_test")
os.environ["DATABASE_URL"] = os.environ["TEST_DATABASE_URL"]
os.environ.setdefault("AI_PROVIDER", "offline")
os.environ.setdefault("STORAGE_LOCAL_PATH", "/tmp/above-test-storage")

import pytest  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.orm import Session, sessionmaker  # noqa: E402

from alembic import command  # noqa: E402
from app.core import db as db_module  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.core.ratelimit import reset_memory  # noqa: E402

TEST_URL = os.environ["TEST_DATABASE_URL"]


def _admin_url() -> str:
    return TEST_URL.rsplit("/", 1)[0] + "/postgres"


@pytest.fixture(scope="session")
def engine():
    name = TEST_URL.rsplit("/", 1)[1]
    admin = create_engine(_admin_url(), isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))
        c.execute(text(f"CREATE DATABASE {name}"))
    admin.dispose()
    cfg = Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(os.path.dirname(__file__), "..", "alembic"))
    cfg.attributes["database_url"] = TEST_URL
    command.upgrade(cfg, "head")
    get_settings().database_url = TEST_URL
    eng = create_engine(TEST_URL)
    db_module._engine = eng
    db_module._SessionLocal = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False)
    yield eng
    eng.dispose()


@pytest.fixture()
def db(engine):
    """Session inside an outer transaction; service commits become savepoint releases; rolled back after the test."""
    conn = engine.connect()
    trans = conn.begin()
    session = Session(bind=conn, join_transaction_mode="create_savepoint", autoflush=False, expire_on_commit=False)
    reset_memory()
    yield session
    session.close()
    trans.rollback()
    conn.close()


@pytest.fixture()
def client(db):
    from app.core.db import get_db
    from app.main import app

    def _override():
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise

    app.dependency_overrides[get_db] = _override
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture()
def world(db):
    from tests.factories import build_world

    w = build_world(db)
    db.commit()  # release the setup savepoint so a failing request's rollback does not discard the world
    return w
