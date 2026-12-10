"""Testele pentru feedback: trimiterea recenziei și recenziile unei facilități."""

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.database import engine
from app.schemas.feedback import MAX_COMMENT_LENGTH

FACILITY = {
    "nume": "Teren sintetic 1",
    "sport": "Fotbal",
    "locatie": "Complexul sportiv",
    "capacitate": 10,
}
PAST_DAY = (date.today() - timedelta(days=3)).isoformat()
FUTURE_DAY = (date.today() + timedelta(days=3)).isoformat()


def create_facility(client: TestClient, admin_headers: dict[str, str]) -> int:
    """Adaugă o facilitate prin API și întoarce id-ul ei."""
    response = client.post("/facilitati", json=FACILITY, headers=admin_headers)
    assert response.status_code == 201
    return response.json()["id"]


def add_booking(user_id: int, slot_id: int, status: str = "confirmed") -> None:
    """Scrie rezervarea direct în bază (API-ul nu rezervă intervale trecute)."""
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO booking (user_id, slot_id, status) "
                "VALUES (:user_id, :slot_id, :status)"
            ),
            {"user_id": user_id, "slot_id": slot_id, "status": status},
        )


@pytest.fixture
def student_with_finished_booking(
    client: TestClient,
    admin_headers: dict[str, str],
    log_in: Callable[..., tuple[int, dict[str, str]]],
    add_time_slot: Callable[..., int],
) -> tuple[int, dict[str, str], int]:
    """Un student cu o rezervare încheiată; întoarce id, header și facilitatea."""
    facility_id = create_facility(client, admin_headers)
    user_id, headers = log_in()
    slot_id = add_time_slot(facility_id, slot_date=PAST_DAY, status="booked")
    add_booking(user_id, slot_id)
    return user_id, headers, facility_id


def test_create_feedback_after_finished_booking_returns_201(
    client: TestClient, student_with_finished_booking: tuple[int, dict, int]
) -> None:
    user_id, headers, facility_id = student_with_finished_booking

    response = client.post(
        "/feedback",
        json={"facilitate_id": facility_id, "nota": 5, "comentariu": "  Curat.  "},
        headers=headers,
    )

    assert response.status_code == 201
    body = response.json()
    assert body["utilizator_id"] == user_id
    assert body["facilitate_id"] == facility_id
    assert body["nota"] == 5
    assert body["comentariu"] == "Curat."
    assert body["raspuns_manager"] is None
    assert body["data"]


def test_create_feedback_without_comment_is_allowed(
    client: TestClient, student_with_finished_booking: tuple[int, dict, int]
) -> None:
    _, headers, facility_id = student_with_finished_booking

    response = client.post(
        "/feedback", json={"facilitate_id": facility_id, "nota": 3}, headers=headers
    )

    assert response.status_code == 201
    assert response.json()["comentariu"] is None


def test_create_feedback_without_authentication_returns_401(
    client: TestClient, student_with_finished_booking: tuple[int, dict, int]
) -> None:
    _, _, facility_id = student_with_finished_booking

    response = client.post("/feedback", json={"facilitate_id": facility_id, "nota": 5})

    assert response.status_code == 401


def test_create_feedback_without_any_booking_returns_400(
    client: TestClient,
    admin_headers: dict[str, str],
    log_in: Callable[..., tuple[int, dict[str, str]]],
) -> None:
    facility_id = create_facility(client, admin_headers)
    _, headers = log_in()

    response = client.post(
        "/feedback", json={"facilitate_id": facility_id, "nota": 4}, headers=headers
    )

    assert response.status_code == 400
    assert "rezervare finalizată" in response.json()["mesaj"]


def test_create_feedback_with_only_future_booking_returns_400(
    client: TestClient,
    admin_headers: dict[str, str],
    log_in: Callable[..., tuple[int, dict[str, str]]],
    add_time_slot: Callable[..., int],
) -> None:
    facility_id = create_facility(client, admin_headers)
    user_id, headers = log_in()
    add_booking(user_id, add_time_slot(facility_id, slot_date=FUTURE_DAY))

    response = client.post(
        "/feedback", json={"facilitate_id": facility_id, "nota": 4}, headers=headers
    )

    assert response.status_code == 400


def test_create_feedback_with_cancelled_past_booking_returns_400(
    client: TestClient,
    admin_headers: dict[str, str],
    log_in: Callable[..., tuple[int, dict[str, str]]],
    add_time_slot: Callable[..., int],
) -> None:
    facility_id = create_facility(client, admin_headers)
    user_id, headers = log_in()
    add_booking(user_id, add_time_slot(facility_id, slot_date=PAST_DAY), "cancelled")

    response = client.post(
        "/feedback", json={"facilitate_id": facility_id, "nota": 4}, headers=headers
    )

    assert response.status_code == 400


