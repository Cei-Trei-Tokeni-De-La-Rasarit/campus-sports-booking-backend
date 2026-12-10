"""Testele pentru preluarea slotului eliberat (KAN-63).

Când rezervarea unui interval cu listă de așteptare se anulează, intervalul e
oferit primului de pe listă, care are 30 de minute să îl confirme
(`POST /lista-asteptare/{id}/confirmare`); altfel trece la următorul.
"""

import threading
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.database import engine
from app.services import facility_service, waitlist_offer_service

FACILITY = {"nume": "Sala 1", "sport": "Tenis", "locatie": "Corp A", "capacitate": 4}

# „Acum” e fixat: 30 noiembrie 2026, ora 12:00 (ora României).
NOW = datetime(2026, 11, 30, 12, 0)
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
    """Utilizatorul care are rezervarea și o anulează."""
    return log_in("titular@student.usv.ro")


@pytest.fixture
def first(log_in: Callable[..., Account]) -> Account:
    """Primul de pe lista de așteptare."""
    return log_in("primul@student.usv.ro")


@pytest.fixture
def second(log_in: Callable[..., Account]) -> Account:
    """Al doilea de pe lista de așteptare."""
    return log_in("al.doilea@student.usv.ro")


@pytest.fixture
def slot(facility_id: int, add_time_slot: Callable[..., int]) -> int:
    """Un interval viitor, încă liber."""
    return add_time_slot(facility_id, DAY)


def book(client: TestClient, headers: dict, slot_id: int) -> int:
    """Rezervă intervalul prin API și întoarce id-ul rezervării."""
    response = client.post(
        "/rezervari",
        json={"slot_id": slot_id, "regulament_acceptat": True},
        headers=headers,
    )
    assert response.status_code == 201, response.json()
    return response.json()["id"]


def join(client: TestClient, headers: dict, slot_id: int) -> int:
    """Înscrie utilizatorul pe listă și întoarce id-ul înscrierii."""
    response = client.post(
        "/lista-asteptare", json={"slot_id": slot_id}, headers=headers
    )
    assert response.status_code == 201, response.json()
    return response.json()["id"]


def cancel(client: TestClient, headers: dict, booking_id: int) -> None:
    """Anulează rezervarea prin API."""
    response = client.delete(f"/rezervari/{booking_id}", headers=headers)
    assert response.status_code == 204, response.json()


def confirm(client: TestClient, headers: dict, entry_id: int, body: object = None):
    """Trimite cererea de confirmare a ofertei, implicit cu regulamentul
    acceptat (KAN-140)."""
    if body is None:
        body = {"regulament_acceptat": True}
    return client.post(
        f"/lista-asteptare/{entry_id}/confirmare", json=body, headers=headers
    )


def entries(client: TestClient, headers: dict) -> list[dict]:
    """Înscrierile utilizatorului, citite prin API."""
    response = client.get("/lista-asteptare", headers=headers)
    assert response.status_code == 200
    return response.json()


def notifications(client: TestClient, headers: dict) -> list[dict]:
    """Notificările utilizatorului, cele mai noi primele."""
    response = client.get("/notificari", headers=headers)
    assert response.status_code == 200
    return response.json()


def slot_status(slot_id: int) -> str:
    """Starea intervalului din baza de date."""
    with engine.connect() as connection:
        return connection.scalar(
            text("SELECT status FROM time_slot WHERE id = :id"), {"id": slot_id}
        )


def expire_offers() -> None:
    """Mută în trecut ofertele în curs, ca cele 30 de minute să fi trecut."""
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE waitlist_entry SET offered_at = "
                "timezone('UTC', now()) - interval '31 minutes' "
                "WHERE offered_at IS NOT NULL"
            )
        )


@pytest.fixture
def offered(
    client: TestClient, owner: Account, first: Account, second: Account, slot: int
) -> tuple[int, int]:
    """Rezervarea e anulată cu doi oameni pe listă; primul primește oferta.

    Întoarce id-urile înscrierilor: (primul, al doilea).
    """
    booking_id = book(client, owner[1], slot)
    first_entry = join(client, first[1], slot)
    second_entry = join(client, second[1], slot)
    cancel(client, owner[1], booking_id)
    return first_entry, second_entry


