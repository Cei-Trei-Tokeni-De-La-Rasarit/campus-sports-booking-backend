-- ==========================================================================
-- Migrare KAN-148: feedback despre aplicație
-- ==========================================================================
-- Se rulează O SINGURĂ DATĂ pe o bază creată înainte de KAN-148 (de exemplu,
-- baza de dezvoltare de pe Neon), cu acordul echipei:
--
--     psql "<adresa bazei>" -f app/database/migrari/2026-12-feedback-aplicatie.sql
--
-- O bază nouă nu are nevoie de el: shemas.sql conține deja tabelul.
-- Tabelul e nou și gol, deci datele existente nu se schimbă.
-- ==========================================================================

BEGIN;

CREATE TABLE app_feedback (
    id          INT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id     INT       NOT NULL UNIQUE REFERENCES "user"(id) ON DELETE CASCADE,
    rating      INT       NOT NULL CHECK (rating BETWEEN 1 AND 5),
    comment     TEXT,
    created_at  TIMESTAMP NOT NULL DEFAULT NOW()
);

COMMIT;
