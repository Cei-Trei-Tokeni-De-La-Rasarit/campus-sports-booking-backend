"""Răspunsul pentru erorile neașteptate (KAN-135).

O eroare pe care codul nu o tratează ar ajunge la client ca text simplu, fără
antetele CORS și de securitate. Aici devine un răspuns 500 în formatul
obișnuit, `{"mesaj": "..."}`, iar detaliile rămân doar în logul serverului.
"""

import logging

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger(__name__)

UNEXPECTED_ERROR_MESSAGE = "A apărut o eroare neașteptată. Încearcă din nou."


class UnexpectedErrorMiddleware:
    """Middleware ASGI care transformă erorile netratate în răspunsuri 500.

    Trebuie să fie cel mai din interior: răspunsul trece apoi prin celelalte
    middleware-uri, care îi adaugă antetele CORS și de securitate.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        response_started = False

        async def send_and_remember(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, receive, send_and_remember)
        except Exception:
            # Dacă răspunsul a început deja (de exemplu, eroarea vine dintr-o
            # sarcină de fundal), nu mai putem trimite altul.
            if response_started:
                raise
            logger.exception(
                "Eroare neașteptată la %s %r", scope["method"], scope["path"]
            )
            response = JSONResponse(
                status_code=500, content={"mesaj": UNEXPECTED_ERROR_MESSAGE}
            )
            await response(scope, receive, send)
