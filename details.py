"""Step 2. Parse the community pages found by discover.py."""

from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
import re
import sqlite3

import requests

try:
    from bs4 import BeautifulSoup  # type: ignore[import-not-found]
except ModuleNotFoundError:
    from html.parser import HTMLParser

    class _FallbackNode:
        def __init__(self, name=None, attrs=None, parent=None):
            self.name = name
            self.attrs = dict(attrs or ())
            self.parent = parent
            self.children = []

        def get_text(self, separator="", strip=False):
            parts = []

            def collect(node):
                if node.name is None:
                    text = node.text
                    if text:
                        parts.append(text)
                else:
                    for child in node.children:
                        collect(child)

            collect(self)
            if strip:
                parts = [part.strip() for part in parts if part.strip()]
            return separator.join(parts)

        @property
        def stripped_strings(self):
            return (
                text.strip()
                for text in self._text_nodes()
                if text.strip()
            )

        def _text_nodes(self):
            for child in self.children:
                if child.name is None:
                    yield child.text
                else:
                    yield from child._text_nodes()

        def find_next_sibling(self):
            if self.parent is None:
                return None
            siblings = [
                child
                for child in self.parent.children
                if child.name is not None
            ]
            try:
                index = siblings.index(self)
            except ValueError:
                return None
            return siblings[index + 1] if index + 1 < len(siblings) else None

        def _matches(self, selector):
            parts = selector.lstrip(".").split(".")
            tag = parts[0] if selector[0] != "." and parts[0] else None
            classes = parts[1:] if selector[0] != "." else parts
            if tag and self.name != tag:
                return False
            node_classes = self.attrs.get("class", "").split()
            return all(cls in node_classes for cls in classes)

        def select_one(self, selector):
            return next(iter(self.select(selector)), None)

        def select(self, selector):
            tokens = selector.split()
            matches = []

            def visit(node):
                if node.name is not None:
                    if node._matches(tokens[-1]):
                        previous = node.parent
                        found = len(tokens) == 1
                        for token in reversed(tokens[:-1]):
                            while previous is not None:
                                if previous._matches(token):
                                    found = True
                                    break
                                previous = previous.parent
                            if not found:
                                break
                            previous = previous.parent
                        if found:
                            matches.append(node)
                for child in node.children:
                    visit(child)

            visit(self)
            return matches

    class _TextNode(_FallbackNode):
        def __init__(self, text, parent=None):
            super().__init__(parent=parent)
            self.text = text

    class _HTMLParser(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.root = _FallbackNode()
            self.current = self.root

        def handle_starttag(self, tag, attrs):
            node = _FallbackNode(tag, attrs, self.current)
            self.current.children.append(node)
            if tag not in {"br", "img", "hr", "meta", "link", "input"}:
                self.current = node

        def handle_endtag(self, tag):
            node = self.current
            while node is not self.root:
                if node.name == tag:
                    self.current = node.parent
                    return
                node = node.parent

        def handle_data(self, data):
            self.current.children.append(_TextNode(data, self.current))

    def BeautifulSoup(markup, _parser):
        parser = _HTMLParser()
        if isinstance(markup, bytes):
            markup = markup.decode("utf-8", "replace")
        parser.feed(markup)
        return parser.root


from discover import DB


def fetch(session, url):
    """Detail pages need the full HTML tree.

    Include address and care tags.
    """
    response = session.get(url, timeout=15)
    response.raise_for_status()
    return BeautifulSoup(response.content, "html.parser")


@dataclass(frozen=True)
class Facility:
    url: str
    name: str
    address: str
    city: str
    state: str
    zip: str
    offerings: tuple[str, ...]
    phone: str | None = None
    administrator: str | None = None


def parse_facility(page, url):
    """Turn a single HTML page into one facility, without touching SQLite."""
    heading = page.select_one("h1")
    name = heading.get_text(" ", strip=True) if heading else ""

    # Each <dt> is a label and the next <dd> contains its value.
    fields = {}
    for label in page.select("dl.detail dt"):
        value = label.find_next_sibling()
        if value and value.name == "dd":
            fields[label.get_text(" ", strip=True)] = value
    if not name or "Address" not in fields or "Care Offerings" not in fields:
        raise ValueError(f"Missing name, address or care section at {url}")

    # The <br> separates the street from the city, state and ZIP.
    lines = list(fields["Address"].stripped_strings)
    if len(lines) != 2:
        raise ValueError(f"Unexpected address lines {lines} at {url}")
    address, locality = lines
    match = re.fullmatch(r"(.+?),\s*([A-Z]{2})\s+(\d{5}(?:-\d{4})?)", locality)
    if not match:
        raise ValueError(
            f"Unexpected city, state or ZIP {locality!r} at {url}"
        )
    city, state, zip_code = match.groups()

    # A badge can contain '&'. Keep its entire label as one offering.
    badges = fields["Care Offerings"].select(".badge")
    offerings = {badge.get_text(" ", strip=True) for badge in badges}
    if not offerings or "" in offerings:
        raise ValueError(f"Missing care offering at {url}")

    # Keep the displayed phone. Missing or empty fields become SQL NULL.
    phone = None
    if "Phone" in fields:
        phone = fields["Phone"].get_text(" ", strip=True) or None
    administrator = None
    if "Administrator" in fields:
        administrator = fields["Administrator"].get_text(" ", strip=True)

    return Facility(
        url,
        name,
        address,
        city,
        state,
        zip_code,
        tuple(sorted(offerings)),
        phone,
        administrator,
    )


def save_facility(db, facility):
    """Keep the same local ID when a page changes its name or address."""
    facility_id = db.execute("""
        INSERT INTO facilities
            (facility_url, name, address, city, state, zip, phone, administrator)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(facility_url) DO UPDATE SET
            name = excluded.name, address = excluded.address,
            city = excluded.city, state = excluded.state, zip = excluded.zip,
            phone = excluded.phone, administrator = excluded.administrator,
            is_listed = 1
        RETURNING facility_id
    """, (facility.url, facility.name, facility.address,
          facility.city, facility.state, facility.zip,
          facility.phone, facility.administrator)).fetchone()[0]

    # Rebuild just this facility's links so discontinued offerings disappear.
    db.execute(
        "DELETE FROM facility_care_offerings WHERE facility_id = ?",
        (facility_id,),
    )
    for name in facility.offerings:
        db.execute("""
            INSERT INTO care_offerings (name) VALUES (?)
            ON CONFLICT(name) DO NOTHING
        """, (name,))
        db.execute("""
            INSERT INTO facility_care_offerings (facility_id, offering_id)
            SELECT ?, offering_id FROM care_offerings WHERE name = ?
        """, (facility_id, name))


def discovered_urls(db):
    rows = db.execute(
        "SELECT DISTINCT facility_url FROM discovered_links "
        "ORDER BY facility_url"
    )
    return [row[0] for row in rows]


def refresh(db, session):
    urls = discovered_urls(db)
    if not urls:
        raise ValueError("No community URLs found. Run discover.py first.")

    # Fetch and validate every page before changing any facility data.
    facilities = [parse_facility(fetch(session, url), url) for url in urls]
    db.execute("PRAGMA foreign_keys = ON")
    db.executescript(Path(__file__).with_name("schema.sql").read_text())
    with db:
        db.execute("BEGIN IMMEDIATE")
        # CREATE TABLE IF NOT EXISTS leaves older databases unchanged.
        columns = {r[1] for r in db.execute("PRAGMA table_info(facilities)")}
        if "phone" not in columns:
            db.execute("ALTER TABLE facilities ADD COLUMN phone TEXT")
        if "administrator" not in columns:
            db.execute("ALTER TABLE facilities ADD COLUMN administrator TEXT")

        # Preserve missing pages for comparison.
        # This flag only describes the website.
        db.execute("UPDATE facilities SET is_listed = 0")
        if urls != discovered_urls(db):
            raise ValueError(
                "Discovery changed during scraping. Run details.py again."
            )
        for facility in facilities:
            save_facility(db, facility)
    return facilities


if __name__ == "__main__":
    if not DB.exists():
        raise SystemExit("Run discover.py first to create the database.")
    with closing(sqlite3.connect(DB)) as db, requests.Session() as session:
        facilities = refresh(db, session)
    links = sum(len(f.offerings) for f in facilities)
    print(
        f"Saved {len(facilities)} facilities and {links} "
        f"care links to {DB.name}"
    )
