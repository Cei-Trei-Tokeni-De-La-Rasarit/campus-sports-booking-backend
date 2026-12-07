-- ==========================================================================
-- Migrare KAN-69: mentenanța ține și ora, nu doar ziua
-- ==========================================================================
-- Se rulează O SINGURĂ DATĂ pe o bază creată înainte de KAN-69 (de exemplu,
-- baza de dezvoltare de pe Neon), cu acordul echipei:
--
--     psql "<adresa bazei>" -f app/database/migrari/2026-12-mentenanta-pe-ore.sql
--
-- O bază nouă nu are nevoie de el: shemas.sql conține deja aceste schimbări.
-- Totul rulează într-o tranzacție: dacă un pas dă eroare, nu se schimbă nimic.
-- ==========================================================================

BEGIN;

ALTER TABLE maintenance DROP CONSTRAINT maintenance_check;
ALTER TABLE maintenance RENAME COLUMN start_date TO starts_at;
ALTER TABLE maintenance RENAME COLUMN end_date TO ends_at;

-- Ultima zi era inclusă, deci mentenanța veche se termină la miezul nopții
-- care urmează: 10.12 – 10.12 devine 10.12 00:00 – 11.12 00:00.
ALTER TABLE maintenance
    ALTER COLUMN starts_at TYPE TIMESTAMP USING starts_at::timestamp,
    ALTER COLUMN ends_at TYPE TIMESTAMP USING (ends_at + 1)::timestamp;

ALTER TABLE maintenance ADD CONSTRAINT maintenance_check CHECK (ends_at > starts_at);

COMMIT;
