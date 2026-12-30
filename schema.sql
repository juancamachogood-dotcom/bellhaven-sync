-- One row per community page. A name change can keep the same facility_id.
CREATE TABLE IF NOT EXISTS facilities (
    facility_id  INTEGER PRIMARY KEY,
    facility_url TEXT NOT NULL UNIQUE,
    name         TEXT NOT NULL,
    address      TEXT NOT NULL,
    city         TEXT NOT NULL,
    state        TEXT NOT NULL,
    zip          TEXT NOT NULL,
    is_listed    INTEGER NOT NULL DEFAULT 1 CHECK (is_listed IN (0, 1)),
    phone        TEXT,
    administrator TEXT
);

-- Each distinct care label is stored once.
CREATE TABLE IF NOT EXISTS care_offerings (
    offering_id INTEGER PRIMARY KEY,
    name        TEXT NOT NULL UNIQUE
);

-- One row per relationship. The same pair cannot appear twice.
CREATE TABLE IF NOT EXISTS facility_care_offerings (
    facility_id INTEGER NOT NULL REFERENCES facilities(facility_id),
    offering_id INTEGER NOT NULL REFERENCES care_offerings(offering_id),
    PRIMARY KEY (facility_id, offering_id)
);
