"""Local approval server. All CRM writes pass through decide()."""

from contextlib import closing
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import secrets
import sqlite3
from urllib.parse import quote, urlsplit

import requests

import crm
from pipeline import DB, ROOT, exclusive, refresh, replace_accounts, token
from proposals import current, plan, protected, strong_identity

PORT = int(os.environ.get("BELLHAVEN_PORT", "8765"))
ORIGIN = f"http://127.0.0.1:{PORT}"
NONCE = secrets.token_urlsafe(32)
ORDER = [
    "Correct ZIP",
    "Name format",
    "Reparent",
    "CHOW",
    "Duplicate",
    "Rename",
    "Create",
    "Not listed",
    "Identity review",
]


class Conflict(ValueError):
    pass


class RejectedRequest(ValueError):
    """An explicit API refusal, distinct from a lost response."""


class API:
    def __init__(self, key):
        self.key = key
        self.session = requests.Session()

    def accounts(self):
        return crm.fetch_accounts(self.session, self.key)

    def request(self, method, aid="", fields=None):
        url = crm.ACCOUNTS_URL + ("/" + quote(aid, safe="") if aid else "")
        response = self.session.request(
            method,
            url,
            json=fields,
            timeout=15,
            allow_redirects=False,
            headers={"Authorization": "Bearer " + self.key},
        )
        if 400 <= response.status_code < 500:
            msg = response.text.replace(self.key, "[hidden]")[:240]
            raise RejectedRequest(
                f"CRM returned {response.status_code}. {msg}"
            )
        if response.status_code not in (200, 201, 204):
            raise Conflict(
                f"Unexpected CRM response {response.status_code}. Verify before retrying."
            )
        if method == "PATCH":
            return
        data = response.json()
        return data.get("data", data.get("account", data))


