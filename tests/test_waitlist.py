"""Testele pentru lista de așteptare (/lista-asteptare, KAN-62)."""

import threading
import time
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.database import SessionLocal, engine
from app.services import facility_service, waitlist_service

FACILITY = {"nume": "Sala 1", "sport": "Tenis", "locatie": "Corp A", "capacitate": 4}

# „Acum” e fixat: 30 noiembrie 2026, ora 12:00 (ora României).
NOW = datetime(2026, 11, 30, 12, 0)
TODAY = "2026-11-30"
DAY = "2026-12-02"

Account = tuple[int, dict[str, str]]


@pytest.fixture(autouse=True)
def fixed_now(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ora României e fixată la NOW."""
    monkeypatch.setattr(facility_service, "romania_now", lambda db: NOW)


@pytest.fixture
def facility_id(client: TestClient, admin_headers: dict[str, str]) -> int:
    """O facilitate activă."""
    response = client.post("/facilitati", json=FACILITY, headers=admin_headers)
    assert response.status_code == 201
    return response.json()["id"]


@pytest.fixture
def owner(log_in: Callable[..., Account]) -> Account:
    """Utilizatorul care are rezervarea."""
    return log_in("titular@student.usv.ro")


@pytest.fixture
def user(log_in: Callable[..., Account]) -> Account:
    """Utilizatorul care se înscrie pe listă."""
    return log_in("asteapta@student.usv.ro")


@pytest.fixture
def booked_slot(
    client: TestClient,
    owner: Account,
    facility_id: int,
    add_time_slot: Callable[..., int],
) -> int:
    """Un interval viitor, rezervat prin API de `owner`."""
    slot = add_time_slot(facility_id, DAY)
    book(client, owner[1], slot)
    return slot


def book(client: TestClient, headers: dict, slot: int) -> int:
    """Rezervă intervalul prin API și întoarce id-ul rezervării."""
    response = client.post(
        "/rezervari",
        json={"slot_id": slot, "regulament_acceptat": True},
        headers=headers,
    )
    assert response.status_code == 201, response.json()
    return response.json()["id"]


def join(client: TestClient, headers: dict, slot: object):
    """Trimite cererea de înscriere."""
    return client.post("/lista-asteptare", json={"slot_id": slot}, headers=headers)


def my_entries(client: TestClient, headers: dict) -> list[dict]:
    """Înscrierile utilizatorului, citite prin API."""
    response = client.get("/lista-asteptare", headers=headers)
    assert response.status_code == 200
    return response.json()


def run_sql(sql: str, **params: object) -> None:
    """Modifică direct baza de test."""
    with engine.begin() as connection:
        connection.execute(text(sql), params)


def positions(slot: int) -> list[int]:
    """Pozițiile din baza de date pentru un interval."""
    with engine.connect() as connection:
        return list(
            connection.scalars(
                text(
                    "SELECT position FROM waitlist_entry WHERE slot_id = :id "
                    "ORDER BY position"
                ),
                {"id": slot},
            )
        )


# Înscrierea.


def test_join_returns_entry_on_first_place(
    client: TestClient, user: Account, facility_id: int, booked_slot: int
) -> None:
    response = join(client, user[1], booked_slot)

    assert response.status_code == 201
    data = response.json()
    joined_at = datetime.fromisoformat(data.pop("data_inscrierii"))
    assert abs(datetime.now(timezone.utc) - joined_at) < timedelta(minutes=1)
    entry_id = data.pop("id")
    assert data == {
        "utilizator_id": user[0],
        "pozitie": 1,
        "slot": {
            "id": booked_slot,
            "facilitate_id": facility_id,
            "data": DAY,
            "ora_start": "10:00",
            "ora_sfarsit": "11:00",
            "stare": "rezervat",
        },
        # Fără ofertă cât rezervarea există (KAN-63).
        "oferta_expira_la": None,
    }
    assert [entry["id"] for entry in my_entries(client, user[1])] == [entry_id]


def test_places_follow_the_joining_order(
    client: TestClient, log_in: Callable[..., Account], booked_slot: int
) -> None:
    for place in (1, 2, 3):
        _, headers = log_in(f"student{place}@student.usv.ro")
        assert join(client, headers, booked_slot).json()["pozitie"] == place


def test_each_slot_has_its_own_list(
    client: TestClient,
    owner: Account,
    user: Account,
    facility_id: int,
    booked_slot: int,
    add_time_slot: Callable[..., int],
) -> None:
    other_slot = add_time_slot(facility_id, DAY, "15:00", "16:00")
    book(client, owner[1], other_slot)

    assert join(client, user[1], booked_slot).json()["pozitie"] == 1
    assert join(client, user[1], other_slot).json()["pozitie"] == 1


def test_join_twice_returns_409(
    client: TestClient, user: Account, booked_slot: int
) -> None:
    join(client, user[1], booked_slot)

    response = join(client, user[1], booked_slot)

    assert response.status_code == 409
    assert response.json() == {
        "mesaj": "Ești deja pe lista de așteptare pentru acest slot."
    }
    assert positions(booked_slot) == [1]


def test_join_free_slot_returns_409(
    client: TestClient,
    user: Account,
    facility_id: int,
    add_time_slot: Callable[..., int],
) -> None:
    slot = add_time_slot(facility_id, DAY)

    response = join(client, user[1], slot)

    assert response.status_code == 409
    assert response.json() == {"mesaj": "Slotul este liber: îl poți rezerva direct."}
    assert positions(slot) == []


def test_join_blocked_slot_returns_409(
    client: TestClient,
    user: Account,
    facility_id: int,
    add_time_slot: Callable[..., int],
) -> None:
    slot = add_time_slot(facility_id, DAY, status="blocked")

    response = join(client, user[1], slot)

    assert response.status_code == 409
    assert response.json() == {"mesaj": "Slotul este blocat și nu poate fi rezervat."}
    assert positions(slot) == []


def test_join_own_booking_returns_409(
    client: TestClient, owner: Account, booked_slot: int
) -> None:
    response = join(client, owner[1], booked_slot)

    assert response.status_code == 409
    assert response.json() == {"mesaj": "Slotul este deja rezervat de tine."}
    assert positions(booked_slot) == []


def test_user_who_cancelled_can_join_after_someone_else_books(
    client: TestClient,
    owner: Account,
    user: Account,
    facility_id: int,
    add_time_slot: Callable[..., int],
) -> None:
    slot = add_time_slot(facility_id, DAY)
    booking = book(client, owner[1], slot)
    response = client.delete(f"/rezervari/{booking}", headers=owner[1])
    assert response.status_code == 204
    book(client, user[1], slot)

    assert join(client, owner[1], slot).status_code == 201


@pytest.mark.parametrize("status", ["inactive", "under_maintenance"])
def test_join_in_unavailable_facility_returns_409(
    client: TestClient, user: Account, facility_id: int, booked_slot: int, status: str
) -> None:
    run_sql(
        "UPDATE facility SET status = :status WHERE id = :id",
        status=status,
        id=facility_id,
    )

    response = join(client, user[1], booked_slot)

    assert response.status_code == 409
    assert response.json() == {"mesaj": "Facilitatea nu poate fi rezervată acum."}
    assert positions(booked_slot) == []


@pytest.mark.parametrize(
    ("start", "expected"), [("11:00", 409), ("12:00", 409), ("12:01", 201)]
)
def test_join_only_before_the_slot_starts(
    client: TestClient,
    user: Account,
    facility_id: int,
    add_time_slot: Callable[..., int],
    start: str,
    expected: int,
) -> None:
    slot = add_time_slot(facility_id, TODAY, start, "14:00", "booked")

    response = join(client, user[1], slot)

    assert response.status_code == expected
    if expected == 409:
        assert response.json() == {
            "mesaj": "Slotul a început deja și nu mai are listă de așteptare."
        }


@pytest.mark.parametrize("slot", [999, 2_147_483_647])
def test_join_missing_slot_returns_404(
    client: TestClient, user: Account, slot: int
) -> None:
    response = join(client, user[1], slot)

    assert response.status_code == 404
    assert response.json() == {"mesaj": "Slotul nu există."}


@pytest.mark.parametrize(
    "slot", [None, "", "   ", "1", 1.5, True, 0, -1, 2_147_483_648, [], {}]
)
def test_join_with_invalid_slot_returns_400(
    client: TestClient, user: Account, booked_slot: int, slot: object
) -> None:
    response = join(client, user[1], slot)

    assert response.status_code == 400
    assert response.json()["mesaj"]
    assert positions(booked_slot) == []


@pytest.mark.parametrize("body", [None, {}, []])
def test_join_without_data_returns_400(
    client: TestClient, user: Account, body: object
) -> None:
    response = client.post("/lista-asteptare", json=body, headers=user[1])

    assert response.status_code == 400
    assert response.json()["mesaj"]


def test_user_comes_from_token_not_from_body(
    client: TestClient, owner: Account, user: Account, booked_slot: int
) -> None:
    response = client.post(
        "/lista-asteptare",
        json={"slot_id": booked_slot, "utilizator_id": owner[0]},
        headers=user[1],
    )

    assert response.status_code == 201
    assert response.json()["utilizator_id"] == user[0]


# Lista înscrierilor proprii.


def test_list_is_empty_at_first(client: TestClient, user: Account) -> None:
    assert my_entries(client, user[1]) == []


def test_list_shows_only_own_entries_with_place(
    client: TestClient, log_in: Callable[..., Account], user: Account, booked_slot: int
) -> None:
    _, other = log_in("alt.student@student.usv.ro")
    join(client, other, booked_slot)
    join(client, user[1], booked_slot)

    entries = my_entries(client, user[1])

    assert [(e["utilizator_id"], e["pozitie"]) for e in entries] == [(user[0], 2)]


def test_list_hides_started_slots_and_is_sorted(
    client: TestClient,
    user: Account,
    facility_id: int,
    add_time_slot: Callable[..., int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    late = add_time_slot(facility_id, DAY, "15:00", "16:00", "booked")
    early = add_time_slot(facility_id, DAY, "09:00", "10:00", "booked")
    soon = add_time_slot(facility_id, TODAY, "13:00", "14:00", "booked")
    for slot in (late, early, soon):
        assert join(client, user[1], slot).status_code == 201

    def listed() -> list[int]:
        return [entry["slot"]["id"] for entry in my_entries(client, user[1])]

    assert listed() == [soon, early, late]
    # La 13:00 fix, primul interval a început.
    start = datetime(2026, 11, 30, 13, 0)
    monkeypatch.setattr(facility_service, "romania_now", lambda db: start)
    assert listed() == [early, late]


# Părăsirea listei.


def test_leave_moves_the_others_forward(
    client: TestClient, log_in: Callable[..., Account], booked_slot: int
) -> None:
    people = [log_in(f"student{i}@student.usv.ro")[1] for i in range(3)]
    entries = [join(client, headers, booked_slot).json()["id"] for headers in people]

    response = client.delete(f"/lista-asteptare/{entries[1]}", headers=people[1])

    assert response.status_code == 204
    assert response.content == b""
    assert my_entries(client, people[0])[0]["pozitie"] == 1
    assert my_entries(client, people[1]) == []
    assert my_entries(client, people[2])[0]["pozitie"] == 2


def test_rejoin_goes_to_the_end(
    client: TestClient, log_in: Callable[..., Account], booked_slot: int
) -> None:
    people = [log_in(f"student{i}@student.usv.ro")[1] for i in range(3)]
    entries = [join(client, headers, booked_slot).json()["id"] for headers in people]
    client.delete(f"/lista-asteptare/{entries[0]}", headers=people[0])

    response = join(client, people[0], booked_slot)

    assert response.status_code == 201
    assert response.json()["pozitie"] == 3
    assert my_entries(client, people[1])[0]["pozitie"] == 1
    assert my_entries(client, people[2])[0]["pozitie"] == 2


def test_leave_twice_returns_404(
    client: TestClient, user: Account, booked_slot: int
) -> None:
    entry = join(client, user[1], booked_slot).json()["id"]
    client.delete(f"/lista-asteptare/{entry}", headers=user[1])

    response = client.delete(f"/lista-asteptare/{entry}", headers=user[1])

    assert response.status_code == 404
    assert response.json() == {"mesaj": "Înscrierea nu există."}


def test_leave_entry_of_another_user_returns_404(
    client: TestClient, owner: Account, user: Account, booked_slot: int
) -> None:
    entry = join(client, user[1], booked_slot).json()["id"]

    response = client.delete(f"/lista-asteptare/{entry}", headers=owner[1])

    assert response.status_code == 404
    assert response.json() == {"mesaj": "Înscrierea nu există."}
    assert len(my_entries(client, user[1])) == 1


@pytest.mark.parametrize("entry", [0, -1, 999, 2_147_483_648, 10**30])
def test_leave_missing_entry_returns_404(
    client: TestClient, user: Account, entry: int
) -> None:
    response = client.delete(f"/lista-asteptare/{entry}", headers=user[1])

    assert response.status_code == 404
    assert response.json() == {"mesaj": "Înscrierea nu există."}


def test_leave_with_text_id_returns_400(client: TestClient, user: Account) -> None:
    response = client.delete("/lista-asteptare/abc", headers=user[1])

    assert response.status_code == 400


# Autentificarea.


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer gresit"}])
def test_endpoints_require_authentication(
    client: TestClient, user: Account, booked_slot: int, headers: dict
) -> None:
    entry = join(client, user[1], booked_slot).json()["id"]

    assert client.get("/lista-asteptare", headers=headers).status_code == 401
    assert join(client, headers, booked_slot).status_code == 401
    response = client.delete(f"/lista-asteptare/{entry}", headers=headers)
    assert response.status_code == 401
    assert positions(booked_slot) == [1]


# Cereri în același timp.


def join_together(user_ids: list[int], slot: int) -> list[object]:
    """Înscrie utilizatorii în același moment; întoarce locurile sau erorile."""
    start_together = threading.Barrier(len(user_ids))
    results: list[object] = []

    def attempt(user_id: int) -> None:
        start_together.wait()
        with SessionLocal() as db:
            try:
                results.append(waitlist_service.join_waitlist(db, user_id, slot)[1])
            except Exception as error:  # noqa: BLE001 - o verifică testul
                results.append(type(error))

    threads = [threading.Thread(target=attempt, args=(i,)) for i in user_ids]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return results


@pytest.fixture
def slow_check(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pauză după verificări, ca cererile simultane să se suprapună sigur."""
    real_check = waitlist_service.check_can_join

    def check_then_wait(*args: object) -> None:
        real_check(*args)
        time.sleep(0.3)

    monkeypatch.setattr(waitlist_service, "check_can_join", check_then_wait)


def test_simultaneous_joins_get_different_positions(
    log_in: Callable[..., Account], booked_slot: int, slow_check: None
) -> None:
    user_ids = [log_in(f"student{i}@student.usv.ro")[0] for i in range(4)]

    results = join_together(user_ids, booked_slot)

    assert sorted(results) == [1, 2, 3, 4]
    assert positions(booked_slot) == [1, 2, 3, 4]


def test_simultaneous_joins_of_same_user_create_one_entry(
    user: Account, booked_slot: int, slow_check: None
) -> None:
    results = join_together([user[0], user[0]], booked_slot)

    assert 1 in results
    assert waitlist_service.AlreadyOnWaitlistError in results
    assert positions(booked_slot) == [1]


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ("UPDATE time_slot SET status = 'free'", waitlist_service.SlotFreeError),
        ("DELETE FROM time_slot", waitlist_service.SlotNotFoundError),
        (
            "UPDATE facility SET status = 'inactive'",
            waitlist_service.FacilityNotActiveError,
        ),
    ],
)
def test_join_waits_for_a_change_in_progress(
    user: Account, booked_slot: int, change: str, error: type[Exception]
) -> None:
    results: list[object] = []
    # Altă cerere a schimbat intervalul sau sala, dar nu a terminat tranzacția.
    with engine.connect() as connection:
        connection.execute(text(change))
        thread = threading.Thread(
            target=lambda: results.extend(join_together([user[0]], booked_slot))
        )
        thread.start()
        time.sleep(0.5)
        connection.commit()
        thread.join()

    assert results == [error]
    assert positions(booked_slot) == []
