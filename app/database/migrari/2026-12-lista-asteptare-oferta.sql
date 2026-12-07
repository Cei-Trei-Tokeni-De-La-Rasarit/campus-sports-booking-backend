-- ==========================================================================
-- Migrare KAN-63: oferta intervalului eliberat pe lista de așteptare
-- ==========================================================================
-- Se rulează O SINGURĂ DATĂ pe o bază creată înainte de KAN-63 (de exemplu,
-- baza de dezvoltare de pe Neon), cu acordul echipei:
--
--     psql "<adresa bazei>" -f app/database/migrari/2026-12-lista-asteptare-oferta.sql
--
-- O bază nouă nu are nevoie de el: shemas.sql conține deja aceste schimbări.
-- Totul rulează într-o tranzacție: dacă un pas dă eroare, nu se schimbă nimic.
-- ==========================================================================

BEGIN;

-- Când i s-a oferit intervalul eliberat (UTC); NULL = încă așteaptă.
ALTER TABLE waitlist_entry ADD COLUMN offered_at TIMESTAMP;

CREATE INDEX ix_waitlist_entry_offered ON waitlist_entry (offered_at)
    WHERE offered_at IS NOT NULL;

COMMIT;
