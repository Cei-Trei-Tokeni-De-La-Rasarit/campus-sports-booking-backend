"""Transformă parola de acces în codul bcrypt pentru `ACCESS_PASSWORD_HASH` (KAN-150).

Parola se scrie de două ori, fără să apară pe ecran; scriptul afișează doar
codul bcrypt, care se pune în setările serviciului de găzduire. Parola nu se
salvează nicăieri.

Rulare, din folderul backend-ului:

    python scripts/hash_access_password.py
"""

import getpass
import sys

import bcrypt

MIN_LENGTH = 12
MAX_BYTES = 72


def main() -> None:
    """Cere parola de două ori și afișează codul bcrypt."""
    password = getpass.getpass("Parola de acces (nu apare pe ecran): ")
    if len(password) < MIN_LENGTH:
        sys.exit(f"Parola trebuie să aibă cel puțin {MIN_LENGTH} caractere.")
    if len(password.encode("utf-8")) > MAX_BYTES:
        sys.exit(f"Parola poate avea cel mult {MAX_BYTES} de bytes.")
    if getpass.getpass("Scrie parola din nou: ") != password:
        sys.exit("Parolele nu coincid.")
    print(bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode())


if __name__ == "__main__":
    main()
