"""Test pagination and local storage with synthetic accounts and no HTTP."""

import sqlite3
import unittest
from unittest.mock import Mock, patch

import crm


def page(number, total, *ids):
    return {
        "page": number, "page_size": crm.PAGE_SIZE, "total": total,
        "data": [{"account_id": i, "name": "Same facility name"} for i in ids],
    }


@patch.object(crm, "PAGE_SIZE", 2)
class AccountTests(unittest.TestCase):
    def setUp(self):
        self.session = Mock()

    def extract(self, *pages):
        responses = [
            Mock(status_code=200, json=Mock(return_value=p))
            for p in pages
        ]
        self.session.get.side_effect = responses
        return crm.fetch_accounts(self.session, "test-token")

    def requested_pages(self):
        return [
            call.kwargs["params"]["page"]
            for call in self.session.get.call_args_list
        ]

    def test_repeated_id_discards_entire_attempt(self):
        with self.assertLogs(level="WARNING") as logs:
            rows = self.extract(
                page(1, 3, "A", "B"), page(2, 3, "B"),
                page(1, 3, "A", "C"), page(2, 3, "D"),
            )
        self.assertIn("'B' on pages 1 and 2", logs.output[0])
        self.assertEqual(self.requested_pages(), [1, 2, 1, 2])
        self.assertEqual([row["account_id"] for row in rows], ["A", "C", "D"])

    def test_persistent_duplicate_stops_after_second_attempt(self):
        with self.assertLogs(level="WARNING"):
            with self.assertRaisesRegex(
                crm.InconsistentPages, "Repeated account_id"
            ):
                self.extract(page(1, 2, "A", "A"), page(1, 2, "A", "A"))
        self.assertEqual(self.requested_pages(), [1, 1])

    def test_exact_multiple_needs_no_extra_request(self):
        rows = self.extract(page(1, 4, "A", "B"), page(2, 4, "C", "D"))
        self.assertEqual(len(rows), 4)
        self.assertEqual(self.requested_pages(), [1, 2])

    def test_incomplete_or_shifted_pages_never_return_partial_results(self):
        bad_pages = (
            page(2, 3),
            page(2, 4, "C", "D"),
            page(1, 3, "C"),
            page(2, 3, ""),
        )
        for bad_page in bad_pages:
            with self.subTest(response=bad_page), self.assertLogs(
                level="WARNING"
            ):
                with self.assertRaises(crm.InconsistentPages):
                    self.extract(page(1, 3, "A", "B"), bad_page,
                                 page(1, 3, "A", "B"), bad_page)


def account(account_id):
    return {
        "account_id": account_id, "name": "Oak House",
        "parent_id": "", "parent_name": "",
        "billing_street": "7 Elm St", "billing_city": "Springfield",
        "billing_state": "MA", "billing_zip": "01103",
        "care_type": "Assisted Living", "status": "Active", "phone": "",
        "lifetime_revenue": 200, "outstanding_ar": 50,
        "chow_current_account": "", "duplicate_of_account": "", "note": "",
        "created_by_candidate": False, "updated_at": "2026-01-01",
    }


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE facilities AS SELECT 8 AS facility_id")
        crm.save_accounts(self.db, [account("A"), account("B")])

    def test_same_name_and_address_survive_two_loads(self):
        crm.save_accounts(self.db, [account("A"), account("B")])
        rows = self.db.execute("""
            SELECT account_id, billing_zip, parent_id, outstanding_ar
            FROM crm_accounts ORDER BY account_id
        """).fetchall()
        self.assertEqual(rows, [("A", "01103", "", 50), ("B", "01103", "", 50)])
        self.assertEqual(self.db.execute("SELECT * FROM facilities").fetchall(), [(8,)])

    def test_refresh_reflects_changes(self):
        crm.save_accounts(self.db, [dict(account("A"), name="New Name")])
        rows = self.db.execute("SELECT account_id, name FROM crm_accounts")
        self.assertEqual(rows.fetchall(), [("A", "New Name")])

    def test_partial_insert_rolls_back(self):
        before = list(self.db.iterdump())
        for bad_rows in (
            [], [account("C"), account("C")],
            [account("C"), dict(account("D"), outstanding_ar=None)],
        ):
            with self.assertRaises((ValueError, sqlite3.IntegrityError)):
                crm.save_accounts(self.db, bad_rows)
            self.assertEqual(list(self.db.iterdump()), before)
