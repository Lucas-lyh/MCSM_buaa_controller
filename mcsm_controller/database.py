from collections.abc import Generator
from pathlib import Path

from sqlalchemy import inspect, text
from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

DATABASE_URL = "sqlite:///./mcsm_controller.db"


class Base(DeclarativeBase):
    pass


engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


def init_db() -> None:
    from mcsm_controller import models  # noqa: F401

    Base.metadata.create_all(bind=engine)
    ensure_schema()


def ensure_schema() -> None:
    inspector = inspect(engine)
    if "instance_permissions" not in inspector.get_table_names():
        return
    columns = {column["name"] for column in inspector.get_columns("instance_permissions")}
    missing_columns = {
        "can_kill": "ALTER TABLE instance_permissions ADD COLUMN can_kill BOOLEAN DEFAULT 0 NOT NULL",
        "can_auto_restart": (
            "ALTER TABLE instance_permissions "
            "ADD COLUMN can_auto_restart BOOLEAN DEFAULT 0 NOT NULL"
        ),
    }
    with engine.begin() as connection:
        for column_name, statement in missing_columns.items():
            if column_name not in columns:
                connection.execute(text(statement))


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def database_path() -> Path:
    return Path("mcsm_controller.db")