# Oferta.


def test_cancelled_slot_is_offered_to_the_first_on_the_list(
    client: TestClient, first: Account, second: Account, slot: int, offered: tuple
) -> None:
    # Intervalul rămâne ocupat cât durează oferta, ca nimeni să nu-l ia.
    assert slot_status(slot) == "booked"

    [entry] = entries(client, first[1])
    expires = datetime.fromisoformat(entry["oferta_expira_la"])
    expected = datetime.now(timezone.utc) + timedelta(minutes=30)
    assert abs(expires - expected) < timedelta(minutes=1)
    assert entry["pozitie"] == 1

    [latest] = notifications(client, first[1])
    assert latest["tip"] == "loc_eliberat"
    assert "Confirmă-l în 30 de minute" in latest["mesaj"]

    # Al doilea nu are ofertă și nu primește notificare.
    [other] = entries(client, second[1])
    assert other["oferta_expira_la"] is None
    assert other["pozitie"] == 2
    assert notifications(client, second[1]) == []


def test_cancelled_slot_without_waitlist_becomes_free(
    client: TestClient, owner: Account, slot: int
) -> None:
    cancel(client, owner[1], book(client, owner[1], slot))

    assert slot_status(slot) == "free"


def test_held_slot_cannot_be_booked_directly(
    client: TestClient, log_in: Callable[..., Account], slot: int, offered: tuple
) -> None:
    _, headers = log_in("altcineva@student.usv.ro")

    response = client.post(
        "/rezervari",
        json={"slot_id": slot, "regulament_acceptat": True},
        headers=headers,
    )

    assert response.status_code == 409
    assert response.json() == {"mesaj": "Slotul nu mai este liber."}


def test_rescheduled_booking_offers_the_old_slot(
    client: TestClient,
    owner: Account,
    first: Account,
    facility_id: int,
    slot: int,
    add_time_slot: Callable[..., int],
) -> None:
    booking_id = book(client, owner[1], slot)
    join(client, first[1], slot)
    new_slot = add_time_slot(facility_id, DAY, "12:00", "13:00")

    response = client.patch(
        f"/rezervari/{booking_id}", json={"slot_id": new_slot}, headers=owner[1]
    )

    assert response.status_code == 200
    assert slot_status(slot) == "booked"
    [entry] = entries(client, first[1])
    assert entry["oferta_expira_la"] is not None


# Confirmarea.


def test_first_confirms_and_gets_the_booking(
    client: TestClient, first: Account, second: Account, slot: int, offered: tuple
) -> None:
    first_entry, _ = offered

    response = confirm(client, first[1], first_entry)

    assert response.status_code == 201
    data = response.json()
    assert data["utilizator_id"] == first[0]
    assert data["slot"]["id"] == slot
    assert data["slot"]["stare"] == "rezervat"
    assert data["stare"] == "confirmata"
    assert slot_status(slot) == "booked"
    # Înscrierea a devenit rezervare, iar al doilea avansează pe primul loc.
    assert entries(client, first[1]) == []
    assert [entry["pozitie"] for entry in entries(client, second[1])] == [1]
    bookings = client.get("/rezervari", headers=first[1]).json()
    assert [booking["id"] for booking in bookings] == [data["id"]]
    assert notifications(client, first[1])[0]["tip"] == "confirmare"


def test_second_on_the_list_cannot_confirm(
    client: TestClient, second: Account, offered: tuple
) -> None:
    _, second_entry = offered

    response = confirm(client, second[1], second_entry)

    assert response.status_code == 409
    assert response.json() == {
        "mesaj": "Slotul nu ți-a fost oferit: nu s-a eliberat încă sau nu ești "
        "primul pe listă."
    }


def test_confirm_before_the_slot_is_released(
    client: TestClient, owner: Account, first: Account, slot: int
) -> None:
    book(client, owner[1], slot)
    entry_id = join(client, first[1], slot)

    response = confirm(client, first[1], entry_id)

    assert response.status_code == 409
    assert "nu s-a eliberat încă" in response.json()["mesaj"]