def connect(path=DB):
    db = sqlite3.connect(path, timeout=30)
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE IF NOT EXISTS decisions (
        id TEXT PRIMARY KEY, snapshot TEXT NOT NULL, state TEXT NOT NULL,
        stage TEXT, created_id TEXT, result_id TEXT, error TEXT, decided_at TEXT
    )""")
    return db


def accounts_in(db):
    return [
        dict(r)
        for r in db.execute("SELECT * FROM crm_accounts ORDER BY account_id")
    ]


def queue(db):
    items, report = plan(db, accounts_in(db))
    history, retry, known = [], [], set()
    blocked = set()
    for r in db.execute("SELECT * FROM decisions ORDER BY decided_at DESC"):
        known.add(r["id"])
        item = json.loads(r["snapshot"])
        item.update(
            state=r["state"],
            result_id=r["result_id"],
            error=r["error"],
            stage=r["stage"],
            decided_at=r["decided_at"],
        )
        if r["state"] == "applying":
            retry.append(item)
            if item["site"]:
                blocked.add(item["site"]["facility_url"])
        else:
            history.append(item)
    pending = [
        p
        for p in items
        if p["id"] not in known
        and (p["site"] or {}).get("facility_url") not in blocked
    ]
    pending.sort(
        key=lambda p: ORDER.index(p["kind"]) if p["kind"] in ORDER else 100
    )
    stamp = db.execute(
        "SELECT refreshed FROM sync_info WHERE id=1"
    ).fetchone()[0]
    return dict(
        pending=retry + pending,
        history=history,
        report=report,
        refreshed=stamp,
        accounts=db.execute("SELECT COUNT(*) FROM crm_accounts").fetchone()[0],
    )


def satisfies(row, fields):
    return all(row.get(k) == v for k, v in fields.items())


def verify(api, aid, fields):
    row = api.request("GET", aid)
    if row.get("account_id") != aid or not satisfies(row, fields):
        raise Conflict(
            "CRM read-back differs from the approved change. Inspect the account."
        )
    return row


def destination(db, api, item, live, record):
    """Journal before POST. Unknown outcomes can be reconciled but never blindly reposted."""
    uid, site, fields = item["id"], item["site"], item["fields"]
    if record["created_id"]:
        return verify(api, record["created_id"], fields)
    possible = [
        a
        for a in live
        if current(a)
        and a["parent_id"] == item["parent"]
        and strong_identity(site, a)
    ]
    if record["stage"] == "posting":
        found = [a for a in possible if satisfies(a, fields)]
        if len(found) != 1 or len(possible) != 1:
            raise Conflict(
                "Create outcome uncertain. Inspect the CRM. A second POST is blocked."
            )
        aid = found[0]["account_id"]
    else:
        if possible:
            raise Conflict(
                "A current destination appeared. Refresh and review it before continuing."
            )
        with db:
            db.execute(
                "UPDATE decisions SET stage='posting' WHERE id=?", (uid,)
            )
        try:
            data = api.request("POST", fields=fields)
        except RejectedRequest:
            with db:
                db.execute(
                    "UPDATE decisions SET stage='ready' WHERE id=?", (uid,)
                )
            raise
        aid = data.get("account_id")
        if not aid:
            raise Conflict(
                "Create returned no ID. Verify in the CRM before proceeding."
            )
    with db:
        db.execute(
            "UPDATE decisions SET created_id=?, stage='created' WHERE id=?",
            (aid, uid),
        )
    return verify(api, aid, fields)


def check_original(item, live):
    old = item["old"]
    if not old:
        return
    row = live.get(old["account_id"])
    if not row or not satisfies(
        row, {k: v for k, v in old.items() if k != "admins"}
    ):
        raise Conflict(
            "The CRM account changed. Refresh and review the new evidence."
        )
    if item["kind"] == "CHOW" and not protected(row):
        raise Conflict("Billing protection changed. Refresh first.")
    if (
        item["kind"] != "CHOW"
        and "parent_id" in item["fields"]
        and protected(row)
    ):
        raise Conflict("Open AR and revenue prohibit a direct move.")


def apply_approved(db, api, item, live):
    uid, kind, old = item["id"], item["kind"], item["old"]
    record = db.execute(
        "SELECT * FROM decisions WHERE id=?", (uid,)
    ).fetchone()
    if not record or record["state"] != "applying":
        raise Conflict("Approval required.")
    by_id = {a["account_id"]: a for a in live}
    fields = item["fields"]
    if kind in ("CHOW", "Create"):
        if not record["created_id"]:
            check_original(item, by_id)
        created = destination(db, api, item, live, record)
        result_id = created["account_id"]
        by_id[result_id] = created
        if kind == "CHOW":
            fields = {"chow_current_account": result_id}
    if old:
        old_id = old["account_id"]
        if kind != "CHOW":
            result_id = old_id
        if not satisfies(by_id[old_id], fields):
            # Read billing again immediately before any write to the old row.
            check_original(item, {old_id: api.request("GET", old_id)})
            if kind in ("CHOW", "Link current") and set(fields) != {
                "chow_current_account"
            }:
                raise Conflict("Only the CHOW pointer may change.")
            api.request("PATCH", old_id, fields)
        updated = verify(api, old_id, fields)
        if kind in ("CHOW", "Link current"):
            preserved = {
                k: v
                for k, v in old.items()
                if k not in {"admins", "updated_at", "chow_current_account"}
            }
            if not satisfies(updated, preserved):
                raise Conflict(
                    "An unrelated field changed. Inspect the old billing record."
                )
        by_id[old_id] = updated
    with db:
        replace_accounts(db, list(by_id.values()))
        db.execute(
            """UPDATE decisions SET state='approved',stage='verified',
                      result_id=?,error=NULL WHERE id=?""",
            (result_id, uid),
        )
    return result_id


def decide(db, api, uid, action):
    """Only a server-computed, currently displayed proposal may be approved."""
    if action not in ("approve", "reject", "retry"):
        raise Conflict("Unknown action.")
    model = queue(db)
    item = next((p for p in model["pending"] if p["id"] == uid), None)
    if not item:
        raise Conflict("Proposal is no longer pending. Reload the queue.")
    retry = item.get("state") == "applying"
    if retry != (action == "retry"):
        raise Conflict("Check the existing operation before continuing.")
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if action == "reject":
        with db:
            db.execute(
                """INSERT INTO decisions(id,snapshot,state,decided_at)
                          VALUES(?,?,'rejected',?)""",
                (uid, json.dumps(item), now),
            )
        return None

    live = api.accounts()
    if not retry:
        # Rebuild from the live CRM to detect changed competitors, billing or ownership.
        fresh, _ = plan(db, live)
        same = next((p for p in fresh if p["id"] == uid), None)
        if (
            not same
            or same["old"] != item["old"]
            or same["related"] != item["related"]
        ):
            raise Conflict(
                "The CRM changed. Refresh the sources and review again."
            )
        check_original(item, {a["account_id"]: a for a in live})
        with db:
            db.execute(
                """INSERT INTO decisions(id,snapshot,state,stage,decided_at)
                          VALUES(?,?,'applying','ready',?)""",
                (uid, json.dumps(item), now),
            )
    try:
        return apply_approved(db, api, item, live)
    except Exception as exc:
        with db:
            db.execute(
                "UPDATE decisions SET error=? WHERE id=?",
                (str(exc)[:350], uid),
            )
        raise


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # The CRM browser uses the token in its URL.

    def send_body(self, data, mime="application/json", status=200):
        if not isinstance(data, bytes):
            data = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; frame-ancestors 'none'; base-uri 'none'",
        )
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def valid_host(self):
        return self.headers.get("Host") == urlsplit(ORIGIN).netloc

    def do_GET(self):
        if not self.valid_host():
            return self.send_error(403)
        files = {
            "/": ("index.html", "text/html; charset=utf-8"),
            "/app.js": ("app.js", "text/javascript; charset=utf-8"),
            "/style.css": ("style.css", "text/css; charset=utf-8"),
        }
        if self.path in files:
            name, mime = files[self.path]
            return self.send_body((ROOT / name).read_bytes(), mime)
        if self.path == "/queue":
            with closing(connect()) as db:
                self.send_body(dict(queue(db), nonce=NONCE))
            return
        if self.path.startswith("/crm/"):
            aid = self.path.split("/")[-1]
            with closing(connect()) as db:
                if not db.execute(
                    "SELECT 1 FROM crm_accounts WHERE account_id=?", (aid,)
                ).fetchone():
                    return self.send_error(404)
            url = crm.ACCOUNTS_URL.split("/api/")[0]
            self.send_response(302)
            self.send_header(
                "Location",
                f"{url}/crm/{quote(self.server.api.key, safe='')}/accounts/{quote(aid, safe='')}",
            )
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            return
        self.send_error(404)

    def do_POST(self):
        if (
            not self.valid_host()
            or self.headers.get("Origin") != ORIGIN
            or self.headers.get("X-Review-Key") != NONCE
            or self.path not in ("/decide", "/refresh")
        ):
            return self.send_error(403)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length < 2048:
                raise ValueError("Bad request length")
            body = json.loads(self.rfile.read(length))
            if self.path == "/refresh":
                refresh(self.server.api.key)
                return self.send_body({})
            with exclusive(), closing(connect()) as db:
                result = decide(
                    db, self.server.api, body["id"], body["action"]
                )
            self.send_body({"result": result})
        except Exception as exc:
            msg = str(exc).replace(self.server.api.key, "[hidden]")
            self.send_body({"error": msg[:350]}, status=409)


if __name__ == "__main__":
    key = token()
    if not DB.exists():
        refresh(key)
    with closing(connect()) as db:
        model = queue(db)
    with ThreadingHTTPServer(("127.0.0.1", PORT), Handler) as httpd:
        httpd.api = API(key)
        print(
            f"{ORIGIN}  ·  {len(model['pending'])} pending  ·  Ctrl+C to stop",
            flush=True,
        )
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass
