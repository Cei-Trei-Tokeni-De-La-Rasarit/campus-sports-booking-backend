"""Pornește varianta online pentru testul end-to-end al paginii de acces (KAN-150).

Folosește aceeași bază de test ca `e2e_server.py` (pe care o reîncarcă acela)
și un frontend construit de Playwright. Parola de acces e una doar pentru
teste, primită în `E2E_ACCESS_PASSWORD`; pe server ajunge doar codul ei bcrypt.

Rulare (o face singur `npm run test:e2e` din frontend):

    E2E_ACCESS_PASSWORD=... FRONTEND_DIST=... python scripts/e2e_online_server.py
"""

import os
import sys
from pathlib import Path

import bcrypt

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR / "scripts"))

from e2e_server import test_database_url  # noqa: E402

PORT = 8002


def main() -> None:
    """Pornește site-ul cu poarta pe portul 8002."""
    password = os.getenv("E2E_ACCESS_PASSWORD")
    if not password or not os.getenv("FRONTEND_DIST"):
        sys.exit("Lipsesc E2E_ACCESS_PASSWORD sau FRONTEND_DIST.")

    # Aplicația citește aceste variabile la import, deci le setăm înainte.
    os.environ["DATABASE_URL"] = test_database_url()
    os.environ["ACCESS_PASSWORD_HASH"] = bcrypt.hashpw(
        password.encode("utf-8"), bcrypt.gensalt(rounds=4)
    ).decode()
    sys.path.insert(0, str(BACKEND_DIR))
    import uvicorn

    uvicorn.run("app.online:create_site_from_environment", factory=True, port=PORT)


if __name__ == "__main__":
    main()
