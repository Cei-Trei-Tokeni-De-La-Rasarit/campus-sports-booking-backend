"""Poarta cu parola de acces din varianta publicată online (KAN-150).

Înainte de orice pagină sau cerere către API, vizitatorul trebuie să treacă
de pagina „/acces”, cu parola de acces dată de echipă. Parola corectă
primește un cookie semnat, valabil 7 zile; fără el:
- cererile către API (`/api/...`) primesc 401, fără date;
- orice altă adresă e trimisă la pagina de acces.

Pe server stă doar codul bcrypt al parolei (`ACCESS_PASSWORD_HASH`), nu
parola însăși. Schimbarea parolei invalidează toate cookie-urile date înainte.
"""

import base64
import hashlib
import html
import json
import logging
import threading
import time
from collections import deque
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from http.cookies import CookieError, SimpleCookie
from urllib.parse import parse_qs

import bcrypt
import jwt
from starlette.concurrency import run_in_threadpool
from starlette.types import ASGIApp, Receive, Scope, Send

logger = logging.getLogger(__name__)

ACCESS_PATH = "/acces"
HEALTH_PATH = "/sanatate"
API_PREFIX = "/api"
COOKIE_NAME = "campus-acces"
COOKIE_LIFETIME = timedelta(days=7)
# „aud” deosebește cookie-ul de token-urile utilizatorilor: unul nu poate
# fi folosit în locul celuilalt.
COOKIE_AUDIENCE = "acces-site"
ALGORITHM = "HS256"

# Limita de încercări greșite, pe adresa IP (ca la login, KAN-127).
MAX_FAILED_ATTEMPTS = 5
ATTEMPT_WINDOW_SECONDS = 15 * 60
# Câte adrese IP ține limitatorul în memorie, ca să nu crească la nesfârșit.
MAX_TRACKED_CLIENTS = 10_000
# Formularul are un singur câmp; un corp mai mare e respins.
MAX_BODY_BYTES = 1024
# bcrypt folosește doar primii 72 de bytes; o parolă mai lungă e respinsă.
MAX_PASSWORD_BYTES = 72

# Pagina de acces: un formular simplu, cu stilul în pagină.
ACCESS_PAGE_STYLE = """\
  body { margin: 0; min-height: 100vh; display: flex; align-items: center;
    justify-content: center; background: #f4f6fa; color: #16213a;
    font-family: system-ui, -apple-system, "Segoe UI", sans-serif; }
  main { width: min(360px, 90vw); padding: 32px; background: #fff;
    border: 1px solid #dbe1ea; border-radius: 12px; }
  h1 { margin: 0 0 8px; font-size: 22px; color: #1f3a68; }
  p { margin: 0 0 20px; font-size: 14px; color: #4b5565; }
  label { display: block; margin-bottom: 6px; font-size: 14px; }
  input { box-sizing: border-box; width: 100%; padding: 10px 12px;
    font-size: 15px; border: 1px solid #dbe1ea; border-radius: 8px; }
  button { width: 100%; margin-top: 16px; padding: 11px; font-size: 15px;
    color: #fff; background: #1f3a68; border: 0; border-radius: 8px;
    cursor: pointer; }
  .error { margin: 0 0 16px; padding: 10px 12px; color: #b42318;
    background: #fde2e1; border-radius: 8px; }
"""
# Doar acest stil are voie să se aplice (după amprenta lui), fără scripturi
# și fără resurse externe; formularul poate trimite doar către același site.
# Browserul calculează amprenta pe tot textul dintre <style> și </style>, deci
# în pagină stilul se pune lipit de etichete, exact ca aici.
ACCESS_PAGE_CSP = (
    "default-src 'none'; style-src 'sha256-"
    + base64.b64encode(hashlib.sha256(ACCESS_PAGE_STYLE.encode()).digest()).decode()
    + "'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
)

ACCESS_PAGE = """<!doctype html>
<html lang="ro">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<title>Acces - Campus Sports Booking</title>
<style>{style}</style>
</head>
<body>
<main>
<h1>Campus Sports Booking</h1>
<p>Aplicația e disponibilă doar pe bază de invitație. Introdu parola de acces
primită de la echipă.</p>
{error}
<form method="post" action="/acces">
<label for="parola">Parola de acces</label>
<input id="parola" name="parola" type="password" required
  autocomplete="current-password" autofocus>
<button type="submit">Intră</button>
</form>
</main>
</body>
</html>
"""

WRONG_PASSWORD = "Parola de acces nu este corectă."
TOO_MANY_ATTEMPTS = "Prea multe încercări greșite. Încearcă din nou peste 15 minute."
API_NO_ACCESS = "Accesul la site cere parola de acces."
FOREIGN_FORM = "Formularul trebuie trimis din pagina de acces."


def check_password_hash(value: str | None) -> str:
    """Verifică `ACCESS_PASSWORD_HASH`; fără un cod bcrypt valid, oprește serverul.

    Varianta online nu pornește fără poartă, ca să nu ajungă din greșeală
    deschisă tuturor.
    """
    if not value:
        raise RuntimeError(
            "Lipsește ACCESS_PASSWORD_HASH: varianta online nu pornește fără "
            "parola de acces (vezi README, „Varianta online”)."
        )
    try:
        bcrypt.checkpw(b"verificare", value.encode("utf-8"))
    except ValueError as error:
        raise RuntimeError(
            "ACCESS_PASSWORD_HASH nu este un cod bcrypt valid "
            "(vezi README, „Varianta online”)."
        ) from error
    return value


class AttemptLimiter:
    """Numără încercările greșite pe adresă IP, în ultimele 15 minute.

    Ține datele în memorie: la repornirea serverului se golesc, ceea ce e
    suficient pentru o singură instanță a aplicației.
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._failures: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def _recent(self, client: str, now: float) -> deque[float]:
        attempts = self._failures.get(client, deque())
        while attempts and now - attempts[0] >= ATTEMPT_WINDOW_SECONDS:
            attempts.popleft()
        return attempts

    def is_blocked(self, client: str) -> bool:
        """Adevărat după 5 încercări greșite în ultimele 15 minute."""
        with self._lock:
            return len(self._recent(client, self._clock())) >= MAX_FAILED_ATTEMPTS

    def record_failure(self, client: str) -> None:
        """Notează o parolă greșită de la această adresă."""
        with self._lock:
            now = self._clock()
            if (
                client not in self._failures
                and len(self._failures) >= MAX_TRACKED_CLIENTS
            ):
                # Prea multe adrese: le uităm pe cele mai vechi.
                del self._failures[next(iter(self._failures))]
            attempts = self._recent(client, now)
            attempts.append(now)
            self._failures[client] = attempts

    def reset(self, client: str) -> None:
        """După parola corectă, adresa o ia de la zero."""
        with self._lock:
            self._failures.pop(client, None)


class SiteAccessMiddleware:
    """Middleware ASGI: lasă să treacă doar cererile cu cookie-ul de acces."""

    def __init__(
        self,
        app: ASGIApp,
        password_hash: str,
        secret_key: str,
        limiter: AttemptLimiter | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
        trust_proxy: bool = False,
    ) -> None:
        self.app = app
        self.password_hash = check_password_hash(password_hash)
        self.secret_key = secret_key
        self.limiter = limiter or AttemptLimiter()
        self.clock = clock
        # Pe Render, serverul e în spatele unui proxy (vezi `client_address`).
        self.trust_proxy = trust_proxy
        # Amprenta parolei: se schimbă odată cu parola, deci cookie-urile
        # vechi nu mai sunt valabile.
        self.password_version = hashlib.sha256(
            password_hash.encode("utf-8")
        ).hexdigest()[:16]

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope["path"]
        if path == HEALTH_PATH:
            await self.app(scope, receive, send)
        elif path == ACCESS_PATH:
            await self.handle_access_page(scope, receive, send)
        elif self.has_access(scope):
            await self.app(scope, receive, send)
        elif path == API_PREFIX or path.startswith(API_PREFIX + "/"):
            await send_json(send, 401, API_NO_ACCESS)
        else:
            await send_redirect(send, ACCESS_PATH)

    # Cookie-ul de acces.

    def create_cookie_value(self) -> str:
        """Un token semnat, valabil 7 zile, legat de parola actuală."""
        now = self.clock()
        return jwt.encode(
            {
                "aud": COOKIE_AUDIENCE,
                "iat": now,
                "exp": now + COOKIE_LIFETIME,
                "v": self.password_version,
            },
            self.secret_key,
            algorithm=ALGORITHM,
        )

    def has_access(self, scope: Scope) -> bool:
        """Adevărat dacă cererea are un cookie de acces valid și neexpirat."""
        token = read_cookie(scope, COOKIE_NAME)
        if not token:
            return False
        try:
            claims = jwt.decode(
                token,
                self.secret_key,
                algorithms=[ALGORITHM],
                audience=COOKIE_AUDIENCE,
                options={"require": ["exp", "aud", "v"]},
            )
        except jwt.PyJWTError:
            return False
        return claims["v"] == self.password_version

    # Pagina de acces.

    async def handle_access_page(
        self, scope: Scope, receive: Receive, send: Send
    ) -> None:
        method = scope["method"]
        if method in ("GET", "HEAD"):
            if self.has_access(scope):
                await send_redirect(send, "/")
            else:
                await send_page(send, 200)
            return
        if method != "POST":
            await send_page(send, 405, extra_headers=[(b"allow", b"GET, POST")])
            return
        if not same_origin(scope):
            # Formularul trimis de pe alt site (CSRF): refuzat.
            await send_page(send, 403, FOREIGN_FORM)
            return

        client = client_address(scope, self.trust_proxy)
        if self.limiter.is_blocked(client):
            await send_page(
                send,
                429,
                TOO_MANY_ATTEMPTS,
                extra_headers=[(b"retry-after", str(ATTEMPT_WINDOW_SECONDS).encode())],
            )
            return

        body = await read_body(receive, MAX_BODY_BYTES)
        password = None if body is None else read_password(body)
        # bcrypt durează intenționat (~0,25 s): rulează pe alt fir, ca
        # serverul să răspundă între timp și altor cereri.
        correct = password is not None and await run_in_threadpool(
            self.is_correct, password
        )
        if not correct:
            self.limiter.record_failure(client)
            logger.warning("Parolă de acces greșită.")
            await send_page(send, 401, WRONG_PASSWORD)
            return

        self.limiter.reset(client)
        cookie = (
            f"{COOKIE_NAME}={self.create_cookie_value()}; Path=/; "
            f"Max-Age={int(COOKIE_LIFETIME.total_seconds())}; "
            "HttpOnly; Secure; SameSite=Strict"
        )
        await send_redirect(send, "/", extra_headers=[(b"set-cookie", cookie.encode())])

    def is_correct(self, password: str) -> bool:
        """Compară parola cu codul bcrypt (în timp constant)."""
        encoded = password.encode("utf-8")
        if not encoded or len(encoded) > MAX_PASSWORD_BYTES:
            return False
        return bcrypt.checkpw(encoded, self.password_hash.encode("utf-8"))


def client_address(scope: Scope, trust_proxy: bool = False) -> str:
    """Adresa IP a vizitatorului, pentru limita de încercări.

    În spatele proxy-ului (Render), adresa reală e ultima din
    `X-Forwarded-For`: proxy-ul o adaugă la final. Cele dinaintea ei le poate
    scrie oricine, deci nu se folosesc (altfel limita s-ar ocoli schimbându-le).
    """
    if trust_proxy:
        for header, value in scope.get("headers", []):
            if header == b"x-forwarded-for":
                last = value.decode("latin-1").rsplit(",", 1)[-1].strip()
                if last:
                    return last
    client = scope.get("client")
    return client[0] if client else "necunoscut"


def same_origin(scope: Scope) -> bool:
    """Adevărat dacă formularul vine chiar de pe acest site.

    Browserele trimit `Sec-Fetch-Site` (de unde vine cererea) și `Origin`
    (adresa paginii; „null” când site-ul cere `no-referrer`, ca aici). Un
    formular pus pe alt site are `cross-site` și adresa acelui site.
    """
    headers = dict(scope.get("headers", []))
    fetch_site = headers.get(b"sec-fetch-site")
    if fetch_site is not None and fetch_site not in (b"same-origin", b"none"):
        return False
    origin = headers.get(b"origin")
    if origin is None or origin == b"null":
        return True
    host = headers.get(b"host", b"").decode("latin-1")
    return origin.decode("latin-1").split("://", 1)[-1] == host


def read_cookie(scope: Scope, name: str) -> str | None:
    """Valoarea cookie-ului cu numele dat, din antetul Cookie."""
    for header, value in scope.get("headers", []):
        if header == b"cookie":
            cookies = SimpleCookie()
            try:
                cookies.load(value.decode("latin-1"))
            except CookieError:
                # Un antet stricat înseamnă „fără acces”.
                return None
            if name in cookies:
                return cookies[name].value
    return None


async def read_body(receive: Receive, limit: int) -> bytes | None:
    """Corpul cererii; None dacă depășește limita."""
    body = b""
    more = True
    while more:
        message = await receive()
        if message["type"] != "http.request":
            return None
        body += message.get("body", b"")
        if len(body) > limit:
            return None
        more = message.get("more_body", False)
    return body


def read_password(body: bytes) -> str | None:
    """Câmpul „parola” din formular; None dacă lipsește sau e ambiguu."""
    try:
        fields = parse_qs(body.decode("utf-8"), strict_parsing=True)
    except (UnicodeDecodeError, ValueError):
        return None
    values = fields.get("parola", [])
    if len(values) != 1:
        return None
    return values[0]


async def send_page(
    send: Send,
    status: int,
    error: str | None = None,
    extra_headers: list[tuple[bytes, bytes]] | None = None,
) -> None:
    """Trimite pagina de acces, eventual cu un mesaj de eroare."""
    error_html = (
        f'<p class="error" role="alert">{html.escape(error)}</p>' if error else ""
    )
    body = ACCESS_PAGE.format(style=ACCESS_PAGE_STYLE, error=error_html).encode("utf-8")
    headers = [
        (b"content-type", b"text/html; charset=utf-8"),
        (b"content-length", str(len(body)).encode()),
        (b"cache-control", b"no-store"),
        (b"content-security-policy", ACCESS_PAGE_CSP.encode()),
        *(extra_headers or []),
    ]
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})


async def send_json(send: Send, status: int, message: str) -> None:
    """Trimite o eroare în formatul API-ului: {"mesaj": "..."}."""
    body = json.dumps({"mesaj": message}, ensure_ascii=False).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
                (b"cache-control", b"no-store"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


async def send_redirect(
    send: Send, location: str, extra_headers: list[tuple[bytes, bytes]] | None = None
) -> None:
    """Trimite vizitatorul la adresa dată (303)."""
    await send(
        {
            "type": "http.response.start",
            "status": 303,
            "headers": [
                (b"location", location.encode()),
                (b"content-length", b"0"),
                (b"cache-control", b"no-store"),
                *(extra_headers or []),
            ],
        }
    )
    await send({"type": "http.response.body", "body": b""})
