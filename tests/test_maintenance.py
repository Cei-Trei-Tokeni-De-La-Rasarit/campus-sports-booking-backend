"""Testele pentru mentenanță (POST /facilitati/{id}/mentenanta, KAN-69)."""

import threading
from collections.abc import Callable
from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, text

from app.database import SessionLocal, engine
from app.models.facility import Facility
from app.schemas.maintenance import MaintenanceData
from app.services import (
    booking_service,
    facility_service,
    maintenance_service,
    time_slot_service,
)

FACILITY = {"nume": "Sala 1", "sport": "Tenis", "locatie": "Corp A", "capacitate": 4}

# „Acum” e fixat: luni, 30 noiembrie 2026, ora 12:00 (ora României).
NOW = datetime(2026, 11, 30, 12, 0)
DAY = "2026-12-02"
REASON = "Schimbarea fileului"
DATA = {
    "data_start": f"{DAY}T10:00:00",
    "data_sfarsit": f"{DAY}T12:00:00",
    "motiv": REASON,
}


@pytest.fixture(autouse=True)
def fixed_now(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ora României e fixată la NOW."""
    monkeypatch.setattr(facility_service, "romania_now", lambda db: NOW)


@pytest.fixture
def facility_id(client: TestClient, admin_headers: dict[str, str]) -> int:
    """O facilitate activă, fără program."""
    response = client.post("/facilitati", json=FACILITY, headers=admin_headers)
    assert response.status_code == 201
    return response.json()["id"]


@pytest.fixture
def user(log_in: Callable[..., tuple[int, dict[str, str]]]) -> tuple[int, dict]:
    """Un client autentificat: id-ul și header-ul cu token-ul lui."""
    return log_in("student.mentenanta@student.usv.ro")


def post(client: TestClient, facility: object, headers: dict, **changes: object):
    """Programează mentenanța din DATA, cu schimbările date."""
    return client.post(
        f"/facilitati/{facility}/mentenanta", json=DATA | changes, headers=headers
    )


def book(client: TestClient, headers: dict, slot: int) -> int:
    """Rezervă intervalul prin API și întoarce id-ul rezervării."""
    response = client.post(
        "/rezervari",
        json={"slot_id": slot, "regulament_acceptat": True},
        headers=headers,
    )
    assert response.status_code == 201, response.json()
    return response.json()["id"]


def scalar(query: str, **values: object) -> object:
    """O valoare citită direct din baza de test."""
    with engine.connect() as connection:
        return connection.scalar(text(query), values)


def slot_status(slot: int) -> str:
    return scalar("SELECT status FROM time_slot WHERE id = :id", id=slot)


def booking_status(booking: int) -> str:
    return scalar("SELECT status FROM booking WHERE id = :id", id=booking)


def make_manager(user_id: int, facility: int | None = None) -> None:
    """Dă utilizatorului rolul de manager, eventual pe sala dată."""
    with engine.begin() as connection:
        connection.execute(
            text("UPDATE \"user\" SET role = 'manager' WHERE id = :id"),
            {"id": user_id},
        )
        if facility is not None:
            connection.execute(
                text(
                    "INSERT INTO facility_manager (manager_id, facility_id) "
                    "VALUES (:manager, :facility)"
                ),
                {"manager": user_id, "facility": facility},
            )


# Cazul reușit.


def test_maintenance_is_saved_and_returned(
    client: TestClient, admin_headers: dict, facility_id: int
) -> None:
    response = post(client, facility_id, admin_headers)

    assert response.status_code == 201
    assert response.json() == {
        "id": 1,
        "facilitate_id": facility_id,
        **DATA,
        "rezervari_anulate": 0,
    }
    with engine.connect() as connection:
        row = connection.execute(
            text("SELECT facility_id, starts_at, ends_at, reason FROM maintenance")
        ).one()
    assert tuple(row) == (
        facility_id,
        datetime(2026, 12, 2, 10),
        datetime(2026, 12, 2, 12),
        REASON,
    )


@pytest.mark.parametrize(
    ("day", "start", "end", "expected"),
    [
        (DAY, "08:00", "10:00", "free"),
        (DAY, "09:00", "10:30", "blocked"),
        (DAY, "10:00", "12:00", "blocked"),
        (DAY, "10:30", "11:00", "blocked"),
        (DAY, "09:00", "13:00", "blocked"),
        (DAY, "11:30", "13:00", "blocked"),
        (DAY, "12:00", "14:00", "free"),
        ("2026-12-01", "10:00", "12:00", "free"),
        ("2026-12-03", "10:00", "12:00", "free"),
    ],
)
def test_only_overlapping_slots_are_blocked(
    client: TestClient,
    admin_headers: dict,
    facility_id: int,
    add_time_slot: Callable[..., int],
    day: str,
    start: str,
    end: str,
    expected: str,
) -> None:
    slot = add_time_slot(facility_id, day, start, end)

    assert post(client, facility_id, admin_headers).status_code == 201

    assert slot_status(slot) == expected


def test_maintenance_over_several_days_blocks_the_days_between(
    client: TestClient,
    admin_headers: dict,
    facility_id: int,
    add_time_slot: Callable[..., int],
) -> None:
    before = add_time_slot(facility_id, "2026-12-02", "08:00", "10:00")
    inside = [
        add_time_slot(facility_id, "2026-12-02", "18:00", "20:00"),
        add_time_slot(facility_id, "2026-12-03", "06:00", "08:00"),
        add_time_slot(facility_id, "2026-12-04", "08:00", "10:00"),
    ]
    after = add_time_slot(facility_id, "2026-12-04", "12:00", "14:00")

    post(client, facility_id, admin_headers, data_sfarsit="2026-12-04T12:00")

    assert [slot_status(slot) for slot in inside] == ["blocked"] * 3
    assert [slot_status(before), slot_status(after)] == ["free", "free"]


def test_other_facilities_are_not_touched(
    client: TestClient,
    admin_headers: dict,
    facility_id: int,
    user: tuple[int, dict],
    add_time_slot: Callable[..., int],
) -> None:
    other = client.post("/facilitati", json=FACILITY, headers=admin_headers).json()
    slot = add_time_slot(other["id"], DAY, "10:00", "12:00")
    booking = book(client, user[1], slot)

    assert post(client, facility_id, admin_headers).json()["rezervari_anulate"] == 0

    assert slot_status(slot) == "booked"
    assert booking_status(booking) == "confirmed"


# Rezervările afectate.


def test_affected_bookings_are_cancelled_and_clients_notified(
    client: TestClient,
    admin_headers: dict,
    facility_id: int,
    user: tuple[int, dict],
    log_in: Callable[..., tuple[int, dict[str, str]]],
    add_time_slot: Callable[..., int],
) -> None:
    other_user = log_in("alt.student@student.usv.ro")
    affected = [
        book(client, user[1], add_time_slot(facility_id, DAY, "10:00", "11:00")),
        book(client, other_user[1], add_time_slot(facility_id, DAY, "11:00", "12:00")),
    ]
    kept_slot = add_time_slot(facility_id, DAY, "14:00", "15:00")
    kept = book(client, user[1], kept_slot)

    response = post(client, facility_id, admin_headers)

    assert response.json()["rezervari_anulate"] == 2
    assert [booking_status(b) for b in affected] == ["cancelled", "cancelled"]
    assert booking_status(kept) == "confirmed"
    assert slot_status(kept_slot) == "booked"
    for headers, hours in [
        (user[1], "10:00 – 11:00"),
        (other_user[1], "11:00 – 12:00"),
    ]:
        notifications = client.get("/notificari", headers=headers).json()
        found = [n for n in notifications if n["tip"] == "mentenanta"]
        assert [n["mesaj"] for n in found] == [
            f"Sala 1 · Miercuri, 2 decembrie · {hours} · "
            f"Rezervarea a fost anulată: {REASON}"
        ]
        assert found[0]["citita"] is False


def test_booking_under_24_hours_is_cancelled_too(
    client: TestClient,
    admin_headers: dict,
    facility_id: int,
    user: tuple[int, dict],
    add_time_slot: Callable[..., int],
) -> None:
    slot = add_time_slot(facility_id, "2026-11-30", "14:00", "16:00")
    booking = book(client, user[1], slot)

    post(
        client,
        facility_id,
        admin_headers,
        data_start="2026-11-30T14:00",
        data_sfarsit="2026-11-30T16:00",
    )

    assert booking_status(booking) == "cancelled"
    assert slot_status(slot) == "blocked"


def test_already_cancelled_booking_is_not_counted_or_notified(
    client: TestClient,
    admin_headers: dict,
    facility_id: int,
    user: tuple[int, dict],
    add_time_slot: Callable[..., int],
) -> None:
    slot = add_time_slot(facility_id, DAY, "10:00", "12:00")
    booking = book(client, user[1], slot)
    cancelled = client.delete(f"/rezervari/{booking}", headers=user[1])
    assert cancelled.status_code == 204

    response = post(client, facility_id, admin_headers)

    assert response.json()["rezervari_anulate"] == 0
    count = "SELECT COUNT(*) FROM notification WHERE type = 'maintenance'"
    assert scalar(count) == 0


def test_second_maintenance_over_the_same_period_cancels_nothing_more(
    client: TestClient,
    admin_headers: dict,
    facility_id: int,
    user: tuple[int, dict],
    add_time_slot: Callable[..., int],
) -> None:
    slot = add_time_slot(facility_id, DAY, "10:00", "12:00")
    book(client, user[1], slot)

    first = post(client, facility_id, admin_headers).json()
    second = post(client, facility_id, admin_headers).json()

    assert first["rezervari_anulate"] == 1
    assert second["rezervari_anulate"] == 0
    assert slot_status(slot) == "blocked"


def test_blocked_slot_cannot_be_booked(
    client: TestClient,
    admin_headers: dict,
    facility_id: int,
    user: tuple[int, dict],
    add_time_slot: Callable[..., int],
) -> None:
    slot = add_time_slot(facility_id, DAY, "10:00", "12:00")
    post(client, facility_id, admin_headers)

    response = client.post(
        "/rezervari",
        json={"slot_id": slot, "regulament_acceptat": True},
        headers=user[1],
    )

    assert response.status_code == 409


# Intervalele generate din program după ce mentenanța a fost programată.


def set_schedule(client: TestClient, facility: int, headers: dict) -> None:
    """Deschis miercurea, 08:00-14:00, cu intervale de 2 ore."""
    schedule = {
        "durata_slot": 120,
        "zile": [{"zi": 3, "deschidere": "08:00", "inchidere": "14:00"}],
    }
    response = client.put(
        f"/facilitati/{facility}/program", json=schedule, headers=headers
    )
    assert response.status_code == 200


def test_slots_generated_later_are_blocked(
    client: TestClient, admin_headers: dict, facility_id: int
) -> None:
    set_schedule(client, facility_id, admin_headers)
    post(client, facility_id, admin_headers)

    response = client.get(
        f"/facilitati/{facility_id}/sloturi?de_la={DAY}&pana_la=2026-12-09"
    )

    assert [(s["data"], s["ora_start"], s["stare"]) for s in response.json()] == [
        (DAY, "08:00", "liber"),
        (DAY, "10:00", "blocat"),
        (DAY, "12:00", "liber"),
        ("2026-12-09", "08:00", "liber"),
        ("2026-12-09", "10:00", "liber"),
        ("2026-12-09", "12:00", "liber"),
    ]


def test_generated_slots_ignore_the_maintenance_of_other_facilities(
    client: TestClient, admin_headers: dict, facility_id: int
) -> None:
    other = client.post("/facilitati", json=FACILITY, headers=admin_headers).json()
    set_schedule(client, facility_id, admin_headers)
    post(client, other["id"], admin_headers)

    response = client.get(
        f"/facilitati/{facility_id}/sloturi?de_la={DAY}&pana_la={DAY}"
    )

    assert [s["stare"] for s in response.json()] == ["liber"] * 3


# Datele greșite: 400 și nimic schimbat.


@pytest.mark.parametrize("field", list(DATA))
@pytest.mark.parametrize("value", [None, "", "   ", 5, [], "lipsă"])
def test_invalid_field_returns_400(
    client: TestClient,
    admin_headers: dict,
    facility_id: int,
    field: str,
    value: object,
) -> None:
    data = DATA | {field: value}
    if value == "lipsă":
        del data[field]

    response = client.post(
        f"/facilitati/{facility_id}/mentenanta", json=data, headers=admin_headers
    )

    assert response.status_code == 400
    assert response.json()["mesaj"].startswith(f"Date invalide. {field}: ")
    assert scalar("SELECT COUNT(*) FROM maintenance") == 0


@pytest.mark.parametrize(
    "value",
    [
        "2026-12-02",
        "02.12.2026 10:00",
        "2026-12-02T10:00:00Z",
        "2026-12-02T10:00:00+02:00",
        "2026-12-02T10:00:30",
        "1796205600",
        "2026-13-02T10:00",
        "2026-02-30T10:00",
        "2026-12-02T25:00",
    ],
)
def test_wrong_date_format_returns_400(
    client: TestClient, admin_headers: dict, facility_id: int, value: str
) -> None:
    response = post(client, facility_id, admin_headers, data_start=value)

    assert response.status_code == 400
    message = response.json()["mesaj"]
    assert message.startswith("Date invalide. data_start: data și ora trebuie să fie")


@pytest.mark.parametrize("end", [f"{DAY}T10:00", f"{DAY}T09:59", "2026-12-01T12:00"])
def test_end_not_after_start_returns_400(
    client: TestClient, admin_headers: dict, facility_id: int, end: str
) -> None:
    response = post(client, facility_id, admin_headers, data_sfarsit=end)

    assert response.status_code == 400
    assert (
        "Mentenanța trebuie să se termine după ce începe." in response.json()["mesaj"]
    )


@pytest.mark.parametrize(
    ("start", "status"),
    [
        ("2026-11-29T10:00", 400),
        ("2026-11-30T11:59", 400),
        ("2026-11-30T12:00", 400),
        ("2026-11-30T12:01", 201),
    ],
)
def test_maintenance_must_start_in_the_future(
    client: TestClient, admin_headers: dict, facility_id: int, start: str, status: int
) -> None:
    response = post(client, facility_id, admin_headers, data_start=start)

    assert response.status_code == status
    if status == 400:
        assert response.json() == {
            "mesaj": "Date invalide. Mentenanța trebuie să înceapă în viitor."
        }
        assert scalar("SELECT COUNT(*) FROM maintenance") == 0


@pytest.mark.parametrize(("length", "status"), [(255, 201), (256, 400)])
def test_reason_length(
    client: TestClient, admin_headers: dict, facility_id: int, length: int, status: int
) -> None:
    response = post(client, facility_id, admin_headers, motiv="a" * length)

    assert response.status_code == status


# Cine are voie.


def test_manager_of_the_facility_can_schedule_maintenance(
    client: TestClient, facility_id: int, user: tuple[int, dict]
) -> None:
    make_manager(user[0], facility_id)

    assert post(client, facility_id, user[1]).status_code == 201


def test_manager_of_another_facility_gets_403(
    client: TestClient, admin_headers: dict, facility_id: int, user: tuple[int, dict]
) -> None:
    other = client.post("/facilitati", json=FACILITY, headers=admin_headers).json()
    make_manager(user[0], other["id"])

    assert post(client, facility_id, user[1]).status_code == 403
    assert scalar("SELECT COUNT(*) FROM maintenance") == 0


def test_client_gets_403_and_no_token_401(
    client: TestClient, facility_id: int, user: tuple[int, dict]
) -> None:
    assert post(client, facility_id, user[1]).status_code == 403
    assert post(client, facility_id, {}).status_code == 401
    assert scalar("SELECT COUNT(*) FROM maintenance") == 0


@pytest.mark.parametrize("facility", [999_999, 99_999_999_999])
def test_missing_facility_returns_404(
    client: TestClient, admin_headers: dict, facility: int
) -> None:
    assert post(client, facility, admin_headers).status_code == 404


# Cereri în același timp: cealaltă operație e oprită exact înaintea comenzii
# SQL date, iar mentenanța pornește atunci.


def run_maintenance_during(
    facility: int, operation: Callable[[], None], paused_before: str
) -> None:
    """Pornește mentenanța în mijlocul operației, înaintea comenzii date.

    Operația continuă când mentenanța s-a terminat sau după o secundă (dacă
    mentenanța o așteaptă, cum e corect). O eroare neprevăzută, de exemplu un
    deadlock în PostgreSQL, face testul să pice.
    """
    paused = threading.Event()
    maintenance_done = threading.Event()
    errors: list[BaseException] = []

    def pause(_conn, _cursor, statement, _params, _context, _many) -> None:
        is_operation = threading.current_thread().name == "operatie"
        if is_operation and statement.startswith(paused_before):
            if not paused.is_set():
                paused.set()
                maintenance_done.wait(timeout=1)

    def run_operation() -> None:
        try:
            operation()
        except Exception as error:  # noqa: BLE001 - o raportăm mai jos
            errors.append(error)

    def run_maintenance() -> None:
        try:
            assert paused.wait(timeout=5), "operația nu a ajuns la comanda dată"
            with SessionLocal() as db:
                maintenance_service.schedule_maintenance(
                    db,
                    db.get(Facility, facility),
                    MaintenanceData.model_validate(DATA),
                )
        except (Exception, AssertionError) as error:  # noqa: BLE001
            errors.append(error)
        finally:
            maintenance_done.set()

    event.listen(engine, "before_cursor_execute", pause)
    try:
        threads = [
            threading.Thread(target=run_operation, name="operatie"),
            threading.Thread(target=run_maintenance),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)
        assert not any(thread.is_alive() for thread in threads)
    finally:
        event.remove(engine, "before_cursor_execute", pause)
    assert errors == []


def assert_everything_blocked() -> None:
    """Toate intervalele sunt blocate și nu mai e nicio rezervare confirmată."""
    assert scalar("SELECT COUNT(*) FROM time_slot WHERE status <> 'blocked'") == 0
    assert scalar("SELECT COUNT(*) FROM booking WHERE status = 'confirmed'") == 0


def test_booking_made_during_maintenance_is_cancelled(
    facility_id: int, user: tuple[int, dict], add_time_slot: Callable[..., int]
) -> None:
    slot = add_time_slot(facility_id, DAY, "10:00", "12:00")

    def create() -> None:
        with SessionLocal() as db:
            booking_service.create_booking(db, user[0], slot)

    run_maintenance_during(facility_id, create, "INSERT INTO booking")

    assert_everything_blocked()
    assert scalar("SELECT COUNT(*) FROM booking") == 1
    count = "SELECT COUNT(*) FROM notification WHERE type = 'maintenance'"
    assert scalar(count) == 1


def test_cancellation_during_maintenance_leaves_the_slot_blocked(
    client: TestClient,
    facility_id: int,
    user: tuple[int, dict],
    add_time_slot: Callable[..., int],
) -> None:
    slot = add_time_slot(facility_id, DAY, "10:00", "12:00")
    booking = book(client, user[1], slot)

    def cancel() -> None:
        with SessionLocal() as db:
            booking_service.cancel_booking(db, user[0], booking)

    run_maintenance_during(facility_id, cancel, "UPDATE time_slot")

    assert_everything_blocked()


def test_reschedule_during_maintenance_leaves_both_slots_blocked(
    client: TestClient,
    facility_id: int,
    user: tuple[int, dict],
    add_time_slot: Callable[..., int],
) -> None:
    old_slot = add_time_slot(facility_id, DAY, "10:00", "11:00")
    new_slot = add_time_slot(facility_id, DAY, "11:00", "12:00")
    booking = book(client, user[1], old_slot)

    def move() -> None:
        with SessionLocal() as db:
            booking_service.reschedule_booking(db, user[0], booking, new_slot)

    run_maintenance_during(facility_id, move, "UPDATE booking")

    assert_everything_blocked()


def test_calendar_generated_during_maintenance_is_blocked(
    client: TestClient, admin_headers: dict, facility_id: int
) -> None:
    schedule = {
        "durata_slot": 60,
        "zile": [{"zi": 3, "deschidere": "10:00", "inchidere": "12:00"}],
    }
    client.put(
        f"/facilitati/{facility_id}/program", json=schedule, headers=admin_headers
    )
    day = datetime.fromisoformat(DAY).date()

    def open_calendar() -> None:
        with SessionLocal() as db:
            time_slot_service.list_slots(db, db.get(Facility, facility_id), day, day)

    run_maintenance_during(facility_id, open_calendar, "INSERT INTO time_slot")

    assert scalar("SELECT COUNT(*) FROM time_slot") == 2
    assert_everything_blocked()


# Lista mentenanțelor și anularea uneia (KAN-154).


def list_active(client: TestClient, facility: object, headers: dict):
    """Cere lista mentenanțelor care nu s-au încheiat."""
    return client.get(f"/facilitati/{facility}/mentenanta", headers=headers)


def cancel(client: TestClient, facility: object, maintenance: object, headers: dict):
    """Anulează (șterge) mentenanța dată."""
    return client.delete(
        f"/facilitati/{facility}/mentenanta/{maintenance}", headers=headers
    )


def add_past_maintenance(facility: int, start: str, end: str) -> int:
    """O mentenanță scrisă direct în bază (prin API nu se poate în trecut)."""
    with engine.begin() as connection:
        return connection.scalar(
            text(
                "INSERT INTO maintenance (facility_id, starts_at, ends_at, reason) "
                "VALUES (:facility, :start, :end, 'Veche') RETURNING id"
            ),
            {"facility": facility, "start": start, "end": end},
        )


def test_list_shows_only_maintenance_that_has_not_ended(
    client: TestClient, admin_headers: dict, facility_id: int
) -> None:
    later = post(
        client,
        facility_id,
        admin_headers,
        data_start="2026-12-05T08:00",
        data_sfarsit="2026-12-05T10:00",
    ).json()
    sooner = post(client, facility_id, admin_headers).json()
    add_past_maintenance(facility_id, "2026-11-29T08:00", "2026-11-29T10:00")
    # Începută, dar neîncheiată: încă se vede.
    running = add_past_maintenance(facility_id, "2026-11-30T10:00", "2026-11-30T14:00")

    response = list_active(client, facility_id, admin_headers)

    assert response.status_code == 200
    assert [item["id"] for item in response.json()] == [
        running,
        sooner["id"],
        later["id"],
    ]
    assert response.json()[1] == {
        "id": sooner["id"],
        "facilitate_id": facility_id,
        **DATA,
    }


def test_list_does_not_show_other_facilities(
    client: TestClient, admin_headers: dict, facility_id: int
) -> None:
    other = client.post("/facilitati", json=FACILITY, headers=admin_headers).json()
    post(client, other["id"], admin_headers)

    assert list_active(client, facility_id, admin_headers).json() == []


def test_cancel_frees_the_slots_and_deletes_the_maintenance(
    client: TestClient,
    admin_headers: dict,
    facility_id: int,
    add_time_slot: Callable[..., int],
) -> None:
    slots = [
        add_time_slot(facility_id, DAY, "10:00", "11:00"),
        add_time_slot(facility_id, DAY, "11:00", "12:00"),
    ]
    maintenance = post(client, facility_id, admin_headers).json()["id"]

    response = cancel(client, facility_id, maintenance, admin_headers)

    assert response.status_code == 200
    assert response.json() == {"intervale_deblocate": 2}
    assert [slot_status(slot) for slot in slots] == ["free", "free"]
    assert scalar("SELECT COUNT(*) FROM maintenance") == 0
    assert list_active(client, facility_id, admin_headers).json() == []


def test_cancelled_bookings_are_not_restored(
    client: TestClient,
    admin_headers: dict,
    facility_id: int,
    user: tuple[int, dict],
    add_time_slot: Callable[..., int],
) -> None:
    slot = add_time_slot(facility_id, DAY, "10:00", "12:00")
    booking = book(client, user[1], slot)
    maintenance = post(client, facility_id, admin_headers).json()["id"]

    cancel(client, facility_id, maintenance, admin_headers)

    assert booking_status(booking) == "cancelled"
    assert slot_status(slot) == "free"
    # Slotul se poate rezerva din nou.
    book(client, user[1], slot)


def test_slot_covered_by_another_maintenance_stays_blocked(
    client: TestClient,
    admin_headers: dict,
    facility_id: int,
    add_time_slot: Callable[..., int],
) -> None:
    shared = add_time_slot(facility_id, DAY, "11:00", "13:00")
    only_first = add_time_slot(facility_id, DAY, "10:00", "11:00")
    first = post(client, facility_id, admin_headers).json()["id"]
    post(
        client,
        facility_id,
        admin_headers,
        data_start=f"{DAY}T12:00",
        data_sfarsit=f"{DAY}T14:00",
    )

    response = cancel(client, facility_id, first, admin_headers)

    assert response.json() == {"intervale_deblocate": 1}
    assert slot_status(only_first) == "free"
    assert slot_status(shared) == "blocked"


def test_slot_outside_the_schedule_stays_blocked(
    client: TestClient,
    admin_headers: dict,
    facility_id: int,
    add_time_slot: Callable[..., int],
) -> None:
    # Programul: miercuri 08:00-14:00, intervale de 2 ore.
    set_schedule(client, facility_id, admin_headers)
    inside = add_time_slot(facility_id, DAY, "10:00", "12:00")
    outside = add_time_slot(facility_id, "2026-12-03", "10:00", "12:00")
    maintenance = post(
        client, facility_id, admin_headers, data_sfarsit="2026-12-03T12:00"
    ).json()["id"]

    cancel(client, facility_id, maintenance, admin_headers)

    assert slot_status(inside) == "free"
    assert slot_status(outside) == "blocked"


def test_slots_that_have_started_stay_blocked(
    client: TestClient,
    admin_headers: dict,
    facility_id: int,
    add_time_slot: Callable[..., int],
) -> None:
    started = add_time_slot(facility_id, "2026-11-30", "11:00", "13:00", "blocked")
    future = add_time_slot(facility_id, "2026-11-30", "13:00", "14:00", "blocked")
    running = add_past_maintenance(facility_id, "2026-11-30T10:00", "2026-11-30T14:00")

    response = cancel(client, facility_id, running, admin_headers)

    assert response.json() == {"intervale_deblocate": 1}
    assert slot_status(started) == "blocked"
    assert slot_status(future) == "free"


def test_freed_slot_is_offered_to_the_waitlist(
    client: TestClient,
    admin_headers: dict,
    facility_id: int,
    user: tuple[int, dict],
    log_in: Callable[..., tuple[int, dict[str, str]]],
    add_time_slot: Callable[..., int],
) -> None:
    slot = add_time_slot(facility_id, DAY, "10:00", "12:00")
    book(client, user[1], slot)
    waiting_id, waiting_headers = log_in("asteapta.mentenanta@student.usv.ro")
    joined = client.post(
        "/lista-asteptare", json={"slot_id": slot}, headers=waiting_headers
    )
    assert joined.status_code == 201, joined.json()
    maintenance = post(client, facility_id, admin_headers).json()["id"]

    cancel(client, facility_id, maintenance, admin_headers)

    # Intervalul e ținut pentru primul de pe listă, care primește o notificare.
    assert slot_status(slot) == "booked"
    offered = "SELECT offered_at IS NOT NULL FROM waitlist_entry WHERE user_id = :id"
    assert scalar(offered, id=waiting_id) is True
    released = (
        "SELECT COUNT(*) FROM notification "
        "WHERE user_id = :id AND type = 'slot_released'"
    )
    assert scalar(released, id=waiting_id) == 1


def test_cancel_unknown_maintenance_returns_404(
    client: TestClient, admin_headers: dict, facility_id: int
) -> None:
    response = cancel(client, facility_id, 999, admin_headers)

    assert response.status_code == 404
    assert response.json() == {
        "mesaj": "Mentenanța nu există pentru această facilitate."
    }


def test_cancel_maintenance_of_another_facility_returns_404(
    client: TestClient,
    admin_headers: dict,
    facility_id: int,
    add_time_slot: Callable[..., int],
) -> None:
    other = client.post("/facilitati", json=FACILITY, headers=admin_headers).json()
    slot = add_time_slot(other["id"], DAY, "10:00", "12:00")
    maintenance = post(client, other["id"], admin_headers).json()["id"]

    response = cancel(client, facility_id, maintenance, admin_headers)

    assert response.status_code == 404
    assert slot_status(slot) == "blocked"
    assert scalar("SELECT COUNT(*) FROM maintenance") == 1


def test_cancel_on_unknown_facility_returns_404(
    client: TestClient, admin_headers: dict
) -> None:
    assert cancel(client, 999, 1, admin_headers).status_code == 404
    assert list_active(client, 999, admin_headers).status_code == 404


def test_cancel_ended_maintenance_returns_409(
    client: TestClient, admin_headers: dict, facility_id: int
) -> None:
    ended = add_past_maintenance(facility_id, "2026-11-29T08:00", "2026-11-30T12:00")

    response = cancel(client, facility_id, ended, admin_headers)

    assert response.status_code == 409
    assert response.json() == {
        "mesaj": "Mentenanța s-a încheiat deja și nu mai poate fi anulată."
    }
    assert scalar("SELECT COUNT(*) FROM maintenance") == 1


@pytest.mark.parametrize(
    ("value", "expected"), [("abc", 400), ("1.5", 400), ("-1", 404), ("0", 404)]
)
def test_cancel_with_invalid_id(
    client: TestClient,
    admin_headers: dict,
    facility_id: int,
    value: str,
    expected: int,
) -> None:
    response = cancel(client, facility_id, value, admin_headers)

    assert response.status_code == expected
    assert "mesaj" in response.json()


# Cine are voie.


def test_assigned_manager_can_list_and_cancel(
    client: TestClient,
    admin_headers: dict,
    facility_id: int,
    user: tuple[int, dict],
) -> None:
    maintenance = post(client, facility_id, admin_headers).json()["id"]
    make_manager(user[0], facility_id)

    assert list_active(client, facility_id, user[1]).status_code == 200
    assert cancel(client, facility_id, maintenance, user[1]).status_code == 200


def test_unassigned_manager_gets_403(
    client: TestClient,
    admin_headers: dict,
    facility_id: int,
    user: tuple[int, dict],
) -> None:
    maintenance = post(client, facility_id, admin_headers).json()["id"]
    make_manager(user[0])

    assert list_active(client, facility_id, user[1]).status_code == 403
    assert cancel(client, facility_id, maintenance, user[1]).status_code == 403
    assert scalar("SELECT COUNT(*) FROM maintenance") == 1


def test_client_gets_403(
    client: TestClient,
    admin_headers: dict,
    facility_id: int,
    user: tuple[int, dict],
) -> None:
    maintenance = post(client, facility_id, admin_headers).json()["id"]

    assert list_active(client, facility_id, user[1]).status_code == 403
    assert cancel(client, facility_id, maintenance, user[1]).status_code == 403


def test_without_token_gets_401(
    client: TestClient, admin_headers: dict, facility_id: int
) -> None:
    maintenance = post(client, facility_id, admin_headers).json()["id"]

    assert list_active(client, facility_id, {}).status_code == 401
    assert cancel(client, facility_id, maintenance, {}).status_code == 401
