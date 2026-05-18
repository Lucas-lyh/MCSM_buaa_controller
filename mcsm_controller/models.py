from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from mcsm_controller.database import Base


def utc_now() -> datetime:
    return datetime.now(UTC)


class Account(Base):
    __tablename__ = "accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    role: Mapped[str] = mapped_column(String(16), index=True)
    password_hash: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


class McsmSettings(Base):
    __tablename__ = "mcsm_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    base_url: Mapped[str] = mapped_column(Text, default="")
    api_key: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)


class InstancePermission(Base):
    __tablename__ = "instance_permissions"
    __table_args__ = (
        UniqueConstraint("daemon_id", "instance_uuid", name="uq_instance_identity"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    daemon_id: Mapped[str] = mapped_column(String(128), index=True)
    instance_uuid: Mapped[str] = mapped_column(String(128), index=True)
    instance_name: Mapped[str] = mapped_column(String(255), default="")
    daemon_name: Mapped[str] = mapped_column(String(255), default="")
    can_start: Mapped[bool] = mapped_column(Boolean, default=False)
    can_stop: Mapped[bool] = mapped_column(Boolean, default=False)
    can_restart: Mapped[bool] = mapped_column(Boolean, default=False)
    can_kill: Mapped[bool] = mapped_column(Boolean, default=False)
    can_auto_restart: Mapped[bool] = mapped_column(Boolean, default=False)
    last_status: Mapped[str] = mapped_column(String(64), default="unknown")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)
