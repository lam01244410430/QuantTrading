import asyncio
from os import environ
from subprocess import run
from sys import executable
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from backend.database import database_url


@pytest.fixture
def replay_database():
    name = f"paper_test_{uuid4().hex}"
    url = make_url(database_url())

    async def execute(statement):
        engine = create_async_engine(url, isolation_level="AUTOCOMMIT")
        try:
            async with engine.connect() as connection:
                await connection.execute(text(statement))
        finally:
            await engine.dispose()

    asyncio.run(execute(f"CREATE DATABASE {name}"))
    try:
        dsn = url.set(database=name)
        run(
            [executable, "-m", "alembic", "-c", "backend/alembic.ini", "upgrade", "head"],
            env={**environ, "QT_DATABASE_URL": dsn.render_as_string(hide_password=False)}, check=True,
        )
        yield dsn
    finally:
        asyncio.run(execute(f"DROP DATABASE {name} WITH (FORCE)"))
