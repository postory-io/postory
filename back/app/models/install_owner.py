"""Who runs this installation: at most one row, written by the sign-up that held OWNER_CODE (services/owner.py).
It outlives its user, so an installation whose accounts were all deleted is not up for taking again."""

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, SmallInteger, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class InstallOwner(Base):
    __tablename__ = "install_owner"
    __table_args__ = (CheckConstraint("id = 1", name="ck_install_owner_single"),)

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, autoincrement=False, default=1)
    user_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    claimed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
