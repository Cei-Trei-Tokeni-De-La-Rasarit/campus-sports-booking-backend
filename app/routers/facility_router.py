"""Endpoint-urile API pentru facilități (/facilitati)."""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.core.dependencies import require_admin, require_manager_or_admin
from app.database import get_db
from app.models.facility import Facility
from app.models.user import User
from app.schemas.facility import FacilityData, FacilityFilters, FacilityRead
from app.schemas.feedback import FacilityFeedbackRead, FeedbackPublicRead
from app.schemas.maintenance import (
    ActiveMaintenanceRead,
    MaintenanceCancelled,
    MaintenanceData,
    MaintenanceRead,
)
from app.schemas.regulation import RegulationData, RegulationRead
from app.schemas.schedule import (
    ScheduleData,
    ScheduleDayRead,
    ScheduleRead,
    ScheduleUpdateRead,
)
from app.schemas.time_slot import SlotRead
from app.services import (
    facility_service,
    feedback_service,
    maintenance_service,
    regulation_service,
    schedule_service,
    time_slot_service,
    user_service,
)

router = APIRouter(prefix="/facilitati", tags=["Facilități"])


def get_existing_facility(facility_id: int, db: Session = Depends(get_db)) -> Facility:
    """Întoarce facilitatea cerută sau răspunde cu 404 dacă nu există."""
    facility = facility_service.get_facility(db, facility_id)
    if facility is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Facilitatea nu există."
        )
    return facility


def require_facility_editor(
    facility: Facility = Depends(get_existing_facility),
    current_user: User = Depends(require_manager_or_admin),
    db: Session = Depends(get_db),
) -> Facility:
    """Lasă mai departe doar administratorul sau managerul facilității (KAN-94).

    Un manager primește 403 pentru o facilitate care nu i-a fost alocată.
    """
    if current_user.role == "manager" and not user_service.manages_facility(
        db, current_user.id, facility.id
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Poți modifica doar facilitățile alocate ție.",
        )
    return facility


@router.get("", response_model=list[FacilityRead])
def list_facilities(
    filters: Annotated[FacilityFilters, Query()], db: Session = Depends(get_db)
) -> list[FacilityRead]:
    """Catalogul facilităților active, cu filtre opționale."""
    facilities = facility_service.list_facilities(db, filters)
    return [FacilityRead.from_model(f) for f in facilities]


# Calea fixă „/toate” stă înaintea lui „/{facility_id}”, ca să nu fie citită
# drept un id.
@router.get("/toate", response_model=list[FacilityRead])
def list_all_facilities(
    db: Session = Depends(get_db),
    _: User = Depends(require_manager_or_admin),
) -> list[FacilityRead]:
    """Toate facilitățile, inclusiv cele în mentenanță sau inactive.

    Pagina de administrare are nevoie de ele ca să le poată reactiva; catalogul
    public le ascunde. Doar pentru manager și administrator.
    """
    facilities = facility_service.list_all_facilities(db)
    return [FacilityRead.from_model(facility) for facility in facilities]


@router.get("/{facility_id}", response_model=FacilityRead)
def get_facility(
    facility: Facility = Depends(get_existing_facility),
) -> FacilityRead:
    """Detaliile unei facilități."""
    return FacilityRead.from_model(facility)


@router.get("/{facility_id}/regulament", response_model=RegulationRead)
def get_facility_regulation(
    facility: Facility = Depends(get_existing_facility),
    db: Session = Depends(get_db),
) -> RegulationRead:
    """Întoarce regulamentul public al unei facilități."""
    regulation = regulation_service.get_regulation(db, facility.id)
    if regulation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Facilitatea nu are regulament.",
        )
    return RegulationRead.from_model(regulation)


@router.get("/{facility_id}/feedback", response_model=FacilityFeedbackRead)
def get_facility_feedback(
    facility: Facility = Depends(get_existing_facility),
    db: Session = Depends(get_db),
) -> FacilityFeedbackRead:
    """Recenziile publice ale unei facilități și nota medie (KAN-66).

    Lista e publică, deci nu arată cine a scris fiecare recenzie.
    """
    reviews = feedback_service.list_facility_feedback(db, facility.id)
    return FacilityFeedbackRead(
        average_rating=feedback_service.average_rating(reviews),
        reviews=[FeedbackPublicRead.from_model(review) for review in reviews],
    )


@router.put("/{facility_id}/regulament", response_model=RegulationRead)
def update_facility_regulation(
    data: RegulationData,
    facility: Facility = Depends(require_facility_editor),
    db: Session = Depends(get_db),
) -> RegulationRead:
    """Înlocuiește regulamentul (administratorul sau managerul facilității).

    Dacă facilitatea nu are încă regulament, îl creează.
    """
    regulation = regulation_service.save_regulation(db, facility.id, data.content)
    return RegulationRead.from_model(regulation)


@router.post("", response_model=FacilityRead, status_code=status.HTTP_201_CREATED)
def create_facility(
    data: FacilityData,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
) -> FacilityRead:
    """Adaugă o facilitate (doar administrator)."""
    return FacilityRead.from_model(facility_service.create_facility(db, data))


