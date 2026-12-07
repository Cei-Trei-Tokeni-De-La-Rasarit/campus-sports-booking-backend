"""Modelul SQLAlchemy pentru tabelul waitlist_entry."""

from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Identity, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.models.time_slot import TimeSlot


class WaitlistEntry(Base):
    """Înscrierea unui utilizator pe lista de așteptare a unui interval."""

    __tablename__ = "waitlist_entry"
    # Aceleași reguli ca în shemas.sql, ca modelul să descrie complet tabelul.
    __table_args__ = (
        CheckConstraint("position > 0", name="ck_waitlist_entry_position"),
        UniqueConstraint("slot_id", "user_id", name="uq_waitlist_entry_slot_user"),
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id", ondelete="CASCADE"))
    slot_id: Mapped[int] = mapped_column(ForeignKey("time_slot.id", ondelete="CASCADE"))
    # Numărul de ordine primit la înscriere; nu se schimbă când pleacă alții.
    position: Mapped[int]
    joined_at: Mapped[datetime] = mapped_column(server_default=func.now())
    # Când i s-a oferit intervalul eliberat (UTC); None = încă așteaptă (KAN-63).
    offered_at: Mapped[datetime | None]

    # Intervalul așteptat, ca răspunsul să-l poată include complet.
    slot: Mapped[TimeSlot] = relationship()
