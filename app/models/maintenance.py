"""Modelul SQLAlchemy pentru tabelul maintenance."""

from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Identity, String
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class Maintenance(Base):
    """O perioadă în care facilitatea e închisă pentru mentenanță (KAN-69)."""

    __tablename__ = "maintenance"
    # Aceeași regulă ca în shemas.sql, ca modelul să descrie complet tabelul.
    __table_args__ = (CheckConstraint("ends_at > starts_at", name="maintenance_check"),)

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    facility_id: Mapped[int] = mapped_column(
        ForeignKey("facility.id", ondelete="CASCADE")
    )
    # Ora României, ca zilele și orele din calendar.
    starts_at: Mapped[datetime]
    ends_at: Mapped[datetime]
    reason: Mapped[str | None] = mapped_column(String(255))
