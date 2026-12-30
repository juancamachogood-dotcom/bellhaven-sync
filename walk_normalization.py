"""Inspect real Bellhaven values one step at a time."""

import argparse
from contextlib import closing
from pathlib import Path
import sqlite3
import sys

from normalize import (
    STREET_WORDS, street_words, compare_phones,
    normalize_name, normalize_phone, normalize_street, normalize_zip,
)

DB = Path(__file__).with_name("bellhaven.sqlite3")


def load_rows():
    # These aliases let us use the same Python functions on both sources.
    # UNION ALL keeps every record, even when two rows look identical.
    with closing(sqlite3.connect(DB.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        return db.execute("""
            SELECT 'Website' AS source, name, address AS street,
                   city, state, zip, phone
            FROM facilities WHERE is_listed = 1
            UNION ALL
            SELECT 'CRM ' || substr(account_id, -6), name, billing_street,
                   billing_city, billing_state, billing_zip, phone
            FROM crm_accounts
            ORDER BY city, source DESC
        """).fetchall()


def show(rows, city, field, normalize):
    for row in rows:
        if row["city"] == city and row[field]:
            raw = row[field]
            print(f"  {row['source']:<11} {raw}  ->  {normalize(raw)}")


def streets(rows):
    print("STREETS    Owosso, MI")
    streets_here = [r["street"] for r in rows
                    if r["city"] == "Owosso" and r["street"]]
    example = max(streets_here, key=len, default=None)
    if example:
        words = street_words(example)
        print(f"  Split       {words}")
        print(f"  Map words   {[STREET_WORDS.get(w, w) for w in words]}")
    show(rows, "Owosso", "street", normalize_street)
    print("  Compare the street spellings. Each CRM ID stays separate.")


def names(rows):
    print("NAMES    Grove City, OH and Erie, PA")
    show(rows, "Grove City", "name", normalize_name)
    show(rows, "Erie", "name", normalize_name)
    print("  Expand rehab and '&'. Keep Bellhaven and Harborview distinct.")


def phones(rows):
    print("PHONES    Owosso, MI")
    local = [r for r in rows if r["city"] == "Owosso" and r["state"] == "MI"]
    sites = [r for r in local if r["source"] == "Website"]
    if len(sites) != 1:
        print("  This example needs one listed Owosso facility.")
        return
    website = sites[0]["phone"]
    labels = {True: "agree", False: "different", None: "unknown"}
    for row in local:
        source, raw = row["source"], row["phone"]
        result = "reference"
        if source != "Website":
            result = labels[compare_phones(website, raw)]
        digits = normalize_phone(raw) or "—"
        print(f"  {source:<11} {raw or '—':<16} ->  {digits:<10}  {result}")
    print(f"  Missing vs missing  ->  {labels[compare_phones(None, None)]}")
    print("  Only two usable, equal numbers support a match.")

    print("\n  Same name check    Amberly Manor")
    for row in rows:
        if normalize_name(row["name"]) == "amberly manor":
            place = f"{row['city']}, {row['state']} {row['zip']}"
            number = normalize_phone(row["phone"]) or "—"
            print(f"  {row['source']:<11} {place:<28} {number}")


def zips(rows):
    print("ZIP CODES    Portsmouth, OH")
    show(rows, "Portsmouth", "street", normalize_street)
    show(rows, "Portsmouth", "zip", normalize_zip)
    print("  Keep any ZIP disagreement visible for review.")


def address_key(row, clean):
    street, zipcode = row["street"], row["zip"]
    if clean:
        street, zipcode = normalize_street(street), normalize_zip(zipcode)
    if street and zipcode:
        return street, zipcode
    return None


def summary(rows):
    print("COVERAGE    Facilities sharing a street and ZIP with a CRM row")
    sites = [r for r in rows if r["source"] == "Website"]
    accounts = [r for r in rows if r["source"] != "Website"]
    print(f"  Input        {len(sites)} sites, {len(accounts)} CRM accounts")
    for label, clean in [("Original", False), ("Normalized", True)]:
        keys = {address_key(a, clean) for a in accounts} - {None}
        count = sum(address_key(s, clean) in keys for s in sites)
        print(f"  {label:<12} {count} of {len(sites)} facilities")
    print("  A shared address alone cannot prove ownership.")


STEPS = (streets, names, phones, zips, summary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--all", action="store_true", help="Print all steps without pausing"
    )
    args = parser.parse_args()
    rows = load_rows()
    step = 0
    while step < len(STEPS):
        print(f"\n  {step + 1}/{len(STEPS)}  ", end="")
        STEPS[step](rows)
        if args.all or not sys.stdin.isatty():
            step += 1
            continue
        try:
            prompt = "\n  Enter to continue    1-5 to jump    q to quit   > "
            choice = input(prompt).strip().lower()
        except (EOFError, KeyboardInterrupt):
            break
        if choice == "q":
            break
        if not choice:
            step += 1
        elif choice in ("1", "2", "3", "4", "5"):
            step = int(choice) - 1


if __name__ == "__main__":
    main()
