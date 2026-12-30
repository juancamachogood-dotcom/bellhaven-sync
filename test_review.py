"""Exercise the approval gate and billing SOP against a disposable CRM."""

from copy import deepcopy
from pathlib import Path
import unittest

from crm import save_accounts
from pipeline import PARENT
from review import connect, queue, decide, Conflict


def account(aid="old", **changes):
    row = dict(
        account_id=aid,
        name="The Oaks",
        parent_id="former",
        parent_name="Previous operator",
        billing_street="10 Oak Street",
        billing_city="Salem",
        billing_state="OH",
        billing_zip="44460",
        phone="3305550121",
        care_type="Assisted Living",
        status="Active",
        note="Keep me",
        lifetime_revenue=500,
        outstanding_ar=40,
        chow_current_account="",
        duplicate_of_account="",
        created_by_candidate=False,
        updated_at="2026-01-01",
    )
    return dict(row, **changes)


class FakeCRM:
    def __init__(self, rows):
        self.rows = {r["account_id"]: deepcopy(r) for r in rows}
        self.writes = []
        self.lose_create = self.fail_link = False

    def accounts(self):
        return deepcopy(list(self.rows.values()))

    def request(self, method, aid="", fields=None):
        if method != "GET":
            self.writes.append((method, aid, fields))
        if method == "POST":
            aid = "new"
            self.rows[aid] = account(
                aid,
                **fields,
                lifetime_revenue=0,
                outstanding_ar=0,
                created_by_candidate=True,
            )
            if self.lose_create:
                self.lose_create = False
                raise TimeoutError("Lost POST response")
        elif method == "PATCH":
            if self.fail_link:
                self.fail_link = False
                raise TimeoutError("Link failed")
            self.rows[aid].update(fields)
        return deepcopy(self.rows[aid])


class ReviewTests(unittest.TestCase):
    def setup_case(self, *accounts):
        self.db = connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript(
            Path(__file__).with_name("schema.sql").read_text()
        )
        self.db.executescript("""
            CREATE TABLE administrators (account_id TEXT, name TEXT);
            CREATE TABLE sync_info (id INTEGER, refreshed TEXT);
            INSERT INTO sync_info VALUES(1, 'now');
            INSERT INTO facilities VALUES
            (1, 'https://example.org/oaks', 'The Oaks', '10 Oak St', 'Salem',
             'OH', '44460', 1, '3305550121', NULL);
            INSERT INTO care_offerings VALUES(1,'Assisted Living');
            INSERT INTO facility_care_offerings VALUES(1,1);
        """)
        rows = [account("parent", name=PARENT, parent_id=""), *accounts]
        save_accounts(self.db, rows)
        self.api = FakeCRM(rows)

    def first(self):
        return queue(self.db)["pending"][0]

    def act(self, item, action="approve"):
        return decide(self.db, self.api, item["id"], action)

    def test_chow_and_no_repeat(self):
        self.setup_case(account())
        item = self.first()
        self.assertEqual(item["kind"], "CHOW")
        self.act(item)
        self.assertEqual(
            self.api.rows["old"], account(chow_current_account="new")
        )
        self.assertEqual(self.api.rows["new"]["parent_id"], "parent")
        self.assertEqual(
            self.api.writes[1],
            ("PATCH", "old", {"chow_current_account": "new"}),
        )
        with self.assertRaises(Conflict):
            self.act(item)
        self.assertFalse(queue(self.db)["pending"])
        self.assertEqual(len(self.api.writes), 2)

    def test_lost_response_or_failed_link_never_reposts(self):
        for flag in ("lose_create", "fail_link"):
            self.setup_case(account())
            setattr(self.api, flag, True)
            item = self.first()
            with self.assertRaises(TimeoutError):
                self.act(item)
            self.assertEqual(self.first()["state"], "applying")
            self.act(item, "retry")
            self.assertEqual([w[0] for w in self.api.writes].count("POST"), 1)
            self.assertEqual(
                self.api.rows["old"]["chow_current_account"], "new"
            )

    def test_either_zero_allows_direct_move(self):
        for revenue, ar in ((0, 15), (10, 0), (0, 0)):
            self.setup_case(
                account(lifetime_revenue=revenue, outstanding_ar=ar)
            )
            self.act(self.first())
            self.assertEqual(
                self.api.writes, [("PATCH", "old", {"parent_id": "parent"})]
            )

    def test_prevent_stale_billing_change(self):
        self.setup_case(account(outstanding_ar=0))
        item = self.first()
        self.api.rows["old"]["outstanding_ar"] = 50
        with self.assertRaises(Conflict):
            self.act(item)
        self.assertFalse(self.api.writes)

    def test_existing_successor_gets_link_only(self):
        self.setup_case(
            account(),
            account(
                "current",
                parent_id="parent",
                lifetime_revenue=0,
                outstanding_ar=0,
            ),
        )
        item = self.first()
        self.assertEqual(item["kind"], "Link current")
        self.act(item)
        self.assertEqual(
            self.api.writes,
            [("PATCH", "old", {"chow_current_account": "current"})],
        )
        self.assertEqual(
            self.api.rows["old"], account(chow_current_account="current")
        )
        self.assertFalse(queue(self.db)["pending"])

    def test_new_destination_appears_before_approval(self):
        self.setup_case(account())
        item = self.first()
        self.api.rows["new"] = account("new", parent_id="parent")
        with self.assertRaises(Conflict):
            self.act(item)
        self.assertFalse(self.api.writes)

    def test_rejection_survives_refresh(self):
        self.setup_case(account())
        item = self.first()
        self.act(item, "reject")
        save_accounts(self.db, self.api.accounts())
        self.assertFalse(queue(self.db)["pending"])
        self.assertFalse(self.api.writes)
        self.assertEqual(queue(self.db)["history"][0]["state"], "rejected")

    def test_create_and_verify(self):
        self.setup_case(
            account(
                name="Other",
                billing_street="10 Elm",
                phone="",
                billing_city="Other",
                billing_zip="44004",
            )
        )
        item = self.first()
        self.assertEqual(item["kind"], "Create")
        self.act(item)
        self.assertEqual(self.api.rows["new"]["name"], "The Oaks")
        self.assertFalse(queue(self.db)["pending"])

    def test_no_writes_for_unrecognized_action_or_id(self):
        self.setup_case(account())
        with self.assertRaises(Conflict):
            self.act(self.first(), "bulk")
        with self.assertRaises(Conflict):
            decide(self.db, self.api, "bogus", "approve")
        self.assertFalse(self.api.writes)
