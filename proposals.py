"""Translate ranked evidence into explicit, reviewable suggestions. No HTTP."""

from collections import defaultdict
import hashlib
import json

from matching import classify, rank_candidates
from normalize import (
    normalize_name,
    normalize_phone,
    normalize_street,
    normalize_zip,
)
from pipeline import parent_id

CARE = {
    "Assisted Living": "Assisted Living",
    "Memory Support": "Memory Care",
    "Short-Term Rehabilitation & Nursing": "Skilled Nursing",
}


def protected(account):
    return account["lifetime_revenue"] > 0 and account["outstanding_ar"] > 0


def current(row):
    return (
        row["status"] != "Inactive"
        and not row["chow_current_account"]
        and not row["duplicate_of_account"]
    )


def same_place(site, row):
    street = normalize_street(site["address"])
    zipcode = normalize_zip(site["zip"])
    return bool(
        street
        and zipcode
        and street == normalize_street(row["billing_street"])
        and zipcode == normalize_zip(row["billing_zip"])
    )


def strong_identity(site, row):
    phone = normalize_phone(site["phone"])
    return same_place(site, row) or bool(
        phone
        and phone == normalize_phone(row["phone"])
        and normalize_name(site["name"]) == normalize_name(row["name"])
    )


def create_fields(site, parent):
    care = site["offerings"]
    return dict(
        name=site["name"],
        parent_id=parent,
        status="Active",
        billing_street=site["address"],
        billing_city=site["city"],
        billing_state=site["state"],
        billing_zip=site["zip"],
        phone=site["phone"] or "",
        care_type=CARE.get(care[0], care[0]),
    )


def annotated(row, text):
    return ((row.get("note") or "").strip() + "\n" + text).strip()


def proposal(kind, why, site, old, fields, *, related=None, **evidence):
    # Scope a decision to a site, target, actual change and relevant old values.
    # Scores, competing account order and refresh timestamps are intentionally absent.
    source = site["facility_url"] if site else None
    before = {}
    if old:
        keys = set(fields) | {
            "account_id",
            "parent_id",
            "status",
            "duplicate_of_account",
            "chow_current_account",
        }
        before = {key: old.get(key) for key in keys}
    signature = json.dumps([kind, source, before, fields], sort_keys=True)
    uid = hashlib.sha256(signature.encode()).hexdigest()
    return dict(
        id=uid,
        kind=kind,
        why=why,
        site=site,
        old=old,
        fields=fields,
        related=related,
        **evidence,
    )


