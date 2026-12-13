"""Logica aplicației pentru mentenanța facilităților (KAN-69)."""

from datetime import date, datetime, time

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.models.booking import Booking
from app.models.facility import Facility
from app.models.maintenance import Maintenance
from app.models.time_slot import TimeSlot
from app.schemas.maintenance import MaintenanceData
from app.services import (
    facility_service,
    notification_service,
    schedule_service,
    waitlist_offer_service,
)


class MaintenanceInPastError(Exception):
    """Mentenanța ar începe în trecut."""


class MaintenanceNotFoundError(Exception):
    """Nu există mentenanța cerută pentru această facilitate."""


class MaintenanceEndedError(Exception):
    """Mentenanța s-a încheiat deja; nu mai are ce debloca."""


def list_maintenance(
    db: Session, facility_id: int, start: date, end: date
) -> list[Maintenance]:
    """Perioadele de mentenanță care ating zilele dintre cele două date."""
    return list(
        db.scalars(
            select(Maintenance).where(
                Maintenance.facility_id == facility_id,
                Maintenance.starts_at <= datetime.combine(end, time.max),
                Maintenance.ends_at > datetime.combine(start, time.min),
            )
        )
    )


def covers(
    maintenance: Maintenance, slot_date: date, start_time: time, end_time: time
) -> bool:
    """Spune dacă mentenanța se suprapune, chiar și parțial, cu intervalul dat."""
    return maintenance.starts_at < datetime.combine(
        slot_date, end_time
    ) and maintenance.ends_at > datetime.combine(slot_date, start_time)


def schedule_maintenance(
    db: Session, facility: Facility, data: MaintenanceData
) -> tuple[Maintenance, int]:
    """Programează mentenanța și întoarce și numărul rezervărilor anulate.

    Intervalele atinse se blochează, rezervările de pe ele se anulează (fără
    regula de 24 de ore, care e doar pentru clienți), iar clienții primesc
    câte o notificare. Totul se face într-o singură tranzacție.

    Ridică MaintenanceInPastError dacă perioada începe în trecut.
    """
    if data.starts_at <= facility_service.romania_now(db):
        raise MaintenanceInPastError()

    # Blocăm rândul sălii. Rezervările, anulările, reprogramările și generarea
    # calendarului îl blochează partajat (FOR SHARE), deci așteaptă mentenanța
    # sau o lasă să le aștepte: nicio rezervare nu scapă pe un interval blocat.
    db.execute(select(Facility.id).where(Facility.id == facility.id).with_for_update())

    maintenance = Maintenance(
        facility_id=facility.id,
        starts_at=data.starts_at,
        ends_at=data.ends_at,
        reason=data.reason,
    )
    db.add(maintenance)

    # În PostgreSQL, dată + oră = momentul exact.
    slots = {
        slot.id: slot
        for slot in db.scalars(
            select(TimeSlot)
            .where(
                TimeSlot.facility_id == facility.id,
                TimeSlot.slot_date + TimeSlot.start_time < data.ends_at,
                TimeSlot.slot_date + TimeSlot.end_time > data.starts_at,
            )
            .order_by(TimeSlot.slot_date, TimeSlot.start_time)
        )
    }
    db.execute(
        update(TimeSlot).where(TimeSlot.id.in_(list(slots))).values(status="blocked")
    )
    cancelled = db.execute(
        update(Booking)
        .where(Booking.slot_id.in_(list(slots)), Booking.status == "confirmed")
        .values(status="cancelled")
        .returning(Booking.user_id, Booking.slot_id)
    ).all()
    for user_id, slot_id in cancelled:
        slot_text = notification_service.describe_slot(facility, slots[slot_id])
        notification_service.add_notification(
            db,
            user_id,
            "maintenance",
            f"{slot_text} · Rezervarea a fost anulată: {data.reason}",
        )
    db.commit()
    db.refresh(maintenance)
    return maintenance, len(cancelled)


def list_active_maintenance(db: Session, facility_id: int) -> list[Maintenance]:
    """Mentenanțele facilității care nu s-au încheiat, în ordinea începerii."""
    now = facility_service.romania_now(db)
    return list(
        db.scalars(
            select(Maintenance)
            .where(Maintenance.facility_id == facility_id, Maintenance.ends_at > now)
            .order_by(Maintenance.starts_at, Maintenance.id)
        )
    )


def cancel_maintenance(db: Session, facility: Facility, maintenance_id: int) -> int:
    """Șterge mentenanța și întoarce câte intervale au redevenit libere (KAN-154).

    Redevin libere doar intervalele care nu au început, pe care nu le mai
    acoperă altă mentenanță și care se potrivesc programului sălii (unul ieșit
    din program rămâne blocat). Rezervările anulate de mentenanță nu se refac;
    fiecare interval eliberat se oferă întâi primului de pe lista de așteptare,
    ca la o anulare obișnuită. Totul se face într-o singură tranzacție.

    Ridică MaintenanceNotFoundError sau MaintenanceEndedError.
    """
    now = facility_service.romania_now(db)
    # Același blocaj ca la programare: rezervările și generarea calendarului
    # așteaptă până se termină deblocarea.
    db.execute(select(Facility.id).where(Facility.id == facility.id).with_for_update())
    maintenance = db.scalars(
        select(Maintenance).where(
            Maintenance.id == maintenance_id, Maintenance.facility_id == facility.id
        )
    ).first()
    if maintenance is None:
        db.rollback()
        raise MaintenanceNotFoundError()
    if maintenance.ends_at <= now:
        db.rollback()
        raise MaintenanceEndedError()

    slots = db.scalars(
        select(TimeSlot)
        .where(
            TimeSlot.facility_id == facility.id,
            TimeSlot.status == "blocked",
            TimeSlot.slot_date + TimeSlot.start_time < maintenance.ends_at,
            TimeSlot.slot_date + TimeSlot.end_time > maintenance.starts_at,
            TimeSlot.slot_date + TimeSlot.start_time > now,
        )
        .order_by(TimeSlot.slot_date, TimeSlot.start_time)
    ).all()
    db.delete(maintenance)
    db.flush()

    others = list_maintenance(
        db,
        facility.id,
        maintenance.starts_at.date(),
        maintenance.ends_at.date(),
    )
    days = schedule_service.get_schedule(db, facility.id)
    schedule = {day.weekday: day for day in days}
    freed = [
        slot.id
        for slot in slots
        if not any(
            covers(other, slot.slot_date, slot.start_time, slot.end_time)
            for other in others
        )
        # Fără program (săli vechi), intervalele nu au cum să iasă din el.
        and (
            not days
            or schedule_service.fits_schedule(slot, schedule, facility.slot_minutes)
        )
    ]
    if freed:
        db.execute(update(TimeSlot).where(TimeSlot.id.in_(freed)).values(status="free"))
    for slot_id in freed:
        waitlist_offer_service.offer_slot(db, slot_id, now)
    db.commit()
    return len(freed)
