from sqlalchemy import MetaData, create_engine
from sqlalchemy.engine import URL
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from files.config import settings

SCHEMA = settings.da_db_schema


class Base(DeclarativeBase):
    metadata = MetaData(schema=SCHEMA)


def build_url(user: str, password: str) -> URL:
    return URL.create(
        "postgresql+psycopg", username=user, password=password,
        host=settings.da_db_host, port=settings.da_db_port, database=settings.da_db_name,
    )


engine = create_engine(
    build_url(settings.da_db_user, settings.da_db_password),
    pool_pre_ping=True,
    connect_args={"connect_timeout": 3},
    pool_timeout=3,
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
