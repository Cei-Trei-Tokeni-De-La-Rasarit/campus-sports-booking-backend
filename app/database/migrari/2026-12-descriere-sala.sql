-- ==========================================================================
-- Migrare KAN-145: descrierea sălii din catalog
-- ==========================================================================
-- Se rulează O SINGURĂ DATĂ pe o bază creată înainte de KAN-145 (de exemplu,
-- baza de dezvoltare de pe Neon), cu acordul echipei:
--
--     psql "<adresa bazei>" -f app/database/migrari/2026-12-descriere-sala.sql
--
-- O bază nouă nu are nevoie de el: shemas.sql conține deja coloana.
-- Coloana e opțională, deci sălile existente rămân fără descriere până când
-- administratorul sau managerul o completează din pagina „Facilități”.
-- ==========================================================================

BEGIN;

ALTER TABLE facility
    ADD COLUMN description VARCHAR(1000);

COMMIT;
