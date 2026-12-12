"""Testele pentru părerile despre aplicație (KAN-148): /feedback/aplicatie."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.database import engine
from app.schemas.feedback import MAX_COMMENT_LENGTH

URL = "/feedback/aplicatie"
MY_URL = "/feedback/aplicatie/mea"


def set_role(user_id: int, role: str) -> None:
    """Schimbă rolul utilizatorului direct în bază."""
    with engine.begin() as connection:
        connection.execute(
            text('UPDATE "user" SET role = :role WHERE id = :id'),
            {"role": role, "id": user_id},
        )


@pytest.fixture
def student(
    log_in: Callable[..., tuple[int, dict[str, str]]],
) -> tuple[int, dict[str, str]]:
    """Un student autentificat, fără nicio rezervare."""
    return log_in()


def test_student_without_bookings_can_send_feedback_and_gets_201(
    client: TestClient, student: tuple[int, dict[str, str]]
) -> None:
    _, headers = student

    response = client.post(
        URL,
        json={"nota": 5, "comentariu": "  Foarte ușor de folosit.  "},
        headers=headers,
    )

    assert response.status_code == 201
    body = response.json()
    assert body["nota"] == 5
    assert body["comentariu"] == "Foarte ușor de folosit."
    assert set(body) == {"id", "nota", "comentariu", "data"}


def test_feedback_without_comment_is_allowed(
    client: TestClient, student: tuple[int, dict[str, str]]
) -> None:
    _, headers = student

    response = client.post(URL, json={"nota": 3}, headers=headers)

    assert response.status_code == 201
    assert response.json()["comentariu"] is None


def test_second_feedback_replaces_the_first_and_returns_200(
    client: TestClient,
    student: tuple[int, dict[str, str]],
    admin_headers: dict[str, str],
) -> None:
    _, headers = student
    first = client.post(URL, json={"nota": 2, "comentariu": "Lent."}, headers=headers)

    second = client.post(URL, json={"nota": 4}, headers=headers)

    assert first.status_code == 201
    assert second.status_code == 200
    assert second.json()["id"] == first.json()["id"]
    assert second.json()["comentariu"] is None
    opinions = client.get(URL, headers=admin_headers).json()["pareri"]
    assert [opinion["nota"] for opinion in opinions] == [4]


def test_send_feedback_without_authentication_returns_401(
    client: TestClient,
) -> None:
    assert client.post(URL, json={"nota": 5}).status_code == 401


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"comentariu": "Fără notă."},
        {"nota": 0},
        {"nota": 6},
        {"nota": "5"},
        {"nota": 4.5},
        {"nota": True},
        {"nota": None},
        {"nota": 5, "comentariu": ""},
        {"nota": 5, "comentariu": "   "},
        {"nota": 5, "comentariu": 123},
        {"nota": 5, "comentariu": "a" * (MAX_COMMENT_LENGTH + 1)},
        {"nota": 5, "comentariu": "text\x00ascuns"},
    ],
)
def test_send_feedback_with_invalid_data_returns_400(
    client: TestClient,
    student: tuple[int, dict[str, str]],
    admin_headers: dict[str, str],
    payload: dict,
) -> None:
    _, headers = student

    response = client.post(URL, json=payload, headers=headers)

    assert response.status_code == 400
    assert "mesaj" in response.json()
    assert client.get(URL, headers=admin_headers).json()["pareri"] == []


def test_comment_at_max_length_is_accepted(
    client: TestClient, student: tuple[int, dict[str, str]]
) -> None:
    _, headers = student
    comment = "a" * MAX_COMMENT_LENGTH

    response = client.post(
        URL, json={"nota": 5, "comentariu": comment}, headers=headers
    )

    assert response.status_code == 201
    assert response.json()["comentariu"] == comment


def test_admin_sees_opinions_without_author_newest_first_with_average(
    client: TestClient,
    log_in: Callable[..., tuple[int, dict[str, str]]],
    admin_headers: dict[str, str],
) -> None:
    _, first = log_in("ana.popa@student.usv.ro")
    _, second = log_in("dan.ion@student.usv.ro")
    client.post(URL, json={"nota": 5, "comentariu": "Bună."}, headers=first)
    client.post(URL, json={"nota": 2, "comentariu": "Lentă."}, headers=second)

    response = client.get(URL, headers=admin_headers)

    assert response.status_code == 200
    body = response.json()
    assert body["nota_medie"] == 3.5
    assert [opinion["comentariu"] for opinion in body["pareri"]] == [
        "Lentă.",
        "Bună.",
    ]
    for opinion in body["pareri"]:
        assert set(opinion) == {"id", "nota", "comentariu", "data"}


def test_average_is_rounded_to_one_decimal(
    client: TestClient,
    log_in: Callable[..., tuple[int, dict[str, str]]],
    admin_headers: dict[str, str],
) -> None:
    for index, rating in enumerate([5, 4, 4]):
        _, headers = log_in(f"student{index}@student.usv.ro")
        client.post(URL, json={"nota": rating}, headers=headers)

    assert client.get(URL, headers=admin_headers).json()["nota_medie"] == 4.3


def test_admin_list_without_opinions_has_no_average(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    response = client.get(URL, headers=admin_headers)

    assert response.status_code == 200
    assert response.json() == {"nota_medie": None, "pareri": []}


@pytest.mark.parametrize("role", ["user", "manager"])
def test_client_and_manager_cannot_see_the_list(
    client: TestClient,
    student: tuple[int, dict[str, str]],
    role: str,
) -> None:
    user_id, headers = student
    set_role(user_id, role)

    assert client.get(URL, headers=headers).status_code == 403


def test_list_without_authentication_returns_401(client: TestClient) -> None:
    assert client.get(URL).status_code == 401


def test_manager_and_admin_can_also_send_feedback(
    client: TestClient,
    student: tuple[int, dict[str, str]],
    admin_headers: dict[str, str],
) -> None:
    user_id, headers = student
    set_role(user_id, "manager")

    assert client.post(URL, json={"nota": 4}, headers=headers).status_code == 201
    assert client.post(URL, json={"nota": 3}, headers=admin_headers).status_code == 201
    assert len(client.get(URL, headers=admin_headers).json()["pareri"]) == 2


def test_my_feedback_returns_own_opinion(
    client: TestClient,
    student: tuple[int, dict[str, str]],
    log_in: Callable[..., tuple[int, dict[str, str]]],
) -> None:
    _, headers = student
    _, other = log_in("alt.student@student.usv.ro")
    client.post(URL, json={"nota": 2, "comentariu": "A altcuiva."}, headers=other)
    sent = client.post(URL, json={"nota": 5, "comentariu": "A mea."}, headers=headers)

    response = client.get(MY_URL, headers=headers)

    assert response.status_code == 200
    assert response.json() == sent.json()


def test_my_feedback_without_opinion_returns_404(
    client: TestClient, student: tuple[int, dict[str, str]]
) -> None:
    _, headers = student

    response = client.get(MY_URL, headers=headers)

    assert response.status_code == 404
    assert response.json() == {"mesaj": "Nu ai trimis încă o părere despre aplicație."}


def test_my_feedback_without_authentication_returns_401(client: TestClient) -> None:
    assert client.get(MY_URL).status_code == 401


def test_feedback_date_is_utc(
    client: TestClient, student: tuple[int, dict[str, str]]
) -> None:
    _, headers = student
    created = client.post(URL, json={"nota": 4}, headers=headers).json()["data"]
    updated = client.post(URL, json={"nota": 5}, headers=headers).json()["data"]

    # Pe o bază locală cu ora României, now() ar da o diferență de 2 ore.
    now = datetime.now(UTC)
    for value in (created, updated):
        assert abs(datetime.fromisoformat(value) - now) < timedelta(minutes=2)


def test_deleting_the_user_deletes_the_opinion(
    client: TestClient,
    student: tuple[int, dict[str, str]],
    admin_headers: dict[str, str],
) -> None:
    user_id, headers = student
    client.post(URL, json={"nota": 4}, headers=headers)

    with engine.begin() as connection:
        connection.execute(text('DELETE FROM "user" WHERE id = :id'), {"id": user_id})

    assert client.get(URL, headers=admin_headers).json()["pareri"] == []
