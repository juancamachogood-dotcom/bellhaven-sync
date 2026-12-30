"""Daily review report. Optionally refresh first. Never mutates the CRM."""

import argparse
from collections import Counter
from contextlib import closing

from pipeline import DB, refresh, token, exclusive
from review import connect, queue, accounts_in, satisfies


def audit(db):
    state = queue(db)
    records = {row["account_id"]: row for row in accounts_in(db)}
    sites = state["report"]
    links = sum(len(row["site"]["offerings"]) for row in sites)
    print(
        f"{len(sites)} facilities, {links} care links, {len(records)} accounts"
    )
    print("Classification", dict(Counter(p["label"] for p in sites)))
    print(
        "Pending",
        len(state["pending"]),
        dict(Counter(p["kind"] for p in state["pending"])),
    )
    print("History", dict(Counter(p["state"] for p in state["history"])))
    issues = []
    pending_ids = {p["id"] for p in state["pending"]}
    if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        issues.append("SQLite integrity check failed")
    if db.execute("PRAGMA foreign_key_check").fetchone():
        issues.append("Broken foreign keys")
    if any(p.get("state") == "applying" for p in state["pending"]):
        issues.append("An interrupted operation needs verification")
    for p in state["history"]:
        if p["id"] in pending_ids:
            issues.append("A decided change returned to the queue")
        if p["state"] != "approved":
            continue
        result = records.get(p["result_id"], {})
        name = (p["site"] or p["old"])["name"]
        if not satisfies(result, p["fields"]):
            issues.append(f"Check current fields for {name}")
        if p["kind"] in ("CHOW", "Link current"):
            old = p["old"]
            now = records.get(old["account_id"], {})
            expected = (
                p["result_id"]
                if p["kind"] == "CHOW"
                else p["fields"]["chow_current_account"]
            )
            kept = {
                k: v
                for k, v in old.items()
                if k not in {"admins", "updated_at", "chow_current_account"}
            }
            if (
                not satisfies(now, kept)
                or now.get("chow_current_account") != expected
                or records.get(expected, {}).get("parent_id") != p["parent"]
            ):
                issues.append(
                    f"Check billing preservation and link for {name}"
                )
    for issue in issues:
        print("ATTENTION", issue)
    if not issues:
        print(
            "Snapshot consistent. All saved approvals agree with current fields."
        )
    return issues


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="GET both sources before checking decisions",
    )
    if parser.parse_args().refresh:
        refresh(token())
    if not DB.exists():
        raise SystemExit("Run audit.py --refresh first.")
    with exclusive(), closing(connect()) as db:
        raise SystemExit(int(bool(audit(db))))
