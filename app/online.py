"""Varianta publicată online (KAN-150): site-ul și API-ul într-un singur serviciu.

- `/api/...`: API-ul, ca local, dar fără documentație (/docs, /redoc);
- `/acces`: pagina cu parola de acces (poarta din `site_access.py`);
- `/sanatate`: verificarea serviciului, pentru găzduire (fără date);
- orice altă adresă: frontend-ul construit (`npm run build`), cu rutele React.

Rulare (pe server, cu variabilele din README, „Varianta online”):

    uvicorn app.online:create_site_from_environment --factory
"""

import os
from pathlib import Path

from fastapi import HTTPException
from starlette.applications import Starlette
from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.security import SECRET_KEY
from app.main import create_api, health_check
from app.security_headers import COMMON_HEADERS
from app.site_access import SiteAccessMiddleware

BACKEND_DIR = Path(__file__).resolve().parent.parent
# Folderul cu frontend-ul construit; implicit, cel pus de Dockerfile.
DEFAULT_FRONTEND_DIST = BACKEND_DIR / "frontend-dist"

# CSP-ul pentru paginile React: doar resurse de pe același site.
SITE_CSP = (
    "default-src 'self'; img-src 'self' data:; object-src 'none'; "
    "base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
)
# HTTPS obligatoriu pentru browser, un an (site-ul e servit doar prin HTTPS).
HSTS = "max-age=31536000"


class SinglePageApp(StaticFiles):
    """Fișierele frontend-ului; o adresă fără fișier primește `index.html`.

    Așa, o pagină React (de exemplu /rezervari) se deschide și la reîncărcare.
    Un fișier lipsă (cu extensie, de exemplu /assets/x.js) rămâne 404.
    """

    async def get_response(self, path: str, scope: Scope) -> Response:
        try:
            return await super().get_response(path, scope)
        except StarletteHTTPException as error:
            last_part = path.rsplit("/", 1)[-1]
            if error.status_code != 404 or "." in last_part:
                raise
            return await super().get_response("index.html", scope)


class SiteHeadersMiddleware:
    """Antetele de securitate pentru tot site-ul.

    API-ul își pune singur CSP-ul strict (KAN-126), iar pagina de acces pe al
    ei; restul (paginile React) primesc `SITE_CSP`.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in COMMON_HEADERS.items():
                    headers[name] = value
                headers["Strict-Transport-Security"] = HSTS
                if "content-security-policy" not in headers:
                    headers["Content-Security-Policy"] = SITE_CSP
            await send(message)

        await self.app(scope, receive, send_with_headers)


def health(_request: Request) -> JSONResponse:
    """Serviciul merge și se poate conecta la baza de date."""
    try:
        return JSONResponse(health_check())
    except HTTPException as error:
        return JSONResponse({"mesaj": error.detail}, status_code=error.status_code)


def create_site(
    password_hash: str | None, frontend_dist: Path, **access_options: object
) -> ASGIApp:
    """Construiește site-ul: poarta, API-ul fără documentație și frontend-ul."""
    if not (frontend_dist / "index.html").is_file():
        raise RuntimeError(
            f"Lipsește frontend-ul construit în {frontend_dist} "
            "(vezi README, „Varianta online”)."
        )
    site = Starlette(
        routes=[
            Route("/sanatate", health),
            Mount("/api", app=create_api(docs_enabled=False)),
            Mount("/", app=SinglePageApp(directory=frontend_dist, html=True)),
        ]
    )
    gated = SiteAccessMiddleware(site, password_hash, SECRET_KEY, **access_options)
    return SiteHeadersMiddleware(gated)


def create_site_from_environment() -> ASGIApp:
    """Site-ul cu setările din variabilele serverului (pentru `--factory`).

    Construit doar la pornirea serverului: importul din teste nu are nevoie
    de variabilele variantei online.
    """
    return create_site(
        os.getenv("ACCESS_PASSWORD_HASH"),
        Path(os.getenv("FRONTEND_DIST") or DEFAULT_FRONTEND_DIST),
        # TRUST_PROXY=true doar în spatele unui proxy care adaugă adresa
        # vizitatorului în X-Forwarded-For (Render, setat în render.yaml).
        trust_proxy=os.getenv("TRUST_PROXY", "").lower() == "true",
    )