def test_cannot_confirm_someone_elses_entry(
    client: TestClient, second: Account, offered: tuple
) -> None:
    first_entry, _ = offered

    response = confirm(client, second[1], first_entry)

    assert response.status_code == 404
    assert response.json() == {"mesaj": "Înscrierea nu există."}


@pytest.mark.parametrize("entry_id", [999, 2**31])
def test_confirm_missing_entry(
    client: TestClient, first: Account, entry_id: int
) -> None:
    response = confirm(client, first[1], entry_id)

    assert response.status_code == 404
    assert response.json() == {"mesaj": "Înscrierea nu există."}


# Regulamentul (KAN-140): ca la o rezervare normală, trebuie acceptat.


@pytest.mark.parametrize(
    "body",
    [
        {"regulament_acceptat": False},
        {"regulament_acceptat": "true"},
        {"regulament_acceptat": 1},
        {"regulament_acceptat": None},
        {},
    ],
)
def test_confirm_without_accepted_rules_returns_400(
    client: TestClient, first: Account, offered: tuple, slot: int, body: dict
) -> None:
    response = confirm(client, first[1], offered[0], body)

    assert response.status_code == 400
    assert "regulament_acceptat" in response.json()["mesaj"]
    # Oferta rămâne: intervalul e încă ținut pentru primul de pe listă și
    # se poate prelua corect, cu regulamentul acceptat.
    assert slot_status(slot) == "booked"
    assert entries(client, first[1])[0]["oferta_expira_la"] is not None
    assert confirm(client, first[1], offered[0]).status_code == 201


def test_confirm_with_rules_refused_explains_why(
    client: TestClient, first: Account, offered: tuple
) -> None:
    response = confirm(client, first[1], offered[0], {"regulament_acceptat": False})

    assert "Trebuie să accepți regulamentul" in response.json()["mesaj"]


def test_confirm_without_a_body_returns_400(
    client: TestClient, first: Account, offered: tuple
) -> None:
    response = client.post(
        f"/lista-asteptare/{offered[0]}/confirmare", headers=first[1]
    )

    assert response.status_code == 400


def test_rules_are_checked_before_the_offer(
    client: TestClient, second: Account, offered: tuple
) -> None:
    # Al doilea nu are ofertă (ar primi 409), dar regulamentul se verifică
    # întâi, ca la rezervarea normală.
    response = confirm(client, second[1], offered[1], {"regulament_acceptat": False})

    assert response.status_code == 400


def test_confirm_requires_a_token(client: TestClient, offered: tuple) -> None:
    response = client.post(f"/lista-asteptare/{offered[0]}/confirmare")

    assert response.status_code == 401


def test_confirm_respects_the_booking_limit(
    client: TestClient,
    first: Account,
    facility_id: int,
    add_time_slot: Callable[..., int],
    offered: tuple,
) -> None:
    for hour in (14, 16, 18):
        book(
            client,
            first[1],
            add_time_slot(facility_id, DAY, f"{hour}:00", f"{hour + 1}:00"),
        )

    response = confirm(client, first[1], offered[0])

    assert response.status_code == 409
    assert response.json() == {"mesaj": "Poți avea cel mult 3 rezervări active."}
    # Oferta rămâne: poate anula altă rezervare și confirma în timp.
    assert entries(client, first[1])[0]["oferta_expira_la"] is not None


def test_confirm_rejects_an_overlapping_booking(
    client: TestClient,
    first: Account,
    log_in: Callable[..., Account],
    admin_headers: dict[str, str],
    add_time_slot: Callable[..., int],
    offered: tuple,
) -> None:
    other = client.post("/facilitati", json=FACILITY, headers=admin_headers).json()
    book(client, first[1], add_time_slot(other["id"], DAY, "10:30", "11:30"))

    response = confirm(client, first[1], offered[0])

    assert response.status_code == 409
    assert response.json() == {
        "mesaj": "Ai deja o rezervare care se suprapune cu acest interval."
    }


