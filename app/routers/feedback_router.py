"""Endpoint-urile API pentru feedback (/feedback)."""

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.user import User
from app.routers.auth import get_current_user
from app.schemas.feedback import FeedbackData, FeedbackRead
from app.services import feedback_service

router = APIRouter(prefix="/feedback", tags=["Notificări și Feedback"])


@router.post("", response_model=FeedbackRead, status_code=status.HTTP_201_CREATED)
def create_feedback(
    data: FeedbackData,
    response: Response,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> FeedbackRead:
    """Trimite recenzia, doar după o rezervare finalizată la facilitate.

    Fiecare utilizator are o singură recenzie per sală: prima primește 201,
    următoarele o înlocuiesc și primesc 200.
    """
    try:
        feedback, created = feedback_service.save_feedback(db, current_user.id, data)
    except feedback_service.FacilityNotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Facilitatea nu există."
        ) from error
    except feedback_service.NoFinishedBookingError as error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Poți lăsa o recenzie doar după o rezervare finalizată "
                "la această facilitate."
            ),
        ) from error
    if not created:
        response.status_code = status.HTTP_200_OK
    return FeedbackRead.from_model(feedback)


@router.get("/mele", response_model=list[FeedbackRead])
def list_my_feedback(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[FeedbackRead]:
    """Recenziile utilizatorului autentificat, ca să le poată modifica."""
    reviews = feedback_service.list_user_feedback(db, current_user.id)
    return [FeedbackRead.from_model(review) for review in reviews]
