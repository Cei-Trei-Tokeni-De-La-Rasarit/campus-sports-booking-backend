"""Oferirea unui interval eliberat primului de pe lista de așteptare (KAN-63).

Când o rezervare se anulează sau se mută, un interval cu listă de așteptare
nu devine liber pentru oricine: rămâne ocupat („booked”, fără rezervare) și
este oferit primului de la rând, care primește o notificare și are
OFFER_WINDOW ca să îl confirme. Dacă nu confirmă, pierde locul, iar intervalul
trece la următorul; dacă nu mai e nimeni pe listă, intervalul devine liber.

Aplicația nu are un proces care rulează periodic, așa că ofertele expirate se
rezolvă la următoarea cerere care atinge lista de așteptare, calendarul,
rezervările sau notificările (process_expired_offers). Cele 30 de minute ale
următorului încep abia atunci, când primește notificarea.

Ordinea blocărilor e aceeași ca în restul aplicației (sala, utilizatorul,
intervalul, apoi înscrierea), ca PostgreSQL să nu găsească un deadlock.
"""

from datetime import datetime, timedelta

from sqlalchemy import ColumnElement, func, select, update
from sqlalchemy.orm import Session

from app.models.booking import Booking
from app.models.facility import Facility
from app.models.time_slot import TimeSlot
from app.models.waitlist_entry import WaitlistEntry
from app.services import facility_service, notification_service

# Cât timp are primul de pe listă ca să confirme intervalul oferit.
OFFER_WINDOW = timedelta(minutes=30)


def utc_now() -> ColumnElement:
    """Ora de acum a bazei de date, în UTC (ca `offered_at` și `joined_at`)."""
    return func.timezone("UTC", func.now())


def offer_expired() -> ColumnElement:
    """Condiția SQL: oferta înscrierii a expirat."""
    return WaitlistEntry.offered_at <= utc_now() - OFFER_WINDOW


def lock_slot(db: Session, facility_id: int, slot_id: int) -> None:
    """Blochează sala (partajat) și intervalul, până la finalul tranzacției."""
    db.execute(
        select(Facility.id).where(Facility.id == facility_id).with_for_update(read=True)
    )
    db.execute(select(TimeSlot.id).where(TimeSlot.id == slot_id).with_for_update())


def release_held_slot(db: Session, slot_id: int) -> None:
    """Intervalul ținut pentru o ofertă redevine liber, fără commit.

    Se schimbă doar un interval ocupat fără rezervare confirmată: unul blocat
    pentru mentenanță sau rezervat între timp rămâne așa.
    """
    has_booking = (
        select(Booking.id)
        .where(Booking.slot_id == slot_id, Booking.status == "confirmed")
        .exists()
    )
    db.execute(
        update(TimeSlot)
        .where(TimeSlot.id == slot_id, TimeSlot.status == "booked", ~has_booking)
        .values(status="free")
    )


def offer_slot(db: Session, slot_id: int, now: datetime) -> bool:
    """Oferă intervalul liber primului de pe listă, fără commit.

    Se apelează după ce intervalul a devenit liber, în aceeași tranzacție.
    Intervalul rămâne ocupat cât durează oferta, ca nimeni să nu îl rezerve
    înaintea celui de la rând. Nu se oferă un interval care a început (față de
    `now`, ora României citită de apelant), nici unul dintr-o sală care nu se
    poate rezerva. Întoarce True dacă l-a oferit.
    """
    slot = db.get(TimeSlot, slot_id, populate_existing=True)
    if slot is None or slot.status != "free":
        return False
    facility = db.get(Facility, slot.facility_id)
    if facility.status != "active" or (slot.slot_date, slot.start_time) <= (
        now.date(),
        now.time(),
    ):
        return False

    first = db.scalars(
        select(WaitlistEntry)
        .where(WaitlistEntry.slot_id == slot_id)
        .order_by(WaitlistEntry.position)
        .limit(1)
        .with_for_update()
    ).first()
    if first is None:
        return False

    db.execute(
        update(TimeSlot)
        .where(TimeSlot.id == slot_id, TimeSlot.status == "free")
        .values(status="booked")
    )
    first.offered_at = utc_now()
    minutes = int(OFFER_WINDOW.total_seconds() // 60)
    notification_service.add_notification(
        db,
        first.user_id,
        "slot_released",
        f"{notification_service.describe_slot(facility, slot)} · Locul s-a "
        f"eliberat. Confirmă-l în {minutes} de minute din „Lista de așteptare”, "
        "altfel trece la următorul.",
    )
    return True


def process_expired_offers(db: Session) -> int:
    """Rezolvă ofertele expirate și întoarce câte au fost.

    Cine nu a confirmat la timp iese de pe listă și primește o notificare;
    intervalul trece la următorul de pe listă sau devine liber. Fiecare
    ofertă se rezolvă în tranzacția ei.
    """
    expired = db.execute(
        select(WaitlistEntry.id, WaitlistEntry.slot_id, TimeSlot.facility_id)
        .join(TimeSlot, WaitlistEntry.slot_id == TimeSlot.id)
        .where(offer_expired())
        .order_by(WaitlistEntry.offered_at)
    ).all()
    # Fără ofertă expirată, sesiunea nu rămâne cu o tranzacție deschisă.
    db.commit()

    handled = 0
    now = facility_service.romania_now(db) if expired else None
    for entry_id, slot_id, facility_id in expired:
        lock_slot(db, facility_id, slot_id)
        # Cât am așteptat blocarea, utilizatorul poate să fi confirmat sau
        # plecat de pe listă: atunci nu mai e nimic de făcut.
        entry = db.scalars(
            select(WaitlistEntry)
            .where(WaitlistEntry.id == entry_id, offer_expired())
            .with_for_update()
        ).first()
        if entry is None:
            db.commit()
            continue

        slot_text = notification_service.describe_slot(
            db.get(Facility, facility_id), db.get(TimeSlot, slot_id)
        )
        notification_service.add_notification(
            db,
            entry.user_id,
            "slot_released",
            f"{slot_text} · Timpul de confirmare a expirat, iar locul a trecut "
            "la următorul de pe listă.",
        )
        db.delete(entry)
        db.flush()
        release_held_slot(db, slot_id)
        offer_slot(db, slot_id, now)
        db.commit()
        handled += 1
    return handled
