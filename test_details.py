"""Offline tests. Run with python -m unittest from this directory."""

import sqlite3
import unittest
from unittest.mock import Mock, patch

import discover
from details import BeautifulSoup, fetch, parse_facility, refresh


def sample_html(*labels, phone=None):
    badges = "".join(f'<span class="badge">{label}</span>' for label in labels)
    contact = "" if phone is None else f"<dt>Phone</dt><dd>{phone}</dd>"
    return f"""
        <h1>Test Community</h1>
        <dl class="detail">
          <dt>Care Offerings</dt><dd>{badges}</dd>
          <dt>Address</dt><dd>123 Oak Street<br>West Springfield, MA 01089</dd>
          {contact}
        </dl>
    """


def sample_page(*labels, phone=None):
    return BeautifulSoup(sample_html(*labels, phone=phone), "html.parser")


class DetailsTest(unittest.TestCase):
    def test_fetch_returns_a_parseable_detail_page(self):
        session = Mock()
        html = sample_html("Memory Support")
        session.get.return_value.content = html.encode()
        row = parse_facility(fetch(session, "test"), "test")
        self.assertEqual(row.name, "Test Community")
        self.assertEqual(row.offerings, ("Memory Support",))
        self.assertIsNone(row.phone)

    @patch("details.fetch")
    def test_phone_upgrade_and_refresh(self, fetch):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        discover.save(db, {"directory": {"A"}})
        db.execute("""
            CREATE TABLE facilities (
                facility_id INTEGER PRIMARY KEY, facility_url TEXT UNIQUE,
                name TEXT, address TEXT, city TEXT, state TEXT, zip TEXT,
                is_listed INTEGER DEFAULT 1
            )
        """)
        db.execute("INSERT INTO facilities (facility_id, facility_url) "
                   "VALUES (42, 'A')")
        for raw in ("(734) 555-0136", "734-555-0137", "  ", None):
            fetch.return_value = sample_page("Memory Support", phone=raw)
            refresh(db, None)
            expected = (raw or "").strip() or None
            rows = db.execute("SELECT facility_id, phone FROM facilities")
            self.assertEqual(rows.fetchall(), [(42, expected)])

    def test_badge_boundaries_and_leading_zero(self):
        page = sample_page(
            "Rehab &amp; Nursing", "Assisted Living", "Assisted Living"
        )
        row = parse_facility(page, "test")
        self.assertEqual((row.address, row.city, row.state, row.zip),
                         ("123 Oak Street", "West Springfield", "MA", "01089"))
        self.assertEqual(row.offerings, ("Assisted Living", "Rehab & Nursing"))

    @patch("details.fetch")
    def test_rerun_and_changed_offerings(self, fetch):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        discover.save(db, {"homepage": {"A"}, "directory": {"A"}})
        fetch.return_value = sample_page("Assisted Living", "Memory Support")
        refresh(db, None)
        refresh(db, None)
        self.assertEqual(
            db.execute("SELECT COUNT(*) FROM facilities").fetchone(), (1,)
        )
        self.assertEqual(
            db.execute(
                "SELECT COUNT(*) FROM facility_care_offerings"
            ).fetchone(),
            (2,),
        )
        original_id = db.execute(
            "SELECT facility_id FROM facilities"
        ).fetchone()

        fetch.return_value = sample_page("Assisted Living")
        refresh(db, None)
        self.assertEqual(
            db.execute("SELECT facility_id FROM facilities").fetchone(),
            original_id,
        )
        self.assertEqual(db.execute("""
            SELECT name
            FROM facility_care_offerings
            JOIN care_offerings USING (offering_id)
        """).fetchall(), [("Assisted Living",)])

    @patch("details.fetch")
    def test_bad_second_page_preserves_previous_results(self, fetch):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        discover.save(db, {"directory": {"A", "B"}})
        fetch.return_value = sample_page("Memory Support")
        refresh(db, None)
        before = list(db.iterdump())
        fetch.side_effect = [sample_page("Assisted Living"), sample_page()]
        with self.assertRaisesRegex(ValueError, "Missing care offering"):
            refresh(db, None)
        self.assertEqual(list(db.iterdump()), before)
