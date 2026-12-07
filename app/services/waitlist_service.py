"""Logica aplicației pentru lista de așteptare."""

from sqlalchemy import Row, Select, and_, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

from app.models.booking import Booking
from app.models.facility import Facility
from app.models.time_slot import TimeSlot
from app.models.waitlist_entry import WaitlistEntry
from app.services import (
    booking_service,
    facility_service,
    notification_service,
    waitlist_offer_service,
)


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


class NoOfferError(Exception):
    """Intervalul nu i-a fost oferit (nu s-a eliberat sau nu e primul)."""


class OfferExpiredError(Exception):
    """Cele 30 de minute pentru confirmare au trecut."""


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
    # Ofertele expirate se rezolvă întâi, ca lista să arate starea de acum.
    waitlist_offer_service.process_expired_offers(db)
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
    # Un interval ținut pentru o ofertă expirată poate deveni liber acum.
    waitlist_offer_service.process_expired_offers(db)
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
    booking_service.lock_user(db, user_id)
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
    entry = db.get(WaitlistEntry, entry_id)
    if entry is None or entry.user_id != user_id:
        raise WaitlistEntryNotFoundError()
    # Ora se citește înainte de blocări, ca în restul serviciilor.
    now = facility_service.romania_now(db)

    # Sala și intervalul se blochează înaintea înscrierii, în ordinea folosită
    # peste tot: dacă pleacă cel căruia i s-a oferit intervalul, oferta trece
    # la următorul în aceeași tranzacție.
    waitlist_offer_service.lock_slot(db, entry.slot.facility_id, entry.slot_id)
    entry = db.scalars(
        select(WaitlistEntry)
        .where(WaitlistEntry.id == entry_id, WaitlistEntry.user_id == user_id)
        .with_for_update()
    ).first()
    if entry is None:
        # A plecat sau a confirmat chiar acum, printr-o altă cerere.
        db.rollback()
        raise WaitlistEntryNotFoundError()
    slot_id, was_offered = entry.slot_id, entry.offered_at is not None
    db.delete(entry)
    db.flush()
    if was_offered:
        waitlist_offer_service.release_held_slot(db, slot_id)
        waitlist_offer_service.offer_slot(db, slot_id, now)
    db.commit()


def confirm_offer(db: Session, user_id: int, entry_id: int) -> Booking:
    """Transformă oferta primită de pe listă în rezervare (KAN-63).

    Doar cel căruia i s-a oferit intervalul, în cele 30 de minute. Se aplică
    aceleași reguli ca la o rezervare nouă (suprapunere, numărul maxim).
    Înscrierea dispare, iar utilizatorul primește notificarea de confirmare.

    Ridică WaitlistEntryNotFoundError, NoOfferError, OfferExpiredError,
    FacilityNotActiveError, SlotAlreadyStartedError, SlotBlockedError sau
    erorile rezervării: OverlappingBookingError, TooManyBookingsError,
    SlotNotAvailableError.
    """
    if not 1 <= entry_id <= facility_service.MAX_DB_ID:
        raise WaitlistEntryNotFoundError()
    entry = db.get(WaitlistEntry, entry_id)
    if entry is None or entry.user_id != user_id:
        raise WaitlistEntryNotFoundError()
    expired = db.scalar(
        select(waitlist_offer_service.offer_expired()).where(
            WaitlistEntry.id == entry_id
        )
    )
    # Rezolvăm ofertele expirate (și pe a lui), apoi răspundem: 409, nu 404,
    # ca utilizatorul să afle că a pierdut locul din cauza timpului.
    waitlist_offer_service.process_expired_offers(db)
    if expired:
        raise OfferExpiredError()
    # După commit, înscrierea se recitește: o altă cerere (de exemplu, un al
    # doilea click pe „Confirmă”) poate să o fi șters între timp.
    entry = db.scalars(
        select(WaitlistEntry).where(
            WaitlistEntry.id == entry_id, WaitlistEntry.user_id == user_id
        )
    ).first()
    if entry is None:
        raise WaitlistEntryNotFoundError()
    if entry.offered_at is None:
        raise NoOfferError()

    slot = entry.slot
    facility = db.get(Facility, slot.facility_id)
    if facility.status != "active":
        raise FacilityNotActiveError()
    if booking_service.has_started(db, slot):
        raise SlotAlreadyStartedError()

    booking_service.lock_facility(db, facility.id)
    booking_service.lock_user(db, user_id)
    slot = db.get(TimeSlot, slot.id, populate_existing=True, with_for_update=True)
    entry = db.scalars(
        select(WaitlistEntry)
        .where(
            WaitlistEntry.id == entry_id,
            WaitlistEntry.offered_at.is_not(None),
            ~waitlist_offer_service.offer_expired(),
        )
        .with_for_update()
    ).first()
    try:
        # Oferta poate expira sau înscrierea poate fi ștearsă cât așteptăm.
        if entry is None:
            raise OfferExpiredError()
        if slot.status == "blocked":
            raise SlotBlockedError()
        if booking_service.has_overlapping_booking(db, user_id, slot):
            raise booking_service.OverlappingBookingError()
        if (
            booking_service.count_active_bookings(db, user_id)
            >= booking_service.MAX_ACTIVE_BOOKINGS
        ):
            raise booking_service.TooManyBookingsError()
    except Exception:
        db.rollback()
        raise

    # Intervalul e deja ținut pentru el („booked”); îl marcăm oricum ocupat.
    db.execute(update(TimeSlot).where(TimeSlot.id == slot.id).values(status="booked"))
    booking = Booking(
        user_id=user_id,
        slot_id=slot.id,
        created_at=func.timezone("UTC", func.now()),
    )
    db.add(booking)
    db.delete(entry)
    notification_service.add_notification(
        db,
        user_id,
        "confirmation",
        notification_service.describe_slot(facility, slot),
    )
    try:
        db.commit()
    except IntegrityError as error:
        # Indexul unic permite o singură rezervare confirmată pe interval.
        db.rollback()
        raise booking_service.SlotNotAvailableError() from error
    db.refresh(booking)
    return booking
