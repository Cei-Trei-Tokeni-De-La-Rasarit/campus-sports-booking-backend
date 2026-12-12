"""Punctul de pornire al aplicației Campus Sports Booking."""

import logging
import os

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.database import engine
from app.error_middleware import UnexpectedErrorMiddleware
from app.routers import (
    auth,
    booking_router,
    facility_router,
    feedback_router,
    notification_router,
    user_router,
    waitlist_router,
)
from app.security_headers import SecurityHeadersMiddleware

# Importat la pornire, ca o configurație de email greșită (EMAIL_MODE=smtp fără
# datele contului) să oprească serverul imediat, nu abia la primul email.
from app.services import email_service  # noqa: F401
from app.validation_messages import describe_errors

# Mesajele de tip INFO din aplicație (de exemplu, emailurile din modul
# consolă) apar în terminalul serverului, lângă cele ale lui uvicorn.
logging.basicConfig(level=logging.INFO, format="%(levelname)s:     %(message)s")
logger = logging.getLogger(__name__)

# Adresele de la care frontend-ul are voie să trimită cereri (CORS),
# separate prin virgulă. Implicit, serverul de dezvoltare Vite.
CORS_ORIGINS = os.getenv("CORS_ORIGINS", "http://localhost:5173").split(",")


def create_api(docs_enabled: bool = True) -> FastAPI:
    """Construiește aplicația API.

    `docs_enabled=False` oprește /docs, /redoc și /openapi.json; așa rulează
    varianta publicată online (KAN-150), unde documentația nu e la vedere.
    """
    api = FastAPI(
        title="Campus Sports Booking API",
        version="0.1.0",
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
    )
    # Adăugat primul, deci cel mai din interior: și răspunsurile 500 primesc
    # antetele CORS și de securitate (KAN-135).
    api.add_middleware(UnexpectedErrorMiddleware)
    api.add_middleware(
        CORSMiddleware,
        allow_origins=[origin.strip() for origin in CORS_ORIGINS],
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        # Authorization: frontend-ul trimite token-ul JWT (Bearer) în acest header.
        allow_headers=["Content-Type", "Authorization"],
    )
    # Adăugat ultimul, deci cel mai din exterior: antetele de securitate ajung
    # pe toate răspunsurile, inclusiv pe cele de CORS și pe erori (KAN-126).
    api.add_middleware(SecurityHeadersMiddleware)
    for router in (
        facility_router.router,
        auth.router,
        auth.users_router,
        user_router.router,
        booking_router.router,
        notification_router.router,
        waitlist_router.router,
        feedback_router.router,
    ):
        api.include_router(router)
    api.add_exception_handler(StarletteHTTPException, handle_http_error)
    api.add_exception_handler(RequestValidationError, handle_validation_error)
    api.add_api_route("/", health_check, methods=["GET"])
    return api


def handle_http_error(_request: Request, error: StarletteHTTPException) -> JSONResponse:
    """Trimite erorile în formatul din specificație: {"mesaj": "..."}.

    Antetele erorii (de exemplu, `Retry-After` la 429) ajung și ele la client.
    """
    return JSONResponse(
        status_code=error.status_code,
        content={"mesaj": error.detail},
        headers=getattr(error, "headers", None),
    )


def handle_validation_error(
    _request: Request, error: RequestValidationError
) -> JSONResponse:
    """Datele greșite primesc 400, ca în specificația API, cu mesajul în română."""
    return JSONResponse(
        status_code=400, content={"mesaj": describe_errors(list(error.errors()))}
    )


def health_check() -> dict[str, str]:
    """Verifică dacă serverul rulează și se poate conecta la baza de date."""
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except SQLAlchemyError as error:
        logger.error("Conectarea la baza de date a eșuat: %s", error)
        raise HTTPException(
            status_code=503, detail="Baza de date nu este disponibilă."
        ) from error
    return {"status": "ok"}


# Aplicația folosită local și în teste, cu documentația pornită.
app = create_api()
