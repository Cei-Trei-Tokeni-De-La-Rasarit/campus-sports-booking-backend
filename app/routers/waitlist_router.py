"""Endpoint-urile API pentru lista de așteptare (/lista-asteptare)."""

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.user import User
from app.routers.auth import get_current_user
from app.schemas.waitlist import WaitlistEntryRead, WaitlistJoin
from app.services import waitlist_service

router = APIRouter(prefix="/lista-asteptare", tags=["Rezervări"])

# Mesajele pentru erorile înscrierii, în ordinea verificărilor.
JOIN_ERRORS: dict[type[Exception], tuple[int, str]] = {
    waitlist_service.SlotNotFoundError: (404, "Slotul nu există."),
    waitlist_service.FacilityNotActiveError: (
        409,
        "Facilitatea nu poate fi rezervată acum.",
    ),
    waitlist_service.SlotAlreadyStartedError: (
        409,
        "Slotul a început deja și nu mai are listă de așteptare.",
    ),
    waitlist_service.SlotBlockedError: (
        409,
        "Slotul este blocat și nu poate fi rezervat.",
    ),
    waitlist_service.SlotFreeError: (
        409,
        "Slotul este liber: îl poți rezerva direct.",
    ),
    waitlist_service.OwnBookingError: (409, "Slotul este deja rezervat de tine."),
    waitlist_service.AlreadyOnWaitlistError: (
        409,
        "Ești deja pe lista de așteptare pentru acest slot.",
    ),
}


@router.get("", response_model=list[WaitlistEntryRead])
def list_entries(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[WaitlistEntryRead]:
    """Întoarce înscrierile utilizatorului autentificat."""
    return [
        WaitlistEntryRead.from_model(entry, place)
        for entry, place in waitlist_service.list_entries(db, current_user.id)
    ]


@router.post("", response_model=WaitlistEntryRead, status_code=status.HTTP_201_CREATED)
def join_waitlist(
    data: WaitlistJoin,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> WaitlistEntryRead:
    """Înscrie utilizatorul autentificat pe lista unui slot ocupat."""
    try:
        entry, place = waitlist_service.join_waitlist(db, current_user.id, data.slot_id)
    except tuple(JOIN_ERRORS) as error:
        status_code, message = JOIN_ERRORS[type(error)]
        raise HTTPException(status_code=status_code, detail=message) from error
    return WaitlistEntryRead.from_model(entry, place)


@router.delete("/{entry_id}", status_code=status.HTTP_204_NO_CONTENT)
def leave_waitlist(
    entry_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Scoate utilizatorul autentificat de pe o listă de așteptare."""
    try:
        waitlist_service.leave_waitlist(db, current_user.id, entry_id)
    except waitlist_service.WaitlistEntryNotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Înscrierea nu există."
        ) from error
    return Response(status_code=status.HTTP_204_NO_CONTENT)
