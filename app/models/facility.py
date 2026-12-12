"""Modelul SQLAlchemy pentru tabelul facility."""

from sqlalchemy import CheckConstraint, Identity, String
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class Facility(Base):
    """O facilitate sportivă (sală, teren, bazin) din campus."""

    __tablename__ = "facility"
    __table_args__ = (
        CheckConstraint("capacity > 0", name="ck_facility_capacity_positive"),
        CheckConstraint(
            "status IN ('active', 'inactive', 'under_maintenance')",
            name="ck_facility_status",
        ),
        CheckConstraint(
            "slot_minutes IN (60, 90, 120)", name="ck_facility_slot_minutes"
        ),
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    sport: Mapped[str] = mapped_column(String(50))
    location: Mapped[str] = mapped_column(String(150))
    capacity: Mapped[int]
    schedule: Mapped[str | None] = mapped_column(String(200))
    # Descrierea sălii din catalog (opțională, KAN-145).
    description: Mapped[str | None] = mapped_column(String(1000))
    status: Mapped[str] = mapped_column(String(20), server_default="active")
    # Durata unui interval din calendar, în minute (60, 90 sau 120).
    slot_minutes: Mapped[int] = mapped_column(server_default="120")
