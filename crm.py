"""Step 3. Validate the CRM account list and optionally save it locally."""

import argparse
from contextlib import closing
from getpass import getpass
import logging
import os
from pathlib import Path
import sqlite3
import sys

import requests

from discover import DB

ACCOUNTS_URL = (
    "https://analyst-assessment-production.up.railway.app/api/v1/accounts"
)
PAGE_SIZE = 50


class InconsistentPages(ValueError):
    """The pages cannot be combined into a complete account list."""


def fetch_page(session, token, page):
    response = session.get(
        ACCOUNTS_URL,
        headers={"Authorization": f"Bearer {token}"},
        params={"page": page, "page_size": PAGE_SIZE},
        timeout=15,
        allow_redirects=False,
    )
    response.raise_for_status()
    if response.status_code != 200:
        raise ValueError(f"Unexpected CRM status {response.status_code}")
    return response.json()


def read_once(session, token):
    accounts = []
    first_seen = {}  # account_id -> page number, so we can explain an overlap
    total = None
    page = 1

    while True:
        result = fetch_page(session, token, page)
        if (
            not isinstance(result, dict)
            or not isinstance(result.get("data"), list)
        ):
            raise ValueError(f"Invalid account response on page {page}")
        if result.get("page") != page or result.get("page_size") != PAGE_SIZE:
            raise InconsistentPages(f"Wrong page or page size at page {page}")
        if page == 1:
            total = result.get("total")
            if type(total) is not int or total < 0:
                raise ValueError("Invalid CRM total")
        elif result.get("total") != total:
            raise InconsistentPages(f"Total changed on page {page}")

        rows = result["data"]
        for row in rows:
            account_id = (
                row.get("account_id") if isinstance(row, dict) else None
            )
            if not isinstance(account_id, str) or not account_id.strip():
                raise InconsistentPages(
                    f"Missing or invalid account_id on page {page}"
                )
            if account_id in first_seen:
                raise InconsistentPages(
                    f"Repeated account_id {account_id!r} on pages "
                    f"{first_seen[account_id]} and {page}"
                )
            first_seen[account_id] = page

        expected = min(PAGE_SIZE, total - len(accounts))
        if len(rows) != expected:
            raise InconsistentPages(
                f"Page {page} has {len(rows)} rows, expected {expected}"
            )
        accounts.extend(rows)
        logging.info(
            "Page %d | %d rows | %d of %d",
            page,
            len(rows),
            len(accounts),
            total,
        )
        if len(first_seen) == total:
            return accounts
        page += 1


def fetch_accounts(session, token):
    """Discard an inconsistent attempt.

    Retry once with fresh state from page 1.
    """
    try:
        return read_once(session, token)
    except InconsistentPages as error:
        logging.warning("%s. Restarting once from page 1.", error)
        return read_once(session, token)


def save_accounts(db, accounts):
    """Replace the local CRM snapshot only after pagination passes."""
    if not accounts:
        raise ValueError("Refusing to replace the snapshot with an empty list.")
    schema = Path(__file__).with_name("crm_schema.sql").read_text()
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(schema)
        db.execute("DELETE FROM crm_accounts")
        db.executemany("""
            INSERT INTO crm_accounts (
                account_id, name, parent_id, parent_name, billing_street,
                billing_city, billing_state, billing_zip, care_type, status,
                phone, lifetime_revenue, outstanding_ar, chow_current_account,
                duplicate_of_account, note, created_by_candidate, updated_at
            ) VALUES (
                :account_id, :name, :parent_id, :parent_name, :billing_street,
                :billing_city, :billing_state, :billing_zip, :care_type, :status,
                :phone, :lifetime_revenue, :outstanding_ar, :chow_current_account,
                :duplicate_of_account, :note, :created_by_candidate, :updated_at
            )
        """, accounts)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--save", action="store_true",
        help="Refresh only the local crm_accounts table in SQLite.",
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    token = os.environ.get("BELLHAVEN_TOKEN")
    if not token and sys.stdin.isatty():
        token = getpass("Bellhaven token (hidden): ")
    if not token or not token.strip():
        raise SystemExit(
            "Set BELLHAVEN_TOKEN or run in an interactive terminal."
        )

    try:
        with requests.Session() as session:
            accounts = fetch_accounts(session, token.strip())
        if args.save:
            with closing(sqlite3.connect(DB)) as db:
                save_accounts(db, accounts)
    except (requests.RequestException, ValueError, sqlite3.Error) as error:
        raise SystemExit(f"Extraction stopped. {error}") from error
    message = f"Saved to {DB.name}." if args.save else "No data saved."
    print(f"Validated {len(accounts)} unique account IDs. {message}")