def test_confirm_on_a_slot_blocked_after_the_offer(
    client: TestClient, first: Account, slot: int, offered: tuple
) -> None:
    with engine.begin() as connection:
        connection.execute(
            text("UPDATE time_slot SET status = 'blocked' WHERE id = :id"), {"id": slot}
        )

    response = confirm(client, first[1], offered[0])

    assert response.status_code == 409
    assert response.json() == {"mesaj": "Slotul este blocat și nu poate fi rezervat."}


def test_confirm_after_the_slot_started(
    client: TestClient,
    first: Account,
    offered: tuple,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        facility_service, "romania_now", lambda db: datetime(2026, 12, 2, 10, 5)
    )

    response = confirm(client, first[1], offered[0])

    assert response.status_code == 409
    assert response.json() == {
        "mesaj": "Slotul a început deja și nu mai poate fi rezervat."
    }


# Expirarea ofertei.


def test_expired_offer_passes_to_the_next(
    client: TestClient, first: Account, second: Account, slot: int, offered: tuple
) -> None:
    first_entry, second_entry = offered
    expire_offers()

    response = confirm(client, first[1], first_entry)

    assert response.status_code == 409
    assert response.json() == {
        "mesaj": "Timpul de confirmare a expirat și ai ieșit de pe listă."
    }
    assert entries(client, first[1]) == []
    [expired, released] = notifications(client, first[1])
    assert expired["tip"] == "oferta_expirata"
    assert expired["mesaj"].endswith(
        "Timpul de confirmare a expirat și ai ieșit de pe listă."
    )
    assert released["tip"] == "loc_eliberat"
    # Al doilea primește acum oferta, cu 30 de minute ale lui.
    [entry] = entries(client, second[1])
    assert entry["pozitie"] == 1
    assert entry["oferta_expira_la"] is not None
    assert notifications(client, second[1])[0]["tip"] == "loc_eliberat"
    assert slot_status(slot) == "booked"

    assert confirm(client, second[1], second_entry).status_code == 201


def test_expired_offer_with_nobody_left_frees_the_slot(
    client: TestClient,
    owner: Account,
    first: Account,
    facility_id: int,
    slot: int,
    log_in: Callable[..., Account],
) -> None:
    booking_id = book(client, owner[1], slot)
    join(client, first[1], slot)
    cancel(client, owner[1], booking_id)
    expire_offers()

    # Calendarul rezolvă oferta expirată și arată intervalul liber.
    response = client.get(
        f"/facilitati/{facility_id}/sloturi", params={"de_la": DAY, "pana_la": DAY}
    )
    assert response.status_code == 200
    assert [s["stare"] for s in response.json() if s["id"] == slot] == ["liber"]

    _, headers = log_in("altcineva@student.usv.ro")
    book(client, headers, slot)


def test_any_request_to_notifications_moves_an_expired_offer_on(
    client: TestClient,
    second: Account,
    log_in: Callable[..., Account],
    offered: tuple,
) -> None:
    expire_offers()
    _, headers = log_in("trecator@student.usv.ro")

    notifications(client, headers)

    assert entries(client, second[1])[0]["oferta_expira_la"] is not None


# Părăsirea listei cu oferta în curs.


def test_leaving_with_an_offer_passes_it_to_the_next(
    client: TestClient, first: Account, second: Account, slot: int, offered: tuple
) -> None:
    response = client.delete(f"/lista-asteptare/{offered[0]}", headers=first[1])

    assert response.status_code == 204
    [entry] = entries(client, second[1])
    assert entry["oferta_expira_la"] is not None
    assert slot_status(slot) == "booked"


def test_last_one_leaving_with_an_offer_frees_the_slot(
    client: TestClient, owner: Account, first: Account, slot: int
) -> None:
    booking_id = book(client, owner[1], slot)
    entry_id = join(client, first[1], slot)
    cancel(client, owner[1], booking_id)

    response = client.delete(f"/lista-asteptare/{entry_id}", headers=first[1])

    assert response.status_code == 204
    assert slot_status(slot) == "free"


