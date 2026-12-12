"""Notificările trimise și pe email (KAN-65).

`add_notification` pune emailul într-o listă a sesiunii, dacă utilizatorul a
activat `notificari_email`. Lista pleacă abia după `commit`, în fundal, ca
rezervarea să nu aștepte serverul de email; la `rollback` se golește, deci
o operație eșuată nu trimite nimic.
"""

import logging
from collections.abc import Callable
from concurrent.futures import Executor, ThreadPoolExecutor

from sqlalchemy import event
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models.user import User
from app.services import email_service
from app.services.password_reset_service import FRONTEND_URL

logger = logging.getLogger(__name__)

# Cheia din `session.info` sub care stau emailurile care așteaptă commit-ul.
PENDING_KEY = "pending_notification_emails"

SUBJECTS = {
    "confirmation": "Rezervare confirmată",
    "cancellation": "Rezervare anulată",
    "reschedule": "Rezervare reprogramată",
    "maintenance": "Rezervare anulată din cauza mentenanței",
    "slot_released": "Un loc s-a eliberat",
    "offer_expired": "Oferta din lista de așteptare a expirat",
}
DEFAULT_SUBJECT = "Notificare nouă"

EMAIL_BODY = """Bună, {name},

{message}

Toate notificările tale: {link}

Primești acest email pentru că ai activat notificările pe email. Le poți
opri din pagina „Notificări”, debifând „Primește notificările și pe email”.

Campus Sports Booking
"""

# Cel mult două emailuri se trimit deodată, în fire separate de cerere.
_executor: Executor = ThreadPoolExecutor(
    max_workers=2, thread_name_prefix="notification-email"
)


def use_executor(executor: Executor) -> Executor:
    """Înlocuiește executorul (în teste); întoarce executorul vechi."""
    global _executor
    previous = _executor
    _executor = executor
    return previous


def subject_for(type_: str) -> str:
    """Subiectul emailului pentru tipul notificării."""
    return f"{SUBJECTS.get(type_, DEFAULT_SUBJECT)} · Campus Sports Booking"


def queue_email(db: Session, user_id: int, type_: str, message: str) -> None:
    """Pune emailul notificării în așteptare, doar cu preferința activă."""
    user = db.get(User, user_id)
    if user is None or not user.email_notifications:
        return
    body = EMAIL_BODY.format(
        name=user.name, message=message, link=f"{FRONTEND_URL}/notificari"
    )
    db.info.setdefault(PENDING_KEY, []).append(
        (user.email, subject_for(type_), body, type_)
    )


def send_one(to: str, subject: str, body: str, type_: str) -> None:
    """Trimite un email; o eroare se scrie în log, fără adresă."""
    try:
        email_service.send_email(to, subject, body)
    except Exception as error:
        # Rulează în fundal: eroarea nu are unde să ajungă, deci doar o
        # notăm. Notificarea din aplicație a fost deja salvată.
        logger.warning(
            "Emailul pentru notificarea de tip %s nu a fost trimis: %s",
            type_,
            type(error).__name__,
        )


def _send_pending(session: Session) -> None:
    """După commit: trimite în fundal emailurile adunate în sesiune."""
    pending: list[tuple[str, str, str, str]] = session.info.pop(PENDING_KEY, [])
    for email in pending:
        _executor.submit(send_one, *email)


def _drop_pending(session: Session) -> None:
    """După rollback: operația nu s-a salvat, deci nu pleacă niciun email."""
    session.info.pop(PENDING_KEY, None)


_LISTENERS: dict[str, Callable[[Session], None]] = {
    "after_commit": _send_pending,
    "after_rollback": _drop_pending,
}
for _name, _listener in _LISTENERS.items():
    event.listen(SessionLocal, _name, _listener)
