"""Logica aplicației pentru lista de așteptare."""

from sqlalchemy import Row, Select, and_, delete, func, or_, select
from sqlalchemy.orm import Session, aliased

from app.models.booking import Booking
from app.models.facility import Facility
from app.models.time_slot import TimeSlot
from app.models.user import User
from app.models.waitlist_entry import WaitlistEntry
from app.services import booking_service, facility_service


class SlotNotFoundError(Exception):
    """Intervalul cerut nu există."""


class FacilityNotActiveError(Exception):
    """Sala intervalului e în mentenanță sau inactivă."""


class SlotAlreadyStartedError(Exception):
    """Intervalul a început deja sau a trecut."""


class SlotBlockedError(Exception):
    """Intervalul e blocat, deci nu se va elibera prin anularea unei rezervări."""


class SlotFreeError(Exception):
    """Intervalul e liber, deci se poate rezerva direct."""


class OwnBookingError(Exception):
    """Intervalul e rezervat chiar de utilizatorul care vrea să se înscrie."""


class AlreadyOnWaitlistError(Exception):
    """Utilizatorul e deja pe lista de așteptare a intervalului."""


class WaitlistEntryNotFoundError(Exception):
    """Înscrierea nu există sau este a altui utilizator."""


def entries_with_place() -> Select:
    """Interogarea care dă înscrierile împreună cu locul lor la rând.

    Locul e numărul înscrierilor la același interval făcute până la aceasta,
    inclusiv. Când pleacă cineva din față, locul scade fără să modificăm rânduri.
    """
    other = aliased(WaitlistEntry)
    place = (
        select(func.count())
        .select_from(other)
        .where(
            other.slot_id == WaitlistEntry.slot_id,
            other.position <= WaitlistEntry.position,
        )
        .scalar_subquery()
    )
    return select(WaitlistEntry, place.label("place"))


def list_entries(db: Session, user_id: int) -> list[Row[tuple[WaitlistEntry, int]]]:
    """Înscrierile utilizatorului la intervale neîncepute, în ordinea lor."""
    now = facility_service.romania_now(db)
    not_started = or_(
        TimeSlot.slot_date > now.date(),
        and_(TimeSlot.slot_date == now.date(), TimeSlot.start_time > now.time()),
    )
    query = (
        entries_with_place()
        .join(TimeSlot, WaitlistEntry.slot_id == TimeSlot.id)
        .where(WaitlistEntry.user_id == user_id, not_started)
        .order_by(TimeSlot.slot_date, TimeSlot.start_time, WaitlistEntry.id)
    )
    return list(db.execute(query))


def join_waitlist(db: Session, user_id: int, slot_id: int) -> tuple[WaitlistEntry, int]:
    """Înscrie utilizatorul la coada listei; întoarce înscrierea și locul.

    Ridică SlotNotFoundError, FacilityNotActiveError, SlotAlreadyStartedError,
    SlotBlockedError, SlotFreeError, OwnBookingError sau AlreadyOnWaitlistError.
    """
    slot = db.get(TimeSlot, slot_id)
    if slot is None:
        raise SlotNotFoundError()

    # Blocăm rândurile până la finalul tranzacției, mereu în ordinea sală,
    # utilizator, interval, ca două cereri să nu se aștepte una pe alta
    # (deadlock). Cu intervalul blocat, înscrierile la el se fac pe rând, deci
    # primesc poziții diferite, iar starea lui nu se schimbă sub verificări.
    facility = db.get(
        Facility,
        slot.facility_id,
        populate_existing=True,
        with_for_update={"read": True},
    )
    db.execute(select(User.id).where(User.id == user_id).with_for_update())
    slot = db.get(TimeSlot, slot_id, populate_existing=True, with_for_update=True)
    try:
        # Sala sau intervalul pot fi șterse chiar înainte de blocare.
        if facility is None or slot is None:
            raise SlotNotFoundError()
        check_can_join(db, user_id, facility, slot)
    except Exception:
        db.rollback()
        raise

    last_position = db.scalar(
        select(func.max(WaitlistEntry.position)).where(WaitlistEntry.slot_id == slot_id)
    )
    entry = WaitlistEntry(
        user_id=user_id,
        slot_id=slot_id,
        position=(last_position or 0) + 1,
        # În UTC, ca data creării rezervărilor.
        joined_at=func.timezone("UTC", func.now()),
    )
    db.add(entry)
    db.flush()
    # Locul se citește înainte de commit, cât intervalul e încă blocat.
    _, place = db.execute(
        entries_with_place().where(WaitlistEntry.id == entry.id)
    ).one()
    db.commit()
    db.refresh(entry)
    return entry, place


def check_can_join(
    db: Session, user_id: int, facility: Facility, slot: TimeSlot
) -> None:
    """Verifică regulile înscrierii și ridică eroarea potrivită."""
    if facility.status != "active":
        raise FacilityNotActiveError()
    if booking_service.has_started(db, slot):
        raise SlotAlreadyStartedError()
    if slot.status == "blocked":
        raise SlotBlockedError()
    if slot.status == "free":
        raise SlotFreeError()

    own_booking = select(Booking.id).where(
        Booking.slot_id == slot.id,
        Booking.user_id == user_id,
        Booking.status == "confirmed",
    )
    if db.scalar(own_booking) is not None:
        raise OwnBookingError()
    own_entry = select(WaitlistEntry.id).where(
        WaitlistEntry.slot_id == slot.id, WaitlistEntry.user_id == user_id
    )
    if db.scalar(own_entry) is not None:
        raise AlreadyOnWaitlistError()


def leave_waitlist(db: Session, user_id: int, entry_id: int) -> None:
    """Șterge înscrierea utilizatorului; cei de după el avansează.

    Înscrierea altcuiva primește același răspuns ca una inexistentă
    (WaitlistEntryNotFoundError).
    """
    # Un id în afara coloanei INT ar da eroare în PostgreSQL (500).
    if not 1 <= entry_id <= facility_service.MAX_DB_ID:
        raise WaitlistEntryNotFoundError()
    result = db.execute(
        delete(WaitlistEntry).where(
            WaitlistEntry.id == entry_id, WaitlistEntry.user_id == user_id
        )
    )
    db.commit()
    if result.rowcount == 0:
        raise WaitlistEntryNotFoundError()
