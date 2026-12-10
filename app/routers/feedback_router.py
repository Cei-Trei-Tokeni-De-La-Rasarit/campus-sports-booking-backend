"""Endpoint-urile API pentru feedback (/feedback)."""

from fastapi import APIRouter, Depends, HTTPException, status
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
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> FeedbackRead:
    """Trimite o recenzie, doar după o rezervare finalizată la facilitate."""
    try:
        feedback = feedback_service.create_feedback(db, current_user.id, data)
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
    return FeedbackRead.from_model(feedback)
