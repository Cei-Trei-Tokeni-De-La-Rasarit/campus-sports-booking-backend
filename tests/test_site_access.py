"""Testele pentru varianta online și poarta cu parola de acces (KAN-150).

Site-ul se construiește ca pe server (`app.online.create_site`), cu un
frontend construit fals (un `index.html` și un fișier JavaScript) și cu o
parolă de acces doar pentru teste.
"""

import base64
import hashlib
import logging
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path

import bcrypt
import jwt
import pytest
from fastapi.testclient import TestClient

from app.core.security import SECRET_KEY, create_access_token
from app.online import SITE_CSP, create_site
from app.security_headers import API_CSP
from app.site_access import (
    ACCESS_PAGE_CSP,
    API_NO_ACCESS,
    COOKIE_AUDIENCE,
    COOKIE_NAME,
    FOREIGN_FORM,
    TOO_MANY_ATTEMPTS,
    WRONG_PASSWORD,
    AttemptLimiter,
    SiteAccessMiddleware,
    check_password_hash,
    client_address,
)

PASSWORD = "parola-de-acces-doar-pentru-teste"
INDEX_HTML = "<!doctype html><title>Campus</title><div id=root></div>"
APP_JS = "console.info('app');"


def make_hash(password: str) -> str:
    # 4 runde: suficient pentru teste și rapid.
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=4)).decode()


PASSWORD_HASH = make_hash(PASSWORD)


@pytest.fixture
def frontend_dist(tmp_path: Path) -> Path:
    """Un frontend construit, cu index.html și un fișier în assets/."""
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text(INDEX_HTML, encoding="utf-8")
    (tmp_path / "assets" / "app.js").write_text(APP_JS, encoding="utf-8")
    return tmp_path


