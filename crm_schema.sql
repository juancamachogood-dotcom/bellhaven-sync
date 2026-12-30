-- Latest validated CRM snapshot. IDs belong to the CRM, even for parents.
-- The API uses empty strings for blank relationships. Keep those values.
CREATE TABLE IF NOT EXISTS crm_accounts (
    account_id           TEXT NOT NULL PRIMARY KEY CHECK (trim(account_id) <> ''),
    name                 TEXT NOT NULL,
    parent_id            TEXT,
    parent_name          TEXT,
    billing_street       TEXT,
    billing_city         TEXT,
    billing_state        TEXT,
    billing_zip          TEXT,
    care_type            TEXT,
    status               TEXT NOT NULL,
    phone                TEXT,
    lifetime_revenue     INTEGER NOT NULL CHECK (typeof(lifetime_revenue) = 'integer'),
    outstanding_ar       INTEGER NOT NULL CHECK (typeof(outstanding_ar) = 'integer'),
    chow_current_account TEXT,
    duplicate_of_account TEXT,
    note                 TEXT,
    created_by_candidate INTEGER NOT NULL CHECK (created_by_candidate IN (0, 1)),
    updated_at           TEXT NOT NULL
);
