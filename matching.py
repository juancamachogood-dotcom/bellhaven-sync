"""Rank candidates and classify each listed facility using read-only data."""

from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from itertools import groupby
from pathlib import Path
import sqlite3

from normalize import (
    normalize_name,
    normalize_phone,
    normalize_place,
    normalize_street,
    normalize_zip,
)

DB = Path(__file__).with_name("bellhaven.sqlite3")


def load_records():
    with closing(sqlite3.connect(DB.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")  # Read both tables from the same snapshot.
        facilities = db.execute("""
            SELECT * FROM facilities WHERE is_listed = 1 ORDER BY facility_id
        """).fetchall()
        accounts = db.execute("""
            SELECT * FROM crm_accounts ORDER BY account_id
        """).fetchall()
    return facilities, accounts


@dataclass(frozen=True)
class PreparedRecord:
    raw: sqlite3.Row
    name: str | None
    street: str | None
    city: str | None
    state: str | None
    zip: str | None
    phone: str | None


def prepare_record(row):
    """Keep the original row for evidence alongside its comparison values."""
    if "account_id" in row.keys():
        street, city = row["billing_street"], row["billing_city"]
        state, zipcode = row["billing_state"], row["billing_zip"]
    else:
        street, city = row["address"], row["city"]
        state, zipcode = row["state"], row["zip"]

    return PreparedRecord(
        raw=row,
        name=normalize_name(row["name"]),
        street=normalize_street(street),
        city=normalize_place(city),
        state=normalize_place(state),
        zip=normalize_zip(zipcode),
        phone=normalize_phone(row["phone"]),
    )


def candidate_pairs(facilities, accounts):
    """Prepare both lists once per run, then reuse them for every pair."""
    prepared_facilities = [prepare_record(row) for row in facilities]
    prepared_accounts = [prepare_record(row) for row in accounts]

    for facility in prepared_facilities:
        for account in prepared_accounts:
            yield facility, account


# Ownership is checked separately after we establish facility identity.
WEIGHTS = {
    "street": 35,
    "name": 25,
    "zip": 15,
    "city": 10,
    "phone": 10,
    "state": 5,
}


def score_pair(facility, account):
    """Return the total and the points awarded for each normalized field."""
    total = 0
    points = {}
    for field, weight in WEIGHTS.items():
        left = getattr(facility, field)
        right = getattr(account, field)
        if left is None or right is None:
            points[field] = None  # Unknown
        elif left == right:
            points[field] = weight
            total += weight
        else:
            points[field] = 0  # Known disagreement
    return total, points


@dataclass(frozen=True)
class Candidate:
    account: PreparedRecord
    score: int
    points: dict[str, int | None]


def rank_candidates(facilities, accounts):
    """Keep all candidates and their evidence for one facility at a time."""
    if not accounts:
        raise ValueError("The CRM snapshot is empty. Check the extraction.")
    pairs = candidate_pairs(facilities, accounts)
    # The outer loop in candidate_pairs keeps each facility's pairs together.
    for facility, group in groupby(pairs, key=lambda pair: pair[0]):
        ranked = []
        for _, account in group:
            score, points = score_pair(facility, account)
            ranked.append(Candidate(account, score, points))
        ranked.sort(key=lambda candidate: candidate.score, reverse=True)
        yield facility, ranked


def classify(best, runner_up=None):
    """A close second overrides both the high and low score bands."""
    if runner_up is not None and best - runner_up <= 10:
        return "Manual review", "Close scores"
    if best >= 85:
        return "Confident", "85 or above"
    if best >= 60:
        return "Manual review", "60 to 84"
    return "Unlikely", "Below 60"


def show_scores(facilities, accounts):
    counts = Counter()
    results = []
    for facility, ranked in rank_candidates(facilities, accounts):
        for candidate in ranked:
            agreed = tuple(k for k, v in candidate.points.items() if v)
            counts[candidate.score, agreed] += 1

        best = ranked[0].score
        second = ranked[1].score if len(ranked) > 1 else None
        label, reason = classify(best, second)
        results.append((facility.raw["name"], best, second, label, reason))

    expected = len(facilities) * len(accounts)
    print(f"{len(facilities)} facilities × {len(accounts)} CRM accounts")
    print(f"Expected {expected:,} pairs. Scored {sum(counts.values()):,}.")
    print("\nScore   Pairs   Fields that agree")
    for (score, agreed), count in sorted(counts.items(), reverse=True):
        print(f"{score:>5}  {count:>6,}   {', '.join(agreed) or 'None'}")

    print("\nBest   Next   Classification   Reason         Facility")
    totals = Counter()
    for name, best, second, label, reason in results:
        totals[label] += 1
        other = second if second is not None else "-"
        print(f"{best:>4}   {other:>4}   {label:<16} {reason:<14} {name}")

    print(f"\n{len(results)} facilities")
    for label in ("Confident", "Manual review", "Unlikely"):
        print(f"{totals[label]:>4}   {label}")


if __name__ == "__main__":
    show_scores(*load_records())
