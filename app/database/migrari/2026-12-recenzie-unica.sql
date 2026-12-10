-- ==========================================================================
-- Migrare KAN-66: o singură recenzie per utilizator și sală
-- ==========================================================================
-- Se rulează O SINGURĂ DATĂ pe o bază creată înainte de KAN-66 (de exemplu,
-- baza de dezvoltare de pe Neon), cu acordul echipei:
--
--     psql "<adresa bazei>" -f app/database/migrari/2026-12-recenzie-unica.sql
--
-- O bază nouă nu are nevoie de el: shemas.sql conține deja aceste schimbări.
-- Totul rulează într-o tranzacție: dacă un pas dă eroare, nu se schimbă nimic.
-- ==========================================================================

BEGIN;

-- Dacă un utilizator are deja mai multe recenzii la aceeași sală, rămâne
-- doar cea mai nouă (altfel regula de mai jos nu se poate adăuga).
DELETE FROM feedback AS older
USING feedback AS newer
WHERE older.user_id = newer.user_id
  AND older.facility_id = newer.facility_id
  AND (older.created_at, older.id) < (newer.created_at, newer.id);

ALTER TABLE feedback
    ADD CONSTRAINT feedback_user_id_facility_id_key UNIQUE (user_id, facility_id);

COMMIT;
