"""Pregătește baza de date a variantei online (KAN-150).

1. Golește baza dată și o încarcă din `app/database/shemas.sql` și
   `app/database/seed.sql` (sălile, programul și conturile de demo).
2. Schimbă parola conturilor de demo cu una nouă, scrisă de tine: parola din
   `seed.sql` e publică (repository-ul e public), deci nu trebuie să meargă
   online.

Parola nu apare pe ecran și nu se salvează nicăieri; în bază ajunge doar
codul ei bcrypt. Adresa bazei se dă în variabila `ONLINE_DATABASE_URL`, nu în
`.env`, ca scriptul să nu atingă din greșeală baza echipei.

Rulare, din folderul backend-ului (PowerShell):

    $env:ONLINE_DATABASE_URL = "postgresql+psycopg://..."
    python scripts/setup_online_database.py --confirma <numele-bazei>
"""

import argparse
import getpass
import os
import sys
from pathlib import Path

import bcrypt
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

BACKEND_DIR = Path(__file__).resolve().parent.parent
DATABASE_DIR = BACKEND_DIR / "app" / "database"
MIN_LENGTH = 12
MAX_BYTES = 72


def read_arguments() -> str:
    """Numele bazei, scris de mână ca o confirmare că se poate goli."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--confirma",
        required=True,
        metavar="NUMELE_BAZEI",
        help="numele bazei din ONLINE_DATABASE_URL; baza va fi golită",
    )
    return parser.parse_args().confirma


def database_url(confirmed_name: str) -> str:
    """Adresa bazei; se oprește dacă lipsește sau dacă numele nu coincide."""
    url = os.getenv("ONLINE_DATABASE_URL")
    if not url:
        sys.exit("Lipsește variabila ONLINE_DATABASE_URL (vezi README).")
    name = make_url(url).database or ""
    if name != confirmed_name:
        sys.exit(
            "Numele din --confirma nu coincide cu baza din ONLINE_DATABASE_URL; "
            "nu am atins nimic."
        )
    if "test" in name:
        sys.exit("Aceasta pare baza de teste; varianta online are baza ei.")
    return url


def ask_demo_password() -> str:
    """Parola nouă a conturilor de demo, scrisă de două ori."""
    password = getpass.getpass("Parola nouă a conturilor de demo: ")
    if len(password) < MIN_LENGTH:
        sys.exit(f"Parola trebuie să aibă cel puțin {MIN_LENGTH} caractere.")
    if len(password.encode("utf-8")) > MAX_BYTES:
        sys.exit(f"Parola poate avea cel mult {MAX_BYTES} de bytes.")
    if getpass.getpass("Scrie parola din nou: ") != password:
        sys.exit("Parolele nu coincid.")
    return password


def main() -> None:
    """Reîncarcă baza și schimbă parola conturilor de demo, într-o tranzacție."""
    url = database_url(read_arguments())
    password_hash = bcrypt.hashpw(
        ask_demo_password().encode("utf-8"), bcrypt.gensalt()
    ).decode()

    # Totul într-o singură tranzacție: dacă un pas eșuează, baza rămâne cum era.
    with create_engine(url).begin() as connection:
        connection.exec_driver_sql("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
        for script in ("shemas.sql", "seed.sql"):
            connection.exec_driver_sql(
                (DATABASE_DIR / script).read_text(encoding="utf-8")
            )
        changed = connection.execute(
            text('UPDATE "user" SET password_hash = :hash'), {"hash": password_hash}
        ).rowcount
    print(f"Baza a fost încărcată; parola a fost schimbată pentru {changed} conturi.")


if __name__ == "__main__":
    main()
