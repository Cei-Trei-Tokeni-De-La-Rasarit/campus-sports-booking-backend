"""Logica aplicației pentru feedback-ul (recenziile) facilităților."""

from sqlalchemy import and_, exists, or_, select
from sqlalchemy.orm import Session

from app.models.booking import Booking
from app.models.facility import Facility
from app.models.feedback import Feedback
from app.models.time_slot import TimeSlot
from app.models.user import User
from app.schemas.feedback import FeedbackData
from app.services import user_service
from app.services.facility_service import romania_now


class FacilityNotFoundError(Exception):
    """Facilitatea pentru care se trimite feedback nu există."""


class FeedbackNotFoundError(Exception):
    """Recenzia cerută nu există."""


class NotFacilityManagerError(Exception):
    """Managerul nu are alocată facilitatea recenziei."""


class NoFinishedBookingError(Exception):
    """Utilizatorul nu are nicio rezervare finalizată la facilitate."""


def has_finished_booking(db: Session, user_id: int, facility_id: int) -> bool:
    """Spune dacă utilizatorul are o rezervare confirmată care s-a încheiat.

    O rezervare e finalizată după ora de sfârșit a intervalului, în ora României.
    Rezervările anulate nu contează.
    """
    now = romania_now(db)
    ended = or_(
        TimeSlot.slot_date < now.date(),
        and_(TimeSlot.slot_date == now.date(), TimeSlot.end_time <= now.time()),
    )
    return bool(
        db.scalar(
            select(
                exists()
                .where(Booking.slot_id == TimeSlot.id)
                .where(Booking.user_id == user_id)
                .where(Booking.status == "confirmed")
                .where(TimeSlot.facility_id == facility_id)
                .where(ended)
            )
        )
    )


def create_feedback(db: Session, user_id: int, data: FeedbackData) -> Feedback:
    """Salvează recenzia, dacă utilizatorul a folosit deja facilitatea."""
    if db.get(Facility, data.facility_id) is None:
        raise FacilityNotFoundError
    if not has_finished_booking(db, user_id, data.facility_id):
        raise NoFinishedBookingError
    feedback = Feedback(
        user_id=user_id,
        facility_id=data.facility_id,
        rating=data.rating,
        comment=data.comment,
    )
    db.add(feedback)
    db.commit()
    db.refresh(feedback)
    return feedback


def list_facility_feedback(db: Session, facility_id: int) -> list[Feedback]:
    """Recenziile unei facilități, cele mai noi primele."""
    return list(
        db.scalars(
            select(Feedback)
            .where(Feedback.facility_id == facility_id)
            .order_by(Feedback.created_at.desc(), Feedback.id.desc())
        )
    )


def average_rating(reviews: list[Feedback]) -> float | None:
    """Nota medie, rotunjită la o zecimală; None dacă nu există recenzii."""
    if not reviews:
        return None
    return round(sum(review.rating for review in reviews) / len(reviews), 1)


def reply_to_feedback(
    db: Session, user: User, feedback_id: int, reply: str
) -> Feedback:
    """Salvează (sau înlocuiește) răspunsul public la o recenzie.

    Răspunde administratorul sau managerul căruia îi e alocată facilitatea.
    """
    feedback = db.get(Feedback, feedback_id)
    if feedback is None:
        raise FeedbackNotFoundError
    if user.role == "manager" and not user_service.manages_facility(
        db, user.id, feedback.facility_id
    ):
        raise NotFacilityManagerError
    feedback.manager_reply = reply
    db.commit()
    db.refresh(feedback)
    return feedback