def test_expired_offer_with_nobody_left_says_only_that_you_left(
    client: TestClient, owner: Account, first: Account, slot: int
) -> None:
    booking_id = book(client, owner[1], slot)
    join(client, first[1], slot)
    cancel(client, owner[1], booking_id)
    expire_offers()

    latest = notifications(client, first[1])[0]

    # Nu mai e nimeni pe listă: mesajul nu spune că locul a trecut mai departe.
    assert latest["tip"] == "oferta_expirata"
    assert "următorul" not in latest["mesaj"]
    assert slot_status(slot) == "free"


def test_confirm_when_the_entry_disappears_during_the_check(
    client: TestClient,
    first: Account,
    offered: tuple,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Altă cerere (de exemplu, un al doilea click) șterge înscrierea exact după
    # rezolvarea ofertelor expirate: răspunsul e 404, nu eroarea 500.
    original = waitlist_offer_service.process_expired_offers

    def process_then_delete(db: object) -> int:
        handled = original(db)
        with engine.begin() as connection:
            connection.execute(
                text("DELETE FROM waitlist_entry WHERE id = :id"), {"id": offered[0]}
            )
        return handled

    monkeypatch.setattr(
        waitlist_offer_service, "process_expired_offers", process_then_delete
    )

    response = confirm(client, first[1], offered[0])

    assert response.status_code == 404
    assert response.json() == {"mesaj": "Înscrierea nu există."}


# Cereri simultane.


def test_crossed_cancellations_do_not_deadlock(
    client: TestClient,
    log_in: Callable[..., Account],
    facility_id: int,
    add_time_slot: Callable[..., int],
) -> None:
    # Ana așteaptă intervalul lui Mihai și Mihai pe al Anei; amândoi anulează
    # în același timp. Fiecare anulare blochează propriul utilizator și scrie
    # notificarea „loc_eliberat” pentru celălalt (cheie străină spre „user”).
    ana = log_in("ana.cruce@student.usv.ro")
    mihai = log_in("mihai.cruce@student.usv.ro")
    for hour in (8, 10, 12, 14, 16):
        ana_slot = add_time_slot(facility_id, DAY, f"{hour}:00", f"{hour + 1}:00")
        mihai_slot = add_time_slot(facility_id, DAY, f"{hour + 1}:00", f"{hour + 2}:00")
        ana_booking = book(client, ana[1], ana_slot)
        mihai_booking = book(client, mihai[1], mihai_slot)
        join(client, ana[1], mihai_slot)
        join(client, mihai[1], ana_slot)

        start_together = threading.Barrier(2)
        codes: list[int] = []

        def cancel_together(headers: dict, booking_id: int) -> None:
            start_together.wait()
            codes.append(
                client.delete(f"/rezervari/{booking_id}", headers=headers).status_code
            )

        threads = [
            threading.Thread(target=cancel_together, args=(ana[1], ana_booking)),
            threading.Thread(target=cancel_together, args=(mihai[1], mihai_booking)),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        assert codes == [204, 204], f"ora {hour}: {codes}"
        # Fiecare a primit oferta pentru intervalul celuilalt.
        assert slot_status(ana_slot) == "booked"
        assert slot_status(mihai_slot) == "booked"
        for headers, offered_slot in ((ana[1], mihai_slot), (mihai[1], ana_slot)):
            [entry] = [
                e for e in entries(client, headers) if e["slot"]["id"] == offered_slot
            ]
            assert entry["oferta_expira_la"] is not None


def test_simultaneous_confirmations_create_one_booking(
    client: TestClient, first: Account, slot: int, offered: tuple
) -> None:
    results: list[int] = []

    def send() -> None:
        results.append(confirm(client, first[1], offered[0]).status_code)

    threads = [threading.Thread(target=send) for _ in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sorted(results)[0] == 201
    assert results.count(201) == 1
    with engine.connect() as connection:
        count = connection.scalar(
            text(
                "SELECT count(*) FROM booking WHERE slot_id = :id "
                "AND status = 'confirmed'"
            ),
            {"id": slot},
        )
    assert count == 1