class FakeClock:
    """Ceasul limitatorului, mutat de test."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def make_client(frontend_dist: Path, clock: FakeClock) -> Callable[..., TestClient]:
    """Clientul pentru site; prin HTTPS, ca browserul să trimită cookie-ul Secure."""

    def build(password_hash: str = PASSWORD_HASH) -> TestClient:
        site = create_site(
            password_hash, frontend_dist, limiter=AttemptLimiter(clock=clock)
        )
        return TestClient(site, base_url="https://testserver", follow_redirects=False)

    return build


@pytest.fixture
def site(make_client: Callable[..., TestClient]) -> TestClient:
    return make_client()


def enter(client: TestClient, password: str = PASSWORD):
    """Trimite formularul de pe pagina de acces."""
    return client.post("/acces", data={"parola": password})


@pytest.fixture
def inside(site: TestClient) -> TestClient:
    """Un vizitator care a trecut de pagina de acces."""
    assert enter(site).status_code == 303
    return site


def access_token(**claims: object) -> str:
    """Un cookie de acces făcut de mână, pentru cazurile-limită."""
    now = datetime.now(timezone.utc)
    payload = {
        "aud": COOKIE_AUDIENCE,
        "exp": now + timedelta(days=1),
        "v": SiteAccessMiddleware(None, PASSWORD_HASH, SECRET_KEY).password_version,
    } | claims
    return jwt.encode(
        {k: v for k, v in payload.items() if v is not None},
        SECRET_KEY,
        algorithm="HS256",
    )


def with_cookie(value: str) -> dict[str, str]:
    """Antetul Cookie cu valoarea dată pentru cookie-ul de acces."""
    return {"Cookie": f"{COOKIE_NAME}={value}"}


# Fără acces: nimic din aplicație nu se vede.


@pytest.mark.parametrize(
    "path", ["/", "/catalog", "/rezervari", "/assets/app.js", "/index.html"]
)
def test_pages_without_access_go_to_the_access_page(
    site: TestClient, path: str
) -> None:
    response = site.get(path)

    assert response.status_code == 303
    assert response.headers["location"] == "/acces"
    assert response.content == b""


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/facilitati"),
        ("GET", "/api/"),
        ("GET", "/api"),
        ("GET", "/api/docs"),
        ("GET", "/api/openapi.json"),
        ("POST", "/api/auth/autentificare"),
        ("DELETE", "/api/rezervari/1"),
    ],
)
def test_api_without_access_returns_401(
    site: TestClient, method: str, path: str
) -> None:
    response = site.request(method, path)

    assert response.status_code == 401
    assert response.json() == {"mesaj": API_NO_ACCESS}


def test_access_page_shows_only_the_password_form(site: TestClient) -> None:
    response = site.get("/acces")

    assert response.status_code == 200
    assert response.headers["content-type"] == "text/html; charset=utf-8"
    assert response.headers["content-security-policy"] == ACCESS_PAGE_CSP
    assert response.headers["cache-control"] == "no-store"
    assert '<form method="post" action="/acces">' in response.text
    assert 'name="parola" type="password"' in response.text
    assert "<script" not in response.text
    assert 'content="noindex, nofollow"' in response.text


def test_health_check_works_without_access(site: TestClient) -> None:
    response = site.get("/sanatate")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


# Parola de acces.


def test_correct_password_sets_a_safe_cookie(site: TestClient) -> None:
    response = enter(site)

    assert response.status_code == 303
    assert response.headers["location"] == "/"
    cookie = response.headers["set-cookie"]
    assert cookie.startswith(f"{COOKIE_NAME}=")
    for attribute in (
        "Path=/",
        "Max-Age=604800",
        "HttpOnly",
        "Secure",
        "SameSite=Strict",
    ):
        assert attribute in cookie
    assert PASSWORD not in cookie


def test_wrong_password_shows_a_general_message(site: TestClient) -> None:
    response = enter(site, "parola-gresita")

    assert response.status_code == 401
    assert WRONG_PASSWORD in response.text
    assert "set-cookie" not in response.headers
    assert site.get("/").status_code == 303


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"alt_camp=x",
        b"parola=",
        b"parola=a&parola=" + PASSWORD.encode(),
        b"parola=" + b"x" * 2000,
        b"\xff\xfe",
        b"parola=" + PASSWORD.encode() + b"x" * 80,
    ],
)
def test_invalid_form_is_refused_without_error(site: TestClient, body: bytes) -> None:
    response = site.post(
        "/acces",
        content=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )

    assert response.status_code == 401
    assert WRONG_PASSWORD in response.text


def test_other_methods_on_the_access_page_return_405(site: TestClient) -> None:
    response = site.put("/acces", data={"parola": PASSWORD})

    assert response.status_code == 405
    assert response.headers["allow"] == "GET, POST"


def test_wrong_password_is_not_written_to_the_log(
    site: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO):
        enter(site, "incercare-secreta")

    assert "Parolă de acces greșită." in caplog.text
    assert "incercare-secreta" not in caplog.text


# Limita de încercări.


def test_five_wrong_passwords_block_the_address(
    site: TestClient, clock: FakeClock
) -> None:
    for _ in range(5):
        assert enter(site, "gresita").status_code == 401

    response = enter(site)

    # Blocat chiar și cu parola corectă.
    assert response.status_code == 429
    assert response.headers["retry-after"] == "900"
    assert TOO_MANY_ATTEMPTS in response.text
    assert "set-cookie" not in response.headers

    clock.now += 15 * 60
    assert enter(site).status_code == 303


def test_four_wrong_passwords_do_not_block(site: TestClient) -> None:
    for _ in range(4):
        enter(site, "gresita")

    assert enter(site).status_code == 303


def test_correct_password_resets_the_count(site: TestClient) -> None:
    for _ in range(4):
        enter(site, "gresita")
    assert enter(site).status_code == 303
    site.cookies.clear()

    for _ in range(4):
        assert enter(site, "gresita").status_code == 401
    assert enter(site).status_code == 303


def test_old_failures_leave_the_window(clock: FakeClock) -> None:
    limiter = AttemptLimiter(clock=clock)
    for _ in range(4):
        limiter.record_failure("1.2.3.4")
    clock.now += 15 * 60 - 1
    limiter.record_failure("1.2.3.4")
    assert limiter.is_blocked("1.2.3.4")

    clock.now += 1
    assert not limiter.is_blocked("1.2.3.4")
    assert not limiter.is_blocked("5.6.7.8")


# Cu acces.


def test_with_access_the_site_and_the_api_work(inside: TestClient) -> None:
    assert inside.get("/").text == INDEX_HTML
    assert inside.get("/assets/app.js").text == APP_JS
    response = inside.get("/api/facilitati")
    assert response.status_code == 200
    assert response.json() == []


@pytest.mark.parametrize(
    "path", ["/catalog", "/rezervari", "/facilitati/3/calendar", "/acces-x"]
)
def test_react_pages_open_on_reload(inside: TestClient, path: str) -> None:
    response = inside.get(path)

    assert response.status_code == 200
    assert response.text == INDEX_HTML


def test_missing_file_stays_404(inside: TestClient) -> None:
    assert inside.get("/assets/lipsa.js").status_code == 404


@pytest.mark.parametrize(
    "path", ["/api/docs", "/api/redoc", "/api/openapi.json", "/docs"]
)
def test_api_documentation_is_off(inside: TestClient, path: str) -> None:
    response = inside.get(path)

    if path.startswith("/api"):
        assert response.status_code == 404
    else:
        # În afara API-ului, /docs e doar o pagină React.
        assert response.text == INDEX_HTML


def test_access_page_with_access_goes_home(inside: TestClient) -> None:
    response = inside.get("/acces")

    assert response.status_code == 303
    assert response.headers["location"] == "/"


def test_api_errors_keep_their_format(inside: TestClient) -> None:
    response = inside.get("/api/rezervari")

    assert response.status_code == 401
    assert response.json() == {"mesaj": "Lipsește token-ul de autentificare."}


# Cookie-uri care nu dau acces.


@pytest.mark.parametrize(
    "cookie",
    [
        "valoare-oarecare",
        access_token(exp=datetime.now(timezone.utc) - timedelta(seconds=1)),
        access_token(aud="alt-site"),
        access_token(aud=None),
        access_token(v="parola-veche"),
        access_token(v=None),
        jwt.encode(
            {"aud": COOKIE_AUDIENCE, "exp": 9999999999, "v": "x"},
            "alta-cheie-secreta-de-32-de-caractere!!",
            algorithm="HS256",
        ),
        # Token-ul unui utilizator nu ține loc de acces la site.
        create_access_token(1, "administrator"),
    ],
)
def test_invalid_cookies_give_no_access(site: TestClient, cookie: str) -> None:
    headers = with_cookie(cookie)

    assert site.get("/", headers=headers).status_code == 303
    assert site.get("/api/facilitati", headers=headers).status_code == 401


def test_valid_hand_made_cookie_gives_access(site: TestClient) -> None:
    response = site.get("/", headers=with_cookie(access_token()))

    assert response.status_code == 200


def test_access_cookie_is_not_a_user_token(inside: TestClient) -> None:
    cookie = inside.cookies[COOKIE_NAME]

    response = inside.get(
        "/api/utilizatori/eu", headers={"Authorization": f"Bearer {cookie}"}
    )

    assert response.status_code == 401


def test_changing_the_password_invalidates_old_cookies(
    inside: TestClient, make_client: Callable[..., TestClient]
) -> None:
    new_site = make_client(make_hash("parola-noua-de-acces"))
    old_cookie = with_cookie(inside.cookies[COOKIE_NAME])

    assert inside.get("/", headers=old_cookie).status_code == 200
    assert new_site.get("/", headers=old_cookie).status_code == 303


def test_cookie_is_not_sent_over_plain_http(
    frontend_dist: Path, inside: TestClient
) -> None:
    plain = TestClient(
        create_site(PASSWORD_HASH, frontend_dist),
        base_url="http://testserver",
        follow_redirects=False,
    )
    response = enter(plain)
    assert response.status_code == 303

    # Cookie-ul e Secure: prin HTTP simplu nu se trimite înapoi.
    assert plain.get("/").status_code == 303


# Antetele de securitate.


def test_react_pages_get_the_site_security_headers(inside: TestClient) -> None:
    headers = inside.get("/catalog").headers

    assert headers["content-security-policy"] == SITE_CSP
    assert headers["strict-transport-security"] == "max-age=31536000"
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["x-frame-options"] == "DENY"
    assert headers["referrer-policy"] == "no-referrer"


def test_api_keeps_its_strict_csp(inside: TestClient) -> None:
    headers = inside.get("/api/facilitati").headers

    assert headers["content-security-policy"] == API_CSP
    assert headers["strict-transport-security"] == "max-age=31536000"


@pytest.mark.parametrize("path", ["/", "/api/facilitati", "/acces"])
def test_gate_responses_have_security_headers(site: TestClient, path: str) -> None:
    headers = site.get(path).headers

    assert headers["x-frame-options"] == "DENY"
    assert headers["strict-transport-security"] == "max-age=31536000"
    assert "content-security-policy" in headers


# Pornirea fără configurare.


@pytest.mark.parametrize("value", [None, "", "nu-e-un-cod-bcrypt"])
def test_site_does_not_start_without_a_valid_password_hash(
    frontend_dist: Path, value: str | None
) -> None:
    with pytest.raises(RuntimeError, match="ACCESS_PASSWORD_HASH"):
        create_site(value, frontend_dist)


def test_check_password_hash_accepts_a_bcrypt_hash() -> None:
    assert check_password_hash(PASSWORD_HASH) == PASSWORD_HASH


def test_site_does_not_start_without_the_built_frontend(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="frontend-ul construit"):
        create_site(PASSWORD_HASH, tmp_path)


# Adresa vizitatorului în spatele proxy-ului (Render).


def scope_with(forwarded: str | None) -> dict:
    headers = [] if forwarded is None else [(b"x-forwarded-for", forwarded.encode())]
    return {"client": ("10.0.0.1", 1234), "headers": headers}


@pytest.mark.parametrize(
    ("forwarded", "expected"),
    [
        (None, "10.0.0.1"),
        ("203.0.113.7", "203.0.113.7"),
        # Adresele scrise de vizitator sunt înaintea celei puse de proxy.
        ("1.1.1.1, 2.2.2.2, 203.0.113.7", "203.0.113.7"),
        ("", "10.0.0.1"),
    ],
)
def test_behind_the_proxy_the_last_forwarded_address_counts(
    forwarded: str | None, expected: str
) -> None:
    assert client_address(scope_with(forwarded), trust_proxy=True) == expected


def test_without_the_proxy_forwarded_header_is_ignored() -> None:
    assert client_address(scope_with("203.0.113.7")) == "10.0.0.1"


def test_fake_forwarded_addresses_do_not_bypass_the_limit(
    frontend_dist: Path, clock: FakeClock
) -> None:
    site = TestClient(
        create_site(
            PASSWORD_HASH,
            frontend_dist,
            limiter=AttemptLimiter(clock=clock),
            trust_proxy=True,
        ),
        base_url="https://testserver",
        follow_redirects=False,
    )
    for number in range(5):
        response = site.post(
            "/acces",
            data={"parola": "gresita"},
            headers={"X-Forwarded-For": f"9.9.9.{number}, 203.0.113.7"},
        )
        assert response.status_code == 401

    response = site.post(
        "/acces",
        data={"parola": PASSWORD},
        headers={"X-Forwarded-For": "8.8.8.8, 203.0.113.7"},
    )

    assert response.status_code == 429


# Formularul de acces trimis de pe alt site și stilul paginii.


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "https://site-strain.example"},
        {"Origin": "https://testserver.example"},
        {"Sec-Fetch-Site": "cross-site"},
        {"Sec-Fetch-Site": "same-site", "Origin": "null"},
        {"Sec-Fetch-Site": "cross-site", "Origin": "https://testserver"},
    ],
)
def test_form_from_another_site_is_refused(
    site: TestClient, headers: dict[str, str]
) -> None:
    response = site.post("/acces", data={"parola": PASSWORD}, headers=headers)

    assert response.status_code == 403
    assert FOREIGN_FORM in response.text
    assert "set-cookie" not in response.headers


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Origin": "https://testserver"},
        # Cu Referrer-Policy: no-referrer, browserul trimite Origin: null.
        {"Sec-Fetch-Site": "same-origin", "Origin": "null"},
        {"Sec-Fetch-Site": "none"},
    ],
)
def test_form_from_the_same_site_is_accepted(
    site: TestClient, headers: dict[str, str]
) -> None:
    response = site.post("/acces", data={"parola": PASSWORD}, headers=headers)

    assert response.status_code == 303


def test_access_page_csp_allows_only_its_own_style(site: TestClient) -> None:
    page = site.get("/acces")
    # Exact textul dintre etichete, pe care browserul îl compară cu amprenta.
    style = page.text.split("<style>", 1)[1].split("</style>", 1)[0]
    digest = base64.b64encode(hashlib.sha256(style.encode()).digest()).decode()

    csp = page.headers["content-security-policy"]
    assert f"style-src 'sha256-{digest}'" in csp
    assert "unsafe-inline" not in csp
