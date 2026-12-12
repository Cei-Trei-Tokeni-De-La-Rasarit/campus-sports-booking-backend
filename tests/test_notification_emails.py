"""Testele pentru notificările pe email (KAN-65).

Cu `notificari_email` activ, fiecare notificare din aplicație pleacă și pe
email, după commit. Niciun email real: fixture-ul `sent_emails` din conftest
reține emailurile, iar aici executorul trimite imediat, ca testul să vadă
rezultatul fără să aștepte un fir din fundal.
"""

import logging
from collections.abc import Callable, Iterator
from concurrent.futures import Executor, Future
from datetime import datetime
from email.message import EmailMessage

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.database import SessionLocal, engine
from app.services import (
    email_service,
    facility_service,
    notification_email_service,
    notification_service,
)

FACILITY = {"nume": "Sala 1", "sport": "Tenis", "locatie": "Corp A", "capacitate": 4}
# „Acum” e fixat: luni, 30 noiembrie 2026, ora 12:00 (ora României).
NOW = datetime(2026, 11, 30, 12, 0)
DAY = "2026-12-02"
SLOT_TEXT = "Sala 1 · Miercuri, 2 decembrie · 10:00 – 11:00"
OTHER_SLOT_TEXT = "Sala 1 · Miercuri, 2 decembrie · 12:00 – 13:00"
LINK = "/notificari"
STOP_TEXT = "Primește notificările și pe email"
ME = "/utilizatori/eu"

Account = tuple[int, dict[str, str]]


class ImmediateExecutor(Executor):
    """Rulează sarcina pe loc, în locul firului din fundal."""

    def submit(self, fn: Callable, /, *args: object, **kwargs: object) -> Future:
        future: Future = Future()
        try:
            future.set_result(fn(*args, **kwargs))
        except Exception as error:  # pragma: no cover - send_one prinde erorile
            future.set_exception(error)
        return future


class DeferredExecutor(Executor):
    """Reține sarcinile și le rulează doar la cerere."""

    def __init__(self) -> None:
        self.tasks: list[tuple[Callable, tuple]] = []

    def submit(self, fn: Callable, /, *args: object, **kwargs: object) -> Future:
        self.tasks.append((fn, args))
        return Future()

    def run_all(self) -> None:
        for fn, args in self.tasks:
            fn(*args)


class FailingSender:
    """Trimițătorul care eșuează mereu, ca un server SMTP căzut."""

    def send(self, message: EmailMessage) -> None:
        raise email_service.EmailSendError("Emailul nu a putut fi trimis.")