def test_create_feedback_with_booking_at_other_facility_returns_400(
    client: TestClient,
    admin_headers: dict[str, str],
    student_with_finished_booking: tuple[int, dict, int],
) -> None:
    _, headers, _ = student_with_finished_booking
    other_facility_id = create_facility(client, admin_headers)

    response = client.post(
        "/feedback",
        json={"facilitate_id": other_facility_id, "nota": 4},
        headers=headers,
    )

    assert response.status_code == 400


def test_create_feedback_for_missing_facility_returns_404(
    client: TestClient, student_with_finished_booking: tuple[int, dict, int]
) -> None:
    _, headers, _ = student_with_finished_booking

    response = client.post(
        "/feedback", json={"facilitate_id": 9999, "nota": 4}, headers=headers
    )

    assert response.status_code == 404


@pytest.mark.parametrize(
    "payload",
    [
        {"nota": 5},
        {"facilitate_id": 1},
        {"facilitate_id": 1, "nota": 0},
        {"facilitate_id": 1, "nota": 6},
        {"facilitate_id": 1, "nota": "5"},
        {"facilitate_id": 1, "nota": 4.5},
        {"facilitate_id": 1, "nota": True},
        {"facilitate_id": "1", "nota": 5},
        {"facilitate_id": 0, "nota": 5},
        {"facilitate_id": 1, "nota": 5, "comentariu": "   "},
        {"facilitate_id": 1, "nota": 5, "comentariu": "a" * (MAX_COMMENT_LENGTH + 1)},
    ],
)
def test_create_feedback_with_invalid_data_returns_400(
    client: TestClient,
    student_with_finished_booking: tuple[int, dict, int],
    payload: dict,
) -> None:
    _, headers, _ = student_with_finished_booking

    response = client.post("/feedback", json=payload, headers=headers)

    assert response.status_code == 400


def test_comment_at_max_length_is_accepted(
    client: TestClient, student_with_finished_booking: tuple[int, dict, int]
) -> None:
    _, headers, facility_id = student_with_finished_booking
    comment = "a" * MAX_COMMENT_LENGTH

    response = client.post(
        "/feedback",
        json={"facilitate_id": facility_id, "nota": 2, "comentariu": comment},
        headers=headers,
    )

    assert response.status_code == 201
    assert response.json()["comentariu"] == comment


def test_get_facility_feedback_is_public_with_average(
    client: TestClient,
    log_in: Callable[..., tuple[int, dict[str, str]]],
    add_time_slot: Callable[..., int],
    student_with_finished_booking: tuple[int, dict, int],
) -> None:
    _, first_headers, facility_id = student_with_finished_booking
    headers = [first_headers]
    for index in (2, 3):
        user_id, other_headers = log_in(f"student.{index}@student.usv.ro")
        add_booking(
            user_id,
            add_time_slot(
                facility_id,
                slot_date=PAST_DAY,
                start_time=f"1{index}:00",
                end_time=f"1{index}:30",
            ),
        )
        headers.append(other_headers)
    for rating, user_headers in zip((5, 4, 4), headers, strict=True):
        client.post(
            "/feedback",
            json={"facilitate_id": facility_id, "nota": rating},
            headers=user_headers,
        )

    response = client.get(f"/facilitati/{facility_id}/feedback")

    assert response.status_code == 200
    body = response.json()
    assert body["nota_medie"] == 4.3
    assert [review["nota"] for review in body["recenzii"]] == [4, 4, 5]


def test_second_feedback_replaces_the_first_and_returns_200(
    client: TestClient, student_with_finished_booking: tuple[int, dict, int]
) -> None:
    _, headers, facility_id = student_with_finished_booking
    first = client.post(
        "/feedback",
        json={"facilitate_id": facility_id, "nota": 1, "comentariu": "Murdar."},
        headers=headers,
    )

    second = client.post(
        "/feedback", json={"facilitate_id": facility_id, "nota": 4}, headers=headers
    )

    assert first.status_code == 201
    assert second.status_code == 200
    assert second.json()["id"] == first.json()["id"]
    assert second.json()["nota"] == 4
    assert second.json()["comentariu"] is None
    body = client.get(f"/facilitati/{facility_id}/feedback").json()
    assert len(body["recenzii"]) == 1
    assert body["nota_medie"] == 4.0


