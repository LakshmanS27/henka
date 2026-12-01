from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker


class Database:
    """Production is PostgreSQL; an injected engine permits isolated unit tests."""

    def __init__(self, url: str, *, engine: Engine | None = None) -> None:
        if engine is None and not url.startswith("postgresql"):
            raise ValueError("HENKA server persistence requires PostgreSQL")
        self.engine = engine or create_engine(url, pool_pre_ping=True, pool_size=5, max_overflow=5)
        self.sessions = sessionmaker(self.engine, expire_on_commit=False)

    @contextmanager
    def session(self) -> Iterator[Session]:
        with self.sessions() as session, session.begin():
            yield session

    def close(self) -> None:
        self.engine.dispose()