@pytest.fixture(autouse=True)
def fixed_now(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ora României e fixată la NOW."""
    monkeypatch.setattr(facility_service, "romania_now", lambda db: NOW)


@pytest.fixture(autouse=True)
def immediate_executor() -> Iterator[None]:
    """Emailurile pleacă imediat după commit, în același fir."""
    previous = notification_email_service.use_executor(ImmediateExecutor())
    yield
    notification_email_service.use_executor(previous)


@pytest.fixture
def facility_id(client: TestClient, admin_headers: dict[str, str]) -> int:
    response = client.post("/facilitati", json=FACILITY, headers=admin_headers)
    assert response.status_code == 201
    return response.json()["id"]


@pytest.fixture
def slot(facility_id: int, add_time_slot: Callable[..., int]) -> int:
    """Intervalul miercuri, 2 decembrie, 10:00 – 11:00."""
    return add_time_slot(facility_id, DAY, "10:00", "11:00")


@pytest.fixture
def other_slot(facility_id: int, add_time_slot: Callable[..., int]) -> int:
    """Intervalul miercuri, 2 decembrie, 12:00 – 13:00."""
    return add_time_slot(facility_id, DAY, "12:00", "13:00")


@pytest.fixture
def user(log_in: Callable[..., Account]) -> Account:
    """Ana, cu notificările pe email pornite."""
    account = log_in("ana.email@student.usv.ro")
    set_preference(account, True)
    return account


def set_preference(account: Account, enabled: bool) -> None:
    """Schimbă preferința direct în baza de test."""
    with engine.begin() as connection:
        connection.execute(
            text('UPDATE "user" SET email_notifications = :on WHERE id = :id'),
            {"on": enabled, "id": account[0]},
        )


def patch_me(client: TestClient, body: object, headers: dict | None = None):
    return client.patch(ME, json=body, headers=headers or {})


def book(client: TestClient, headers: dict, slot_id: int) -> int:
    response = client.post(
        "/rezervari",
        json={"slot_id": slot_id, "regulament_acceptat": True},
        headers=headers,
    )
    assert response.status_code == 201, response.json()
    return response.json()["id"]


def cancel(client: TestClient, headers: dict, booking_id: int) -> None:
    response = client.delete(f"/rezervari/{booking_id}", headers=headers)
    assert response.status_code == 204, response.json()


def join(client: TestClient, headers: dict, slot_id: int) -> int:
    response = client.post(
        "/lista-asteptare", json={"slot_id": slot_id}, headers=headers
    )
    assert response.status_code == 201, response.json()
    return response.json()["id"]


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


def notification_types(client: TestClient, headers: dict) -> list[str]:
    response = client.get("/notificari", headers=headers)
    assert response.status_code == 200
    return [n["tip"] for n in response.json()]


def summary(sent: list[EmailMessage]) -> list[tuple[str, str]]:
    """Destinatarul și subiectul fiecărui email „trimis”."""
    return [(m["To"], m["Subject"]) for m in sent]


def subject(title: str) -> str:
    return f"{title} · Campus Sports Booking"


# Preferința: PATCH /utilizatori/eu.


def test_user_turns_email_notifications_on_and_off(
    client: TestClient, log_in: Callable[..., Account]
) -> None:
    _, headers = log_in("ana.email@student.usv.ro")

    response = patch_me(client, {"notificari_email": True}, headers)
    assert response.status_code == 200
    assert response.json()["notificari_email"] is True
    assert client.get(ME, headers=headers).json()["notificari_email"] is True

    response = patch_me(client, {"notificari_email": False}, headers)
    assert response.status_code == 200
    assert response.json()["notificari_email"] is False
    assert client.get(ME, headers=headers).json()["notificari_email"] is False


def test_patch_me_returns_the_whole_profile(
    client: TestClient, log_in: Callable[..., Account]
) -> None:
    user_id, headers = log_in("ana.email@student.usv.ro")

    response = patch_me(client, {"notificari_email": True}, headers)

    assert response.json() == {
        "id": user_id,
        "nume": "Andrei Popescu",
        "email": "ana.email@student.usv.ro",
        "rol": "client",
        "notificari_email": True,
        "facilitati_alocate": [],
    }


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"notificari_email": None},
        {"notificari_email": "true"},
        {"notificari_email": 1},
        {"notificari_email": 0},
        {"notificari_email": ""},
        {"notificari_email": "\x00"},
        {"notificari_email": [True]},
        [],
        "true",
    ],
)
def test_patch_me_with_invalid_body_returns_400(
    client: TestClient, log_in: Callable[..., Account], body: object
) -> None:
    _, headers = log_in("ana.email@student.usv.ro")

    response = patch_me(client, body, headers)

    assert response.status_code == 400
    assert "mesaj" in response.json()
    assert client.get(ME, headers=headers).json()["notificari_email"] is False


def test_patch_me_without_body_returns_400(
    client: TestClient, log_in: Callable[..., Account]
) -> None:
    _, headers = log_in("ana.email@student.usv.ro")

    response = client.patch(ME, headers=headers)

    assert response.status_code == 400


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer token-invalid"}])
def test_patch_me_without_valid_token_returns_401(
    client: TestClient, headers: dict
) -> None:
    response = patch_me(client, {"notificari_email": True}, headers)

    assert response.status_code == 401


def test_users_change_only_their_own_preference(
    client: TestClient, log_in: Callable[..., Account]
) -> None:
    _, ana = log_in("ana.email@student.usv.ro")
    _, mihai = log_in("mihai.email@student.usv.ro")

    patch_me(client, {"notificari_email": True}, ana)

    assert client.get(ME, headers=mihai).json()["notificari_email"] is False


def test_manager_keeps_assigned_facilities_in_the_answer(
    client: TestClient, log_in: Callable[..., Account], facility_id: int
) -> None:
    manager_id, headers = log_in("manager.email@usv.ro")
    with engine.begin() as connection:
        connection.execute(
            text("UPDATE \"user\" SET role = 'manager' WHERE id = :id"),
            {"id": manager_id},
        )
        connection.execute(
            text(
                "INSERT INTO facility_manager (manager_id, facility_id) "
                "VALUES (:manager, :facility)"
            ),
            {"manager": manager_id, "facility": facility_id},
        )

    response = patch_me(client, {"notificari_email": True}, headers)

    assert response.status_code == 200
    assert response.json()["facilitati_alocate"] == [facility_id]


# Emailul pentru fiecare tip de notificare.


def test_booking_sends_confirmation_email(
    client: TestClient, user: Account, slot: int, sent_emails: list
) -> None:
    book(client, user[1], slot)

    [message] = sent_emails
    assert message["To"] == "ana.email@student.usv.ro"
    assert message["Subject"] == subject("Rezervare confirmată")
    body = message.get_content()
    assert "Bună, Andrei Popescu," in body
    assert SLOT_TEXT in body
    assert f"{notification_email_service.FRONTEND_URL}{LINK}" in body
    assert STOP_TEXT in body


def test_cancellation_sends_email(
    client: TestClient, user: Account, slot: int, sent_emails: list
) -> None:
    cancel(client, user[1], book(client, user[1], slot))

    assert [m["Subject"] for m in sent_emails] == [
        subject("Rezervare confirmată"),
        subject("Rezervare anulată"),
    ]
    assert SLOT_TEXT in sent_emails[1].get_content()


def test_reschedule_sends_email(
    client: TestClient, user: Account, slot: int, other_slot: int, sent_emails: list
) -> None:
    booking_id = book(client, user[1], slot)

    response = client.patch(
        f"/rezervari/{booking_id}", json={"slot_id": other_slot}, headers=user[1]
    )

    assert response.status_code == 200, response.json()
    message = sent_emails[-1]
    assert message["Subject"] == subject("Rezervare reprogramată")
    assert SLOT_TEXT in message.get_content()
    assert OTHER_SLOT_TEXT in message.get_content()


def test_maintenance_sends_email(
    client: TestClient,
    user: Account,
    slot: int,
    facility_id: int,
    admin_headers: dict,
    sent_emails: list,
) -> None:
    book(client, user[1], slot)

    response = client.post(
        f"/facilitati/{facility_id}/mentenanta",
        json={
            "data_start": f"{DAY}T10:00:00",
            "data_sfarsit": f"{DAY}T12:00:00",
            "motiv": "Schimbarea fileului",
        },
        headers=admin_headers,
    )

    assert response.status_code == 201, response.json()
    message = sent_emails[-1]
    assert message["To"] == "ana.email@student.usv.ro"
    assert message["Subject"] == subject("Rezervare anulată din cauza mentenanței")
    assert "Schimbarea fileului" in message.get_content()


def test_waitlist_offer_and_its_expiry_send_emails(
    client: TestClient,
    user: Account,
    log_in: Callable[..., Account],
    slot: int,
    sent_emails: list,
) -> None:
    _, owner = log_in("titular@student.usv.ro")
    booking_id = book(client, owner, slot)
    join(client, user[1], slot)

    cancel(client, owner, booking_id)
    assert summary(sent_emails) == [
        ("ana.email@student.usv.ro", subject("Un loc s-a eliberat"))
    ]

    expire_offers()
    # Oferta expirată se descoperă la următoarea cerere, care o și salvează.
    assert notification_types(client, user[1])[0] == "oferta_expirata"
    assert summary(sent_emails)[-1] == (
        "ana.email@student.usv.ro",
        subject("Oferta din lista de așteptare a expirat"),
    )


def test_taking_the_offered_slot_sends_confirmation_email(
    client: TestClient,
    user: Account,
    log_in: Callable[..., Account],
    slot: int,
    sent_emails: list,
) -> None:
    _, owner = log_in("titular@student.usv.ro")
    booking_id = book(client, owner, slot)
    entry = join(client, user[1], slot)
    cancel(client, owner, booking_id)

    response = client.post(
        f"/lista-asteptare/{entry}/confirmare",
        json={"regulament_acceptat": True},
        headers=user[1],
    )

    assert response.status_code == 201, response.json()
    assert sent_emails[-1]["Subject"] == subject("Rezervare confirmată")


@pytest.mark.parametrize(
    ("type_", "title"),
    [
        ("confirmation", "Rezervare confirmată"),
        ("cancellation", "Rezervare anulată"),
        ("reschedule", "Rezervare reprogramată"),
        ("maintenance", "Rezervare anulată din cauza mentenanței"),
        ("slot_released", "Un loc s-a eliberat"),
        ("offer_expired", "Oferta din lista de așteptare a expirat"),
        ("tip_nou", "Notificare nouă"),
    ],
)
def test_each_notification_type_has_its_subject(type_: str, title: str) -> None:
    assert notification_email_service.subject_for(type_) == subject(title)


# Când nu pleacă niciun email.


def test_no_email_without_the_preference(
    client: TestClient, log_in: Callable[..., Account], slot: int, sent_emails: list
) -> None:
    _, headers = log_in("ana.email@student.usv.ro")

    book(client, headers, slot)

    assert notification_types(client, headers) == ["confirmare"]
    assert sent_emails == []


def test_email_goes_only_to_the_user_with_the_preference(
    client: TestClient,
    user: Account,
    log_in: Callable[..., Account],
    slot: int,
    other_slot: int,
    sent_emails: list,
) -> None:
    _, mihai = log_in("mihai.email@student.usv.ro")

    book(client, mihai, other_slot)
    book(client, user[1], slot)

    assert [m["To"] for m in sent_emails] == ["ana.email@student.usv.ro"]


def test_no_email_after_the_preference_is_turned_off(
    client: TestClient, user: Account, slot: int, sent_emails: list
) -> None:
    assert patch_me(client, {"notificari_email": False}, user[1]).status_code == 200

    book(client, user[1], slot)

    assert sent_emails == []


def test_refused_booking_sends_no_email(
    client: TestClient,
    user: Account,
    log_in: Callable[..., Account],
    slot: int,
    sent_emails: list,
) -> None:
    _, mihai = log_in("mihai.email@student.usv.ro")
    book(client, mihai, slot)

    response = client.post(
        "/rezervari",
        json={"slot_id": slot, "regulament_acceptat": True},
        headers=user[1],
    )

    assert response.status_code == 409
    assert sent_emails == []


def test_rolled_back_notification_sends_no_email(
    user: Account, sent_emails: list
) -> None:
    with SessionLocal() as db:
        notification_service.add_notification(db, user[0], "confirmation", "Text")
        db.rollback()
        # Un commit ulterior, în aceeași sesiune, nu trimite emailul anulat.
        db.commit()

    assert sent_emails == []
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT COUNT(*) FROM notification")) == 0


def test_email_waits_for_the_commit(user: Account, sent_emails: list) -> None:
    with SessionLocal() as db:
        notification_service.add_notification(db, user[0], "confirmation", "Text")
        db.flush()
        assert sent_emails == []
        db.commit()

    assert len(sent_emails) == 1


# Trimiterea în fundal și erorile.


def test_booking_does_not_wait_for_the_email(
    client: TestClient, user: Account, slot: int, sent_emails: list
) -> None:
    deferred = DeferredExecutor()
    previous = notification_email_service.use_executor(deferred)
    try:
        book(client, user[1], slot)
        # Rezervarea a răspuns, iar emailul încă așteaptă în fundal.
        assert sent_emails == []
        assert len(deferred.tasks) == 1
        deferred.run_all()
    finally:
        notification_email_service.use_executor(previous)

    assert summary(sent_emails) == [
        ("ana.email@student.usv.ro", subject("Rezervare confirmată"))
    ]


def test_failed_email_does_not_break_the_booking(
    client: TestClient,
    user: Account,
    slot: int,
    caplog: pytest.LogCaptureFixture,
) -> None:
    previous = email_service.use_sender(FailingSender())
    try:
        with caplog.at_level(logging.WARNING):
            book(client, user[1], slot)
    finally:
        email_service.use_sender(previous)

    assert notification_types(client, user[1]) == ["confirmare"]
    warnings = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert any("confirmation" in w and "nu a fost trimis" in w for w in warnings)
    assert all("ana.email" not in w for w in warnings)