def test_several_finished_bookings_still_give_one_review(
    client: TestClient,
    add_time_slot: Callable[..., int],
    student_with_finished_booking: tuple[int, dict, int],
) -> None:
    user_id, headers, facility_id = student_with_finished_booking
    for hour in ("12", "14"):
        slot_id = add_time_slot(
            facility_id,
            slot_date=PAST_DAY,
            start_time=f"{hour}:00",
            end_time=f"{hour}:30",
            status="booked",
        )
        add_booking(user_id, slot_id)

    for rating in (5, 5, 5):
        client.post(
            "/feedback",
            json={"facilitate_id": facility_id, "nota": rating},
            headers=headers,
        )

    assert (
        len(client.get(f"/facilitati/{facility_id}/feedback").json()["recenzii"]) == 1
    )


def test_my_feedback_lists_only_own_reviews(
    client: TestClient,
    log_in: Callable[..., tuple[int, dict[str, str]]],
    add_time_slot: Callable[..., int],
    student_with_finished_booking: tuple[int, dict, int],
) -> None:
    user_id, headers, facility_id = student_with_finished_booking
    client.post(
        "/feedback", json={"facilitate_id": facility_id, "nota": 3}, headers=headers
    )
    other_id, other_headers = log_in("alt.student@student.usv.ro")
    add_booking(
        other_id,
        add_time_slot(
            facility_id, slot_date=PAST_DAY, start_time="15:00", end_time="15:30"
        ),
    )
    client.post(
        "/feedback",
        json={"facilitate_id": facility_id, "nota": 5},
        headers=other_headers,
    )

    response = client.get("/feedback/mele", headers=headers)

    assert response.status_code == 200
    assert [(r["utilizator_id"], r["nota"]) for r in response.json()] == [(user_id, 3)]


def test_my_feedback_without_authentication_returns_401(client: TestClient) -> None:
    assert client.get("/feedback/mele").status_code == 401


def test_public_feedback_does_not_show_the_author(
    client: TestClient, student_with_finished_booking: tuple[int, dict, int]
) -> None:
    _, headers, facility_id = student_with_finished_booking
    client.post(
        "/feedback", json={"facilitate_id": facility_id, "nota": 3}, headers=headers
    )

    review = client.get(f"/facilitati/{facility_id}/feedback").json()["recenzii"][0]

    assert "utilizator_id" not in review
    assert review["nota"] == 3


def test_feedback_date_is_utc(
    client: TestClient, student_with_finished_booking: tuple[int, dict, int]
) -> None:
    _, headers, facility_id = student_with_finished_booking
    created = client.post(
        "/feedback", json={"facilitate_id": facility_id, "nota": 4}, headers=headers
    ).json()["data"]
    updated = client.post(
        "/feedback", json={"facilitate_id": facility_id, "nota": 5}, headers=headers
    ).json()["data"]

    # Pe o bază locală cu ora României, now() ar da o diferență de 2 ore.
    now = datetime.now(UTC)
    for value in (created, updated):
        assert abs(datetime.fromisoformat(value) - now) < timedelta(minutes=2)


