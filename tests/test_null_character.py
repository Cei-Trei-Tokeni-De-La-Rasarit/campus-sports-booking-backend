"""Testele pentru caracterul nul din texte și pentru erorile neașteptate (KAN-135)."""

import importlib
import inspect
import logging
import pkgutil
from collections.abc import Callable

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy import text

from app import routers
from app.database import engine
from app.error_middleware import UNEXPECTED_ERROR_MESSAGE
from app.schemas.base import RequestModel
from app.services import facility_service, password_reset_service
from tests.test_security_headers import assert_security_headers

FRONTEND = "http://localhost:5173"
NOT_ALLOWED = "textul conține un caracter nepermis"
FACILITY = {
    "nume": "Sala 1",
    "sport": "Tenis",
    "locatie": "Corp A",
    "capacitate": 4,
    "program": "Luni-Vineri",
}
ACCOUNT = {
    "nume": "Andrei Popescu",
    "email": "andrei.popescu@student.usv.ro",
    "parola": "parola-sigura",
}


def assert_rejected(response, field: str) -> None:
    """Cererea primește 400, cu mesajul pentru câmpul dat."""
    assert response.status_code == 400
    assert response.json() == {"mesaj": f"Date invalide. {field}: {NOT_ALLOWED}"}


def count_rows(table: str) -> int:
    with engine.connect() as connection:
        return connection.execute(text(f'SELECT count(*) FROM "{table}"')).scalar_one()


# --- Caracterul nul ---


@pytest.mark.parametrize("field", ["cautare", "sport"])
@pytest.mark.parametrize("value", ["%00", "te%00nis", "tenis%00"])
def test_catalog_filter_with_null_character_returns_400(
    client: TestClient, field: str, value: str
) -> None:
    assert_rejected(client.get(f"/facilitati?{field}={value}"), field)


def test_user_search_with_null_character_returns_400(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    response = client.get("/utilizatori?cautare=%00", headers=admin_headers)

    assert_rejected(response, "cautare")


@pytest.mark.parametrize("field", ["nume", "email", "parola"])
def test_sign_up_with_null_character_returns_400(
    client: TestClient, field: str
) -> None:
    data = ACCOUNT | {field: "an\x00" + ACCOUNT[field]}

    assert_rejected(client.post("/auth/inregistrare", json=data), field)
    assert count_rows("user") == 0


@pytest.mark.parametrize("field", ["email", "parola"])
def test_login_with_null_character_returns_400(client: TestClient, field: str) -> None:
    data = {name: ACCOUNT[name] for name in ("email", "parola")}
    data[field] += "\x00"

    assert_rejected(client.post("/auth/autentificare", json=data), field)


@pytest.mark.parametrize("field", ["token", "parola_noua"])
def test_reset_with_null_character_returns_400(client: TestClient, field: str) -> None:
    data = {"token": "abc", "parola_noua": "parola-sigura"}
    data[field] += "\x00"

    assert_rejected(client.post("/auth/resetare-parola/confirmare", json=data), field)


@pytest.mark.parametrize("field", ["nume", "sport", "locatie", "program", "descriere"])
def test_facility_with_null_character_is_not_saved(
    client: TestClient, admin_headers: dict[str, str], field: str
) -> None:
    created = client.post("/facilitati", json=FACILITY, headers=admin_headers).json()
    data = FACILITY | {field: "a\x00b"}

    assert_rejected(client.post("/facilitati", json=data, headers=admin_headers), field)
    url = f"/facilitati/{created['id']}"
    assert_rejected(client.put(url, json=data, headers=admin_headers), field)
    assert client.get("/facilitati").json() == [created]


def test_regulation_with_null_character_returns_400(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    created = client.post("/facilitati", json=FACILITY, headers=admin_headers).json()
    url = f"/facilitati/{created['id']}/regulament"

    response = client.put(url, json={"text": "a\x00b"}, headers=admin_headers)

    assert_rejected(response, "text")
    assert client.get(url).status_code == 404


def test_line_breaks_and_diacritics_are_still_accepted(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    created = client.post("/facilitati", json=FACILITY, headers=admin_headers).json()
    rules = "1. Încălțăminte curată.\n2.\tFără mâncare."

    response = client.put(
        f"/facilitati/{created['id']}/regulament",
        json={"text": rules},
        headers=admin_headers,
    )

    assert response.status_code == 200
    assert response.json()["text"] == rules


def request_schemas() -> set[type[BaseModel]]:
    """Schemele Pydantic primite de endpoint-uri, în body sau în adresă."""
    found: set[type[BaseModel]] = set()
    for module_info in pkgutil.iter_modules(routers.__path__):
        module = importlib.import_module(f"app.routers.{module_info.name}")
        for _, router in inspect.getmembers(module):
            for route in getattr(router, "routes", []):
                if not isinstance(route, APIRoute):
                    continue
                signature = inspect.signature(route.endpoint)
                for parameter in signature.parameters.values():
                    # Annotated[Filtre, Query()] păstrează schema în __origin__.
                    schema = getattr(
                        parameter.annotation, "__origin__", parameter.annotation
                    )
                    if inspect.isclass(schema) and issubclass(schema, BaseModel):
                        found.add(schema)
    return found


def test_every_request_schema_rejects_the_null_character() -> None:
    # Prinde și schemele viitoare care ar uita să moștenească RequestModel.
    schemas = request_schemas()

    assert len(schemas) >= 12
    assert [s.__name__ for s in schemas if not issubclass(s, RequestModel)] == []


# --- Erorile neașteptate ---


@pytest.fixture
def broken_catalog(monkeypatch: pytest.MonkeyPatch) -> None:
    """Catalogul dă o eroare pe care codul nu o tratează."""

    def fail(*_args: object) -> None:
        raise RuntimeError("detaliu-intern-secret")

    monkeypatch.setattr(facility_service, "list_facilities", fail)


def test_unexpected_error_has_the_usual_format(
    client: TestClient, broken_catalog: None
) -> None:
    response = client.get("/facilitati")

    assert response.status_code == 500
    assert response.json() == {"mesaj": UNEXPECTED_ERROR_MESSAGE}
    assert "secret" not in response.text
    assert_security_headers(response)


def test_unexpected_error_can_be_read_by_the_frontend(
    client: TestClient, broken_catalog: None
) -> None:
    response = client.get("/facilitati", headers={"Origin": FRONTEND})

    assert response.headers["access-control-allow-origin"] == FRONTEND


def test_unexpected_error_is_logged_with_details(
    client: TestClient, broken_catalog: None, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.ERROR, logger="app.error_middleware"):
        client.get("/facilitati")

    assert "GET '/facilitati'" in caplog.text
    assert "detaliu-intern-secret" in caplog.text


def test_server_works_after_an_unexpected_error(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as patch:
        patch.setattr(facility_service, "list_facilities", lambda *_: 1 / 0)
        assert client.get("/facilitati").status_code == 500

    assert client.get("/facilitati").status_code == 200


def test_error_after_the_response_does_not_send_a_second_one(
    client: TestClient,
    log_in: Callable[..., tuple[int, dict[str, str]]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Emailul de resetare pleacă după răspuns, într-o sarcină de fundal. Eroarea
    # ei merge mai departe, la server, în loc să devină un al doilea răspuns.
    log_in("ana@student.usv.ro")
    monkeypatch.setattr(password_reset_service, "send_reset_email", lambda *_: 1 / 0)

    with pytest.raises(ZeroDivisionError):
        client.post("/auth/resetare-parola", json={"email": "ana@student.usv.ro"})
