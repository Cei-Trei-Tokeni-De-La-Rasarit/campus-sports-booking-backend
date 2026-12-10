"""Endpoint-urile API pentru lista de așteptare (/lista-asteptare)."""

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.user import User
from app.routers.auth import get_current_user
from app.schemas.booking import BookingRead
from app.schemas.waitlist import WaitlistConfirm, WaitlistEntryRead, WaitlistJoin
from app.services import booking_service, waitlist_service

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


# Mesajele pentru erorile confirmării (KAN-63), în ordinea verificărilor.
CONFIRM_ERRORS: dict[type[Exception], tuple[int, str]] = {
    waitlist_service.WaitlistEntryNotFoundError: (404, "Înscrierea nu există."),
    waitlist_service.OfferExpiredError: (
        409,
        "Timpul de confirmare a expirat și ai ieșit de pe listă.",
    ),
    waitlist_service.NoOfferError: (
        409,
        "Slotul nu ți-a fost oferit: nu s-a eliberat încă sau nu ești primul pe listă.",
    ),
    waitlist_service.FacilityNotActiveError: (
        409,
        "Facilitatea nu poate fi rezervată acum.",
    ),
    waitlist_service.SlotAlreadyStartedError: (
        409,
        "Slotul a început deja și nu mai poate fi rezervat.",
    ),
    waitlist_service.SlotBlockedError: (
        409,
        "Slotul este blocat și nu poate fi rezervat.",
    ),
    booking_service.OverlappingBookingError: (
        409,
        "Ai deja o rezervare care se suprapune cu acest interval.",
    ),
    booking_service.TooManyBookingsError: (
        409,
        f"Poți avea cel mult {booking_service.MAX_ACTIVE_BOOKINGS} rezervări active.",
    ),
    booking_service.SlotNotAvailableError: (409, "Slotul nu mai este liber."),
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


@router.post(
    "/{entry_id}/confirmare",
    response_model=BookingRead,
    status_code=status.HTTP_201_CREATED,
)
def confirm_offer(
    entry_id: int,
    data: WaitlistConfirm,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BookingRead:
    """Preia slotul eliberat: înscrierea devine rezervare (KAN-63).

    Ca la o rezervare normală, regulamentul sălii trebuie acceptat (KAN-140);
    fără el, schema dă 400 înaintea oricărei alte verificări.
    """
    try:
        booking = waitlist_service.confirm_offer(db, current_user.id, entry_id)
    except tuple(CONFIRM_ERRORS) as error:
        status_code, message = CONFIRM_ERRORS[type(error)]
        raise HTTPException(status_code=status_code, detail=message) from error
    return BookingRead.from_model(booking)
