"""Examples from the sandbox plus edge cases that should stay distinct."""

import unittest

from normalize import (
    compare_phones, normalize_name, normalize_phone, normalize_street,
    normalize_zip,
)
from walk_normalization import address_key


class NormalizationTests(unittest.TestCase):
    def test_street_variants(self):
        for raw, expected in (
            ("1120 West Main Street", "1120 w main st"),
            (" 1120  W. Main ST. ", "1120 w main st"),
            ("4850 Northwest Sylvania Avenue", "4850 nw sylvania ave"),
            ("199 Barks Road West", "199 barks rd w"),
            ("3985 Broadway", "3985 broadway"),
            ("12 Westwood Avenue", "12 westwood ave"),
            ("45 St Lawrence Dr", "45 st lawrence dr"),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(normalize_street(raw), expected)
                self.assertEqual(normalize_street(expected), expected)

    def test_preserve_location_differences(self):
        for first, second in (
            ("1120 W Main St", "1120 E Main St"),
            ("1120 W Main St", "1121 W Main St"),
            ("10 Main St Suite 2", "10 Main St Suite 3"),
            ("10 Main St Suite 2", "10 Main St"),
            ("3313 Wilmington Pk", "3313 Wilmington Pike"),
            ("PO Box 517", "3156 W Prospect Rd"),
        ):
            with self.subTest(first=first):
                self.assertNotEqual(
                    normalize_street(first), normalize_street(second)
                )

    def test_name_variants(self):
        for web, crm in (
            ("Bellhaven Rehabilitation & Nursing of Grove City",
             "Bellhaven Rehab and Nursing of Grove City"),
            ("Bellhaven Healthcare Centre of Ashland",
             "Bellhaven Health Care Center of Ashland"),
            ("The Arbors at Bellhaven - Dayton", "Arbors at Bellhaven Dayton"),
        ):
            with self.subTest(web=web):
                self.assertEqual(normalize_name(web), normalize_name(crm))
                cleaned = normalize_name(web)
                self.assertEqual(cleaned, normalize_name(cleaned))

    def test_keep_different_operators(self):
        self.assertNotEqual(normalize_name("Bellhaven Shores of Erie"),
                            normalize_name("Harborview Shores of Erie"))

    def test_phone_formatting(self):
        self.assertEqual(normalize_phone("(734) 555-0136"), "7345550136")
        number = normalize_phone("+1 734.555.0136 ext. 42")
        self.assertEqual(number, "7345550136")
        self.assertNotEqual(normalize_phone("(330) 555-0191"), "7345550136")
        self.assertIsNone(normalize_phone("555-0100"))

    def test_phone_agreement_needs_two_usable_numbers(self):
        web = "(734) 555-0136"
        self.assertIs(compare_phones(web, "+1 734.555.0136 ext. 42"), True)
        self.assertIs(compare_phones(web, "(330) 555-0191"), False)
        for a, b in ((None, None), (web, None), ("", web),
                     ("invalid", "invalid"), ("555-0100", "   ")):
            with self.subTest(left=a, right=b):
                self.assertIsNone(compare_phones(a, b))

    def test_zip_as_text(self):
        self.assertEqual(normalize_zip("01103-1234"), "01103")
        self.assertNotEqual(normalize_zip("45626"), normalize_zip("45662"))
        self.assertIsNone(normalize_zip("1103"))

    def test_missing_values_cannot_form_an_address_key(self):
        for normalize in (
            normalize_name, normalize_phone, normalize_street, normalize_zip,
        ):
            self.assertIsNone(normalize(None))
            self.assertIsNone(normalize("   "))
        self.assertIsNone(address_key({"street": "", "zip": "48867"}, True))
        missing_zip = {"street": "1120 W Main St", "zip": None}
        self.assertIsNone(address_key(missing_zip, True))
