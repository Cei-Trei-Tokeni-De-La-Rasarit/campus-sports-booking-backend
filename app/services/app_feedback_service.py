"""Logica aplicației pentru părerile despre aplicație (KAN-148)."""

from sqlalchemy import func, literal_column, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models.app_feedback import AppFeedback
from app.schemas.feedback import AppFeedbackData


def save_app_feedback(
    db: Session, user_id: int, data: AppFeedbackData
) -> tuple[AppFeedback, bool]:
    """Salvează părerea utilizatorului despre aplicație.

    Fiecare utilizator are o singură părere: dacă are deja una, nota,
    comentariul și data se înlocuiesc. Întoarce părerea și True dacă a fost
    creată acum, False dacă a fost actualizată. ON CONFLICT: două cereri
    trimise deodată nu dau eroare.
    """
    # Data se salvează în UTC, ca la recenziile sălilor.
    now_utc = func.timezone("UTC", func.now())
    statement = insert(AppFeedback).values(
        user_id=user_id,
        rating=data.rating,
        comment=data.comment,
        created_at=now_utc,
    )
    statement = statement.on_conflict_do_update(
        index_elements=[AppFeedback.user_id],
        set_={
            "rating": statement.excluded.rating,
            "comment": statement.excluded.comment,
            "created_at": now_utc,
        },
        # xmax = 0 doar pentru rândul inserat acum, nu pentru cel actualizat.
    ).returning(AppFeedback, literal_column("xmax = 0"))
    feedback, created = db.execute(
        statement, execution_options={"populate_existing": True}
    ).one()
    db.commit()
    return feedback, bool(created)


def get_user_app_feedback(db: Session, user_id: int) -> AppFeedback | None:
    """Părerea utilizatorului despre aplicație sau None dacă nu are."""
    return db.scalar(select(AppFeedback).where(AppFeedback.user_id == user_id))


def list_app_feedback(db: Session) -> list[AppFeedback]:
    """Toate părerile despre aplicație, cele mai noi primele."""
    return list(
        db.scalars(
            select(AppFeedback).order_by(
                AppFeedback.created_at.desc(), AppFeedback.id.desc()
            )
        )
    )


def average_rating(opinions: list[AppFeedback]) -> float | None:
    """Nota medie, rotunjită la o zecimală; None dacă nu există păreri."""
    if not opinions:
        return None
    return round(sum(opinion.rating for opinion in opinions) / len(opinions), 1)