def test_get_feedback_for_facility_without_reviews(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    facility_id = create_facility(client, admin_headers)

    response = client.get(f"/facilitati/{facility_id}/feedback")

    assert response.status_code == 200
    assert response.json() == {"nota_medie": None, "recenzii": []}


def test_get_feedback_for_missing_facility_returns_404(client: TestClient) -> None:
    response = client.get("/facilitati/9999/feedback")

    assert response.status_code == 404


# Răspunsul managerului (KAN-67)


def make_manager(
    log_in: Callable[..., tuple[int, dict[str, str]]], facility_ids: list[int]
) -> dict[str, str]:
    """Creează un manager cu facilitățile date și întoarce header-ul lui."""
    manager_id, headers = log_in("manager.feedback@usv.ro")
    with engine.begin() as connection:
        connection.execute(
            text("UPDATE \"user\" SET role = 'manager' WHERE id = :id"),
            {"id": manager_id},
        )
        for facility_id in facility_ids:
            connection.execute(
                text(
                    "INSERT INTO facility_manager (manager_id, facility_id) "
                    "VALUES (:manager_id, :facility_id)"
                ),
                {"manager_id": manager_id, "facility_id": facility_id},
            )
    return headers


@pytest.fixture
def feedback_id(
    client: TestClient, student_with_finished_booking: tuple[int, dict, int]
) -> int:
    """O recenzie trimisă de student; întoarce id-ul ei."""
    _, headers, facility_id = student_with_finished_booking
    response = client.post(
        "/feedback",
        json={"facilitate_id": facility_id, "nota": 2, "comentariu": "Becuri arse."},
        headers=headers,
    )
    assert response.status_code == 201
    return response.json()["id"]


def test_assigned_manager_can_reply(
    client: TestClient,
    log_in: Callable[..., tuple[int, dict[str, str]]],
    student_with_finished_booking: tuple[int, dict, int],
    feedback_id: int,
) -> None:
    _, _, facility_id = student_with_finished_booking
    headers = make_manager(log_in, [facility_id])

    response = client.put(
        f"/feedback/{feedback_id}/raspuns",
        json={"raspuns_manager": "  Mulțumim! Becurile au fost înlocuite.  "},
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["raspuns_manager"] == (
        "Mulțumim! Becurile au fost înlocuite."
    )
    reviews = client.get(f"/facilitati/{facility_id}/feedback").json()["recenzii"]
    assert reviews[0]["raspuns_manager"] == "Mulțumim! Becurile au fost înlocuite."


def test_reply_can_be_replaced(
    client: TestClient,
    log_in: Callable[..., tuple[int, dict[str, str]]],
    student_with_finished_booking: tuple[int, dict, int],
    feedback_id: int,
) -> None:
    _, _, facility_id = student_with_finished_booking
    headers = make_manager(log_in, [facility_id])
    url = f"/feedback/{feedback_id}/raspuns"
    client.put(url, json={"raspuns_manager": "Primul."}, headers=headers)

    response = client.put(url, json={"raspuns_manager": "Al doilea."}, headers=headers)

    assert response.json()["raspuns_manager"] == "Al doilea."


def test_admin_can_reply_to_any_feedback(
    client: TestClient, admin_headers: dict[str, str], feedback_id: int
) -> None:
    response = client.put(
        f"/feedback/{feedback_id}/raspuns",
        json={"raspuns_manager": "Am notat."},
        headers=admin_headers,
    )

    assert response.status_code == 200


def test_manager_of_other_facility_gets_403(
    client: TestClient,
    admin_headers: dict[str, str],
    log_in: Callable[..., tuple[int, dict[str, str]]],
    feedback_id: int,
) -> None:
    headers = make_manager(log_in, [create_facility(client, admin_headers)])

    response = client.put(
        f"/feedback/{feedback_id}/raspuns",
        json={"raspuns_manager": "Nu e sala mea."},
        headers=headers,
    )

    assert response.status_code == 403


def test_student_cannot_reply(
    client: TestClient,
    student_with_finished_booking: tuple[int, dict, int],
    feedback_id: int,
) -> None:
    _, headers, _ = student_with_finished_booking

    response = client.put(
        f"/feedback/{feedback_id}/raspuns",
        json={"raspuns_manager": "Îmi răspund singur."},
        headers=headers,
    )

    assert response.status_code == 403


def test_reply_without_authentication_returns_401(
    client: TestClient, feedback_id: int
) -> None:
    response = client.put(
        f"/feedback/{feedback_id}/raspuns", json={"raspuns_manager": "Salut."}
    )

    assert response.status_code == 401


def test_reply_to_missing_feedback_returns_404(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    response = client.put(
        "/feedback/9999/raspuns",
        json={"raspuns_manager": "Salut."},
        headers=admin_headers,
    )

    assert response.status_code == 404


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"raspuns_manager": ""},
        {"raspuns_manager": "   "},
        {"raspuns_manager": 5},
        {"raspuns_manager": "a" * (MAX_COMMENT_LENGTH + 1)},
    ],
)
def test_reply_with_invalid_data_returns_400(
    client: TestClient, admin_headers: dict[str, str], feedback_id: int, payload: dict
) -> None:
    response = client.put(
        f"/feedback/{feedback_id}/raspuns", json=payload, headers=admin_headers
    )

    assert response.status_code == 400


def test_manager_reply_stays_when_student_edits_review(
    client: TestClient,
    log_in: Callable[..., tuple[int, dict[str, str]]],
    student_with_finished_booking: tuple[int, dict, int],
    feedback_id: int,
) -> None:
    _, student_headers, facility_id = student_with_finished_booking
    manager_headers = make_manager(log_in, [facility_id])
    client.put(
        f"/feedback/{feedback_id}/raspuns",
        json={"raspuns_manager": "Am schimbat becurile."},
        headers=manager_headers,
    )

    response = client.post(
        "/feedback",
        json={"facilitate_id": facility_id, "nota": 5},
        headers=student_headers,
    )

    assert response.status_code == 200
    assert response.json()["id"] == feedback_id
    assert response.json()["raspuns_manager"] == "Am schimbat becurile."
