"""Daily read-only extraction. Publish a complete local snapshot for review."""

from contextlib import closing, contextmanager
from getpass import getpass
from pathlib import Path
import os
import sqlite3
import sys

import requests
import crm
import details
import discover

ROOT = Path(__file__).resolve().parent
DB = discover.DB
PARENT = "Bellhaven Senior Living (Parent Account)"


def token():
    value = os.environ.get("BELLHAVEN_TOKEN")
    if not value and sys.stdin.isatty():
        value = getpass("Bellhaven token (hidden): ")
    if not value or not value.strip():
        raise SystemExit("Set BELLHAVEN_TOKEN or run in a terminal.")
    return value.strip()


@contextmanager
def exclusive(path=DB):
    """One local writer across the daily process and the review server."""
    import fcntl  # macOS / Linux

    with open(str(path) + ".lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def administrators(session, key):
    url = crm.ACCOUNTS_URL.rsplit("/", 1)[0] + "/contacts"
    result = []
    seen = set()
    total = None
    page = 1
    while True:
        response = session.get(
            url,
            headers={"Authorization": "Bearer " + key},
            params={"page": page, "page_size": 50},
            timeout=15,
            allow_redirects=False,
        )
        response.raise_for_status()
        body = response.json()
        if total is None:
            total = body["total"]
        if (
            body["total"] != total
            or body["page"] != page
            or len(body["data"]) != min(50, total - len(seen))
        ):
            raise ValueError("Inconsistent contact pages")
        for row in body["data"]:
            if row["contact_id"] in seen:
                raise ValueError("Duplicate contact ID")
            seen.add(row["contact_id"])
            if row["is_active"] and row["title"].casefold() == "administrator":
                result.append((row["account_id"], row["name"]))
        if len(seen) == total:
            return result
        page += 1


def parent_id(accounts):
    parents = [a["account_id"] for a in accounts if a["name"] == PARENT]
    if len(parents) != 1:
        raise ValueError("Expected exactly one Bellhaven parent")
    return parents[0]


def refresh(key, path=DB):
    # Stage all downloads separately. No partial scrape reaches the reviewer.
    with (
        exclusive(path),
        requests.Session() as session,
        closing(sqlite3.connect(":memory:")) as stage,
    ):
        sources = discover.discover(session)
        discover.save(stage, sources)
        sites = details.refresh(stage, session)
        accounts = crm.fetch_accounts(session, key)
        parent_id(accounts)
        contacts = administrators(session, key)
        crm.save_accounts(stage, accounts)
        with closing(sqlite3.connect(path)) as db:
            db.execute("PRAGMA foreign_keys=ON")
            db.executescript((ROOT / "schema.sql").read_text())
            db.execute((ROOT / "crm_schema.sql").read_text())
            db.execute("""CREATE TABLE IF NOT EXISTS discovered_links (
                source_url TEXT, facility_url TEXT,
                PRIMARY KEY (source_url, facility_url))""")
            db.execute("""CREATE TABLE IF NOT EXISTS administrators (
                account_id TEXT, name TEXT)""")
            db.execute("""CREATE TABLE IF NOT EXISTS sync_info (
                id INTEGER PRIMARY KEY, refreshed TEXT)""")
            with db:
                db.execute("BEGIN IMMEDIATE")
                columns = {
                    r[1] for r in db.execute("PRAGMA table_info(facilities)")
                }
                for field in ("phone", "administrator"):
                    if field not in columns:
                        db.execute(
                            f"ALTER TABLE facilities ADD COLUMN {field} TEXT"
                        )
                db.execute("DELETE FROM discovered_links")
                db.executemany(
                    "INSERT INTO discovered_links VALUES (?,?)",
                    stage.execute("SELECT * FROM discovered_links"),
                )
                db.execute("UPDATE facilities SET is_listed=0")
                for site in sites:
                    details.save_facility(db, site)
                replace_accounts(db, accounts)
                db.execute("DELETE FROM administrators")
                db.executemany(
                    "INSERT INTO administrators VALUES (?,?)", contacts
                )
                db.execute(
                    "INSERT OR REPLACE INTO sync_info VALUES(1, CURRENT_TIMESTAMP)"
                )
        print(
            f"Saved {len(sites)} sites, {len(accounts)} accounts and "
            f"{len(contacts)} active administrators. No CRM writes."
        )


def replace_accounts(db, accounts):
    if not accounts:
        raise ValueError("Cannot publish an empty CRM snapshot.")
    fields = [r[1] for r in db.execute("PRAGMA table_info(crm_accounts)")]
    params = ", ".join(":" + field for field in fields)
    db.execute("DELETE FROM crm_accounts")
    db.executemany(f"INSERT INTO crm_accounts VALUES ({params})", accounts)


if __name__ == "__main__":
    refresh(token())