@router.put("/{facility_id}", response_model=FacilityRead)
def update_facility(
    data: FacilityData,
    facility: Facility = Depends(require_facility_editor),
    db: Session = Depends(get_db),
) -> FacilityRead:
    """Editează o facilitate (administratorul sau managerul ei).

    Pentru dezactivare se trimite status = inactiva.
    """
    return FacilityRead.from_model(facility_service.update_facility(db, facility, data))


@router.delete("/{facility_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_facility(
    facility: Facility = Depends(get_existing_facility),
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
) -> Response:
    """Șterge o facilitate care nu are rezervări (doar administrator)."""
    try:
        facility_service.delete_facility(db, facility)
    except facility_service.FacilityHasBookingsError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Facilitatea are rezervări și nu poate fi ștearsă. "
            "Dezactiveaz-o cu status = inactiva.",
        ) from error
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{facility_id}/sloturi", response_model=list[SlotRead])
def list_facility_slots(
    start: date = Query(alias="de_la"),
    end: date = Query(alias="pana_la"),
    facility: Facility = Depends(get_existing_facility),
    db: Session = Depends(get_db),
) -> list[SlotRead]:
    """Calendarul unei facilități: sloturile dintre două date, cu starea lor."""
    try:
        slots = time_slot_service.list_slots(db, facility, start, end)
    except time_slot_service.InvalidPeriodError as error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Date invalide. {error}",
        ) from error
    return [SlotRead.from_model(slot) for slot in slots]


@router.post(
    "/{facility_id}/mentenanta",
    response_model=MaintenanceRead,
    status_code=status.HTTP_201_CREATED,
)
def schedule_facility_maintenance(
    data: MaintenanceData,
    facility: Facility = Depends(require_facility_editor),
    db: Session = Depends(get_db),
) -> MaintenanceRead:
    """Blochează facilitatea pentru o perioadă (administratorul sau managerul ei).

    Rezervările din perioadă se anulează, iar clienții sunt anunțați.
    """
    try:
        maintenance, cancelled = maintenance_service.schedule_maintenance(
            db, facility, data
        )
    except maintenance_service.MaintenanceInPastError as error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Date invalide. Mentenanța trebuie să înceapă în viitor.",
        ) from error
    return MaintenanceRead.from_model(maintenance, cancelled)


@router.get("/{facility_id}/mentenanta", response_model=list[ActiveMaintenanceRead])
def list_facility_maintenance(
    facility: Facility = Depends(require_facility_editor),
    db: Session = Depends(get_db),
) -> list[ActiveMaintenanceRead]:
    """Mentenanțele care nu s-au încheiat (administratorul sau managerul sălii)."""
    return [
        ActiveMaintenanceRead.from_model(maintenance)
        for maintenance in maintenance_service.list_active_maintenance(db, facility.id)
    ]


@router.delete(
    "/{facility_id}/mentenanta/{maintenance_id}",
    response_model=MaintenanceCancelled,
)
def cancel_facility_maintenance(
    maintenance_id: int,
    facility: Facility = Depends(require_facility_editor),
    db: Session = Depends(get_db),
) -> MaintenanceCancelled:
    """Șterge o mentenanță: intervalele ei redevin libere (KAN-154).

    Rezervările anulate de mentenanță nu se refac.
    """
    try:
        freed = maintenance_service.cancel_maintenance(db, facility, maintenance_id)
    except maintenance_service.MaintenanceNotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Mentenanța nu există pentru această facilitate.",
        ) from error
    except maintenance_service.MaintenanceEndedError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Mentenanța s-a încheiat deja și nu mai poate fi anulată.",
        ) from error
    return MaintenanceCancelled(freed_slots=freed)


def read_schedule(db: Session, facility: Facility) -> ScheduleRead:
    """Programul facilității, cu zilele în ordine (luni prima)."""
    days = schedule_service.get_schedule(db, facility.id)
    return ScheduleRead(
        slot_minutes=facility.slot_minutes,
        days=[ScheduleDayRead.from_model(day) for day in days],
    )


@router.get("/{facility_id}/program", response_model=ScheduleRead)
def get_facility_schedule(
    facility: Facility = Depends(get_existing_facility),
    db: Session = Depends(get_db),
) -> ScheduleRead:
    """Programul pe zile al unei facilități (public)."""
    return read_schedule(db, facility)


@router.put("/{facility_id}/program", response_model=ScheduleUpdateRead)
def update_facility_schedule(
    data: ScheduleData,
    facility: Facility = Depends(require_facility_editor),
    db: Session = Depends(get_db),
) -> ScheduleUpdateRead:
    """Înlocuiește programul (administratorul sau managerul facilității).

    Intervalele libere din afara noului program dispar din calendar;
    rezervările rămân, iar răspunsul spune câte sunt în afara programului.
    """
    bookings_outside = schedule_service.replace_schedule(db, facility, data)
    schedule = read_schedule(db, facility)
    return ScheduleUpdateRead(
        slot_minutes=schedule.slot_minutes,
        days=schedule.days,
        bookings_outside=bookings_outside,
    )