def plan(db, accounts):
    parent = parent_id(accounts)
    admins = defaultdict(list)
    for aid, name in db.execute("SELECT account_id, name FROM administrators"):
        admins[aid].append(name)
    offerings = defaultdict(list)
    for fid, label in db.execute("""
        SELECT facility_id, name FROM facility_care_offerings
        JOIN care_offerings USING (offering_id) ORDER BY name
    """):
        offerings[fid].append(label)
    sites = [
        dict(r, offerings=offerings[r["facility_id"]])
        for r in db.execute(
            "SELECT * FROM facilities WHERE is_listed=1 ORDER BY name"
        )
    ]
    if not sites or any(not s["offerings"] for s in sites):
        raise ValueError("Incomplete website snapshot. Run pipeline.py.")
    active = [
        dict(a, admins=admins[a["account_id"]])
        for a in accounts
        if current(a) and not a["name"].endswith("(Parent Account)")
    ]
    changes, report, linked = [], [], set()

    for facility, ranked in rank_candidates(sites, active):
        site = facility.raw
        best = ranked[0]
        second = ranked[1].score if len(ranked) > 1 else None
        label, reason = classify(best.score, second)
        top = best.account.raw
        # Include the leading alternatives for explanation, never use row order
        # to break a tie. The same website may have several former operators.
        choices = [
            dict(account=c.account.raw, score=c.score, points=c.points)
            for c in ranked[:3]
        ]
        evidence = dict(
            label=label,
            reason=reason,
            score=best.score,
            second=second,
            choices=choices,
            parent=parent,
        )
        entry = dict(site=site, **evidence)
        report.append(entry)

        def suggest(kind, why, old, fields, related=None):
            changes.append(
                proposal(
                    kind, why, site, old, fields, related=related, **evidence
                )
            )

        if best.score < 60:
            if any(strong_identity(site, a) for a in active):
                entry["hold"] = (
                    "Conflicting identity evidence. Verify before creating."
                )
                continue
            suggest(
                "Create",
                "No account reached 60. Compare the closest records "
                "and confirm this is a distinct location.",
                None,
                create_fields(site, parent),
            )
            continue

        contenders = [c.account.raw for c in ranked if c.score >= 60]
        linked.update(a["account_id"] for a in contenders)
        tied = [c.account.raw for c in ranked if c.score == best.score]
        if len(tied) > 1:
            # A previous ownership change may already have its destination.
            # Confirm the link in review instead of creating another account.
            destinations = [a for a in tied if a["parent_id"] == parent]
            previous = [
                a for a in tied if a["parent_id"] != parent and protected(a)
            ]
            if (
                len(tied) == 2
                and len(previous) == len(destinations) == 1
                and all(same_place(site, a) for a in tied)
                and all(
                    normalize_name(a["name"]) == facility.name for a in tied
                )
            ):
                suggest(
                    "Link current",
                    "These two accounts share the name and address. "
                    "Confirm that the existing Bellhaven account succeeds the "
                    "billing record. Only the old pointer would change.",
                    previous[0],
                    {"chow_current_account": destinations[0]["account_id"]},
                    destinations[0],
                )
                continue
            entry["hold"] = "Tied candidates. No parent has been selected."
            for row in tied:
                if row["status"] == "Active":
                    note = (
                        "Verify identity before moving this account. "
                        f"Several records could represent {site['name']}."
                    )
                    suggest(
                        "Identity review",
                        "Tied scores. Flag for investigation "
                        "without changing ownership or choosing a winner.",
                        row,
                        dict(status="Needs Review", note=annotated(row, note)),
                    )
            continue

        # A normalized name plus exact address supports a duplicate, but a
        # former operator with a distinct name is not automatically a duplicate.
        for other in contenders[1:]:
            if not same_place(site, other) or not same_place(site, top):
                continue
            shared_name = normalize_name(other["name"]) == normalize_name(
                top["name"]
            )
            if (
                shared_name
                and other["parent_id"] == top["parent_id"]
                and not other["lifetime_revenue"]
                and not other["outstanding_ar"]
                and best.points["phone"]
                and top["parent_id"] == parent
            ):
                suggest(
                    "Duplicate",
                    "The name and address agree on both accounts. "
                    "The survivor also matches the website phone. The losing "
                    "record has no billing history.",
                    other,
                    dict(
                        status="Inactive",
                        duplicate_of_account=top["account_id"],
                        note=annotated(
                            other,
                            "Duplicate of "
                            + top["account_id"]
                            + ". Use the current website phone.",
                        ),
                    ),
                    top,
                )
            elif (
                top["parent_id"] == parent
                and other["parent_id"] != parent
                and protected(other)
                and shared_name
            ):
                suggest(
                    "Link current",
                    "A current Bellhaven account already exists. "
                    "Confirm the historical record before linking.",
                    other,
                    {"chow_current_account": top["account_id"]},
                    top,
                )

        if top["parent_id"] != parent:
            existing = [
                a
                for a in active
                if a["parent_id"] == parent and strong_identity(site, a)
            ]
            if existing:
                entry["hold"] = (
                    "An existing Bellhaven account needs reconciliation."
                )
                if protected(top) and len(existing) == 1:
                    suggest(
                        "Link current",
                        "Confirm this existing destination before "
                        "linking the preserved account.",
                        top,
                        {"chow_current_account": existing[0]["account_id"]},
                        existing[0],
                    )
                continue
            if protected(top):
                fields = create_fields(site, parent)
                fields["note"] = (
                    "New ownership account for " + top["account_id"]
                )
                suggest(
                    "CHOW",
                    "Revenue and open AR are both positive. Create a "
                    "Bellhaven account, then set only chow_current_account on "
                    "the old record to the returned ID.",
                    top,
                    fields,
                )
                continue

        fields = {}
        if top["name"] != site["name"]:
            fields["name"] = site["name"]
        if (
            best.points["street"]
            and best.points["city"]
            and best.points["state"]
            and best.points["name"]
            and best.points["phone"]
            and not best.points["zip"]
        ):
            fields["billing_zip"] = site["zip"]
        if top["parent_id"] != parent:
            fields["parent_id"] = parent
            suggest(
                "Reparent",
                "The parent is absent or differs. At least one "
                "billing balance is zero, so a direct move is allowed.",
                top,
                fields,
            )
        elif "billing_zip" in fields:
            suggest(
                "Correct ZIP",
                "Name, street, city, state and phone agree. "
                "Verify the ZIP discrepancy before correcting the billing ZIP.",
                top,
                fields,
            )
        elif fields:
            if best.points["name"]:
                suggest(
                    "Name format",
                    "Names already agree after normalization. "
                    "Decide whether the exact public spelling adds value.",
                    top,
                    fields,
                )
            else:
                suggest(
                    "Rename",
                    "The address agrees. Check the name against "
                    "the website, administrator and other candidates.",
                    top,
                    fields,
                )
        elif best.points["phone"] and not best.points["street"]:
            entry["hold"] = (
                "Preserve the billing address. It may be a mailing address."
            )

    for row in active:
        if (
            row["parent_id"] == parent
            and row["account_id"] not in linked
            and row["status"] == "Active"
        ):
            if any(strong_identity(site, row) for site in sites):
                continue
            note = "Absent from the Bellhaven directory. Verify current ownership."
            changes.append(
                proposal(
                    "Not listed",
                    "Absence alone cannot confirm a sale. "
                    "Flag ownership for review and preserve the parent.",
                    None,
                    row,
                    dict(status="Needs Review", note=annotated(row, note)),
                    parent=parent,
                    label="Manual review",
                    choices=[],
                )
            )
    return changes, report
