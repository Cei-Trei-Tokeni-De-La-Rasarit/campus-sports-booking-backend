-- 1. user
CREATE TABLE "user" (
    id                  INT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name                VARCHAR(100) NOT NULL,
    email               VARCHAR(150) NOT NULL UNIQUE,
    password_hash       VARCHAR(255) NOT NULL,
    role                VARCHAR(20)  NOT NULL DEFAULT 'user'
                        CHECK (role IN ('user', 'administrator', 'manager')),
    email_notifications BOOLEAN      NOT NULL DEFAULT FALSE
);

-- 2. facility
CREATE TABLE facility (
    id        INT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name      VARCHAR(100) NOT NULL,
    sport     VARCHAR(50)  NOT NULL,
    location  VARCHAR(150) NOT NULL,
    capacity  INT          NOT NULL CHECK (capacity > 0),
    schedule  VARCHAR(200),
    -- descrierea sălii din catalog (opțională, KAN-145)
    description VARCHAR(1000),
    status    VARCHAR(20)  NOT NULL DEFAULT 'active'
              CHECK (status IN ('active', 'inactive', 'under_maintenance')),
    -- durata unui interval din calendar, în minute
    slot_minutes INT NOT NULL DEFAULT 120 CHECK (slot_minutes IN (60, 90, 120))
);

-- 3. regulation (1:1 with facility)
CREATE TABLE regulation (
    id           INT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    facility_id  INT  NOT NULL UNIQUE
                 REFERENCES facility(id) ON DELETE CASCADE,
    content      TEXT NOT NULL
);

-- 4. maintenance
CREATE TABLE maintenance (
    id           INT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    facility_id  INT  NOT NULL REFERENCES facility(id) ON DELETE CASCADE,
    starts_at    TIMESTAMP NOT NULL,
    ends_at      TIMESTAMP NOT NULL,
    reason       VARCHAR(255),
    CHECK (ends_at > starts_at)
);

-- 5. time_slot
CREATE TABLE time_slot (
    id           INT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    facility_id  INT  NOT NULL REFERENCES facility(id) ON DELETE CASCADE,
    slot_date    DATE NOT NULL,
    start_time   TIME NOT NULL,
    end_time     TIME NOT NULL,
    status       VARCHAR(20) NOT NULL DEFAULT 'free'
                 CHECK (status IN ('free', 'booked', 'blocked')),
    CHECK (end_time > start_time),
    UNIQUE (facility_id, slot_date, start_time)
);

-- 6. booking
CREATE TABLE booking (
    id          INT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id     INT NOT NULL REFERENCES "user"(id)    ON DELETE CASCADE,
    slot_id     INT NOT NULL REFERENCES time_slot(id) ON DELETE CASCADE,
    created_at  TIMESTAMP   NOT NULL DEFAULT NOW(),
    status      VARCHAR(20) NOT NULL DEFAULT 'confirmed'
                CHECK (status IN ('confirmed', 'cancelled'))
);

-- no double booking: only one confirmed booking per slot
CREATE UNIQUE INDEX uq_booking_active_slot
    ON booking (slot_id) WHERE status = 'confirmed';

-- 7. waitlist_entry
CREATE TABLE waitlist_entry (
    id         INT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id    INT NOT NULL REFERENCES "user"(id)    ON DELETE CASCADE,
    slot_id    INT NOT NULL REFERENCES time_slot(id) ON DELETE CASCADE,
    position   INT NOT NULL CHECK (position > 0),
    joined_at  TIMESTAMP NOT NULL DEFAULT NOW(),
    -- Când i s-a oferit intervalul eliberat (UTC); NULL = încă așteaptă (KAN-63).
    offered_at TIMESTAMP,
    UNIQUE (slot_id, user_id)
);
-- Ofertele expirate se caută des, iar cele în curs sunt puține.
CREATE INDEX ix_waitlist_entry_offered ON waitlist_entry (offered_at)
    WHERE offered_at IS NOT NULL;

-- 8. notification
CREATE TABLE notification (
    id          INT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id     INT NOT NULL REFERENCES "user"(id) ON DELETE CASCADE,
    type        VARCHAR(50) NOT NULL,
    message     TEXT        NOT NULL,
    created_at  TIMESTAMP   NOT NULL DEFAULT NOW(),
    is_read     BOOLEAN     NOT NULL DEFAULT FALSE
);

-- 9. feedback
CREATE TABLE feedback (
    id             INT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id        INT NOT NULL REFERENCES "user"(id)   ON DELETE CASCADE,
    facility_id    INT NOT NULL REFERENCES facility(id) ON DELETE CASCADE,
    rating         INT NOT NULL CHECK (rating BETWEEN 1 AND 5),
    comment        TEXT,
    manager_reply  TEXT,
    created_at     TIMESTAMP NOT NULL DEFAULT NOW(),
    -- O singură recenzie per utilizator și sală; a doua o înlocuiește (KAN-66).
    UNIQUE (user_id, facility_id)
);

-- 10. facility_manager (many-to-many: user <-> facility)
CREATE TABLE facility_manager (
    manager_id   INT NOT NULL REFERENCES "user"(id)   ON DELETE CASCADE,
    facility_id  INT NOT NULL REFERENCES facility(id) ON DELETE CASCADE,
    PRIMARY KEY (manager_id, facility_id)
);

-- 11. facility_schedule (programul pe zile; o zi lipsă = sala e închisă)
CREATE TABLE facility_schedule (
    id           INT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    facility_id  INT      NOT NULL REFERENCES facility(id) ON DELETE CASCADE,
    weekday      SMALLINT NOT NULL CHECK (weekday BETWEEN 1 AND 7),
    opens_at     TIME     NOT NULL,
    closes_at    TIME     NOT NULL,
    CHECK (closes_at > opens_at),
    UNIQUE (facility_id, weekday)
);

-- 12. password_reset_token (resetarea parolei prin email, KAN-111)
--     Se păstrează doar hash-ul SHA-256 al token-ului, nu token-ul din link.
CREATE TABLE password_reset_token (
    id          INT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id     INT         NOT NULL REFERENCES "user"(id) ON DELETE CASCADE,
    token_hash  CHAR(64)    NOT NULL UNIQUE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at  TIMESTAMPTZ NOT NULL,
    used        BOOLEAN     NOT NULL DEFAULT FALSE,
    CHECK (expires_at > created_at)
);
CREATE INDEX ix_password_reset_token_user ON password_reset_token (user_id, created_at);

-- 13. login_attempt (încercările de autentificare eșuate, KAN-127)
--     După email, nu după utilizator: limita se aplică la fel și adreselor
--     fără cont, ca răspunsul să nu arate ce conturi există.
CREATE TABLE login_attempt (
    id          INT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    email       VARCHAR(150) NOT NULL,
    created_at  TIMESTAMPTZ  NOT NULL DEFAULT now()
);
CREATE INDEX ix_login_attempt_email ON login_attempt (email, created_at);

-- 14. app_feedback (părerea utilizatorilor despre aplicație, KAN-148)
--     O singură părere per utilizator; a doua o înlocuiește.
CREATE TABLE app_feedback (
    id          INT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id     INT       NOT NULL UNIQUE REFERENCES "user"(id) ON DELETE CASCADE,
    rating      INT       NOT NULL CHECK (rating BETWEEN 1 AND 5),
    comment     TEXT,
    created_at  TIMESTAMP NOT NULL DEFAULT NOW()
);
