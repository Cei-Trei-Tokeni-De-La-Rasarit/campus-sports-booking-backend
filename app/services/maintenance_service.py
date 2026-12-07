"""Logica aplicației pentru mentenanța facilităților (KAN-69)."""

from datetime import date, datetime, time

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.models.booking import Booking
from app.models.facility import Facility
from app.models.maintenance import Maintenance
from app.models.time_slot import TimeSlot
from app.schemas.maintenance import MaintenanceData
from app.services import facility_service, notification_service


class MaintenanceInPastError(Exception):
    """Mentenanța ar începe în trecut."""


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
