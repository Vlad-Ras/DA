from urllib.parse import quote_plus

from sqlalchemy import MetaData, create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from files.config import settings

SCHEMA = settings.da_db_schema


class Base(DeclarativeBase):
    metadata = MetaData(schema=SCHEMA)


def _build_url(user: str, password: str) -> str:
    return (
        f"postgresql+psycopg://{quote_plus(user)}:{quote_plus(password)}"
        f"@{settings.da_db_host}:{settings.da_db_port}/{settings.da_db_name}"
    )


engine = create_engine(
    _build_url(settings.da_db_user, settings.da_db_password),
    pool_pre_ping=True,
    pool_size=5,
    max_overflow=10,
    future=True,
)

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)


def get_session():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()