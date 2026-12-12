"""Modelul SQLAlchemy pentru tabelul app_feedback (KAN-148)."""

from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Identity, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class AppFeedback(Base):
    """Părerea unui utilizator despre aplicație (notă și comentariu).

    Spre deosebire de recenziile sălilor (`Feedback`), nu ține de o facilitate
    și nu cere o rezervare. Fiecare utilizator are o singură părere.
    """

    __tablename__ = "app_feedback"
    # Aceleași reguli ca în shemas.sql, ca modelul să descrie complet tabelul.
    __table_args__ = (
        CheckConstraint("rating BETWEEN 1 AND 5", name="ck_app_feedback_rating"),
    )

    id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"), unique=True
    )
    rating: Mapped[int]
    comment: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
