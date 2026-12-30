"""Check preparation, scoring and the evidence behind each score."""

from dataclasses import replace
import unittest
from unittest.mock import patch

from matching import candidate_pairs, prepare_record, score_pair


class PairTests(unittest.TestCase):
    def test_prepare_once_and_reuse_across_pairs(self):
        site = dict(
            name="The Oaks",
            address="1120 W Main St",
            city="Grand Rapids",
            state="MI",
            zip="49503",
            phone=None,
        )
        account = dict(
            name="The Oaks",
            billing_street="1120 West Main Street",
            billing_city="  GRAND  RAPIDS ",
            billing_state="mi",
            billing_zip="49503-1234",
            phone="",
        )
        sites = [dict(site, facility_id=i) for i in (1, 2)]
        accounts = [dict(account, account_id=i) for i in ("A", "B", "C")]

        with patch("matching.prepare_record", wraps=prepare_record) as prepare:
            pairs = list(candidate_pairs(sites, accounts))
        self.assertEqual(prepare.call_count, 5)
        self.assertEqual(len(pairs), 6)
        facility, crm = pairs[0]
        self.assertIs(facility, pairs[1][0])
        self.assertIs(crm, pairs[3][1])
        self.assertEqual(crm.raw["billing_street"], "1120 West Main Street")
        self.assertEqual(crm.raw["billing_zip"], "49503-1234")
        self.assertEqual(crm.street, "1120 w main st")
        self.assertEqual(crm.city, facility.city)
        self.assertEqual(crm.state, facility.state)
        self.assertEqual(crm.zip, facility.zip)
        self.assertIsNone(crm.phone)


class ScoreTests(unittest.TestCase):
    def setUp(self):
        self.site = prepare_record(
            dict(
                name="The Oaks",
                address="1120 W Main St",
                city="Owosso",
                state="MI",
                zip="48867",
                phone="(734) 555-0136",
            )
        )
        self.crm = dict(
            account_id="A",
            name="Oaks",
            billing_street="1120 West Main St",
            billing_city="Owosso",
            billing_state="MI",
            billing_zip="48867",
            phone="7345550136",
            parent_id="old",
        )

    def test_weights_and_parent_independence(self):
        expected = dict(street=35, name=25, zip=15, city=10, phone=10, state=5)
        for parent in ("old", "Bellhaven", None):
            account = prepare_record(dict(self.crm, parent_id=parent))
            self.assertEqual(score_pair(self.site, account), (100, expected))

    def test_disagreement_and_missing_values(self):
        account = prepare_record(self.crm)
        changed = replace(account, zip="48876")
        score, points = score_pair(self.site, changed)
        self.assertEqual(score, 85)
        self.assertEqual(points["zip"], 0)
        for site, crm in (
            (self.site, replace(account, phone=None)),
            (replace(self.site, phone=None), account),
            (replace(self.site, phone=None), replace(account, phone=None)),
        ):
            score, points = score_pair(site, crm)
            self.assertEqual(score, 90)
            self.assertIsNone(points["phone"])

    def test_same_score_different_evidence(self):
        account = prepare_record(self.crm)
        po_box = replace(account, street="po box 517")
        same_address = replace(account, name="other", phone="3305550191")
        first, first_points = score_pair(self.site, po_box)
        second, second_points = score_pair(self.site, same_address)
        self.assertEqual((first, second), (65, 65))
        self.assertEqual(
            (first_points["street"], second_points["street"]), (0, 35)
        )


class ClassificationTests(unittest.TestCase):
    def test_boundaries_and_gap(self):
        from matching import classify

        for best, second, expected in [
            (85, 74, "Confident"),
            (84, None, "Manual review"),
            (60, 0, "Manual review"),
            (59, 40, "Unlikely"),
            (100, 90, "Manual review"),
            (100, 89, "Confident"),
            (65, 65, "Manual review"),
            (5, 5, "Manual review"),
            (0, 0, "Manual review"),
            (85, None, "Confident"),
        ]:
            with self.subTest(best=best, second=second):
                self.assertEqual(classify(best, second)[0], expected)
