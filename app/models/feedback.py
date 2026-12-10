"""Modelul SQLAlchemy pentru tabelul feedback."""

from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Identity, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class Feedback(Base):
    """Recenzia unui utilizator pentru o facilitate (notă și comentariu)."""

    __tablename__ = "feedback"
    # Aceeași regulă ca în shemas.sql, ca modelul să descrie complet tabelul.
    __table_args__ = (
        CheckConstraint("rating BETWEEN 1 AND 5", name="ck_feedback_rating"),
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id", ondelete="CASCADE"))
    facility_id: Mapped[int] = mapped_column(
        ForeignKey("facility.id", ondelete="CASCADE")
    )
    rating: Mapped[int]
    comment: Mapped[str | None] = mapped_column(Text)
    manager_reply: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
