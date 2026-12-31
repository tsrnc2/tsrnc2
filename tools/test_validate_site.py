"""Regression probes for the static post-sale site. Only temporary copies are mutated."""

import contextlib
from datetime import timedelta
import io
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import validate_site as site


class PublicationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name) / "copy"
        shutil.copytree(site.ROOT, cls.root, ignore=shutil.ignore_patterns(".git", "__pycache__", ".venv"))

    def validate(self, offset=0, publication=True):
        output = io.StringIO()
        now = site.SALE_END + timedelta(milliseconds=offset)
        with patch.object(site, "ROOT", self.root), patch.object(site, "datetime") as clock, \
                contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            clock.now.return_value = now
            result = site.main(publication=publication)
        return result, output.getvalue()

    def probe(self, name, old, new, message):
        path = self.root / name
        source = path.read_text(encoding="utf-8")
        self.assertIn(old, source)
        try:
            path.write_text(source.replace(old, new, 1), encoding="utf-8")
            code, report = self.validate()
            self.assertEqual(code, 1, report)
            self.assertIn(message, report)
        finally:
            path.write_text(source, encoding="utf-8")

    def test_cutoff(self):
        self.assertEqual(site.SALE_END.isoformat(), "2027-01-01T08:00:00+00:00")
        self.assertEqual(self.validate(-1, publication=False)[0], 0)
        self.assertEqual(self.validate(-1)[0], 1)
        for offset in (0, 1, 1000, 86400000):
            with self.subTest(offset=offset):
                code, report = self.validate(offset)
                self.assertEqual(code, 0, report)
                self.assertIn("21 HTML pages", report)

    def test_json_ld_sale_variants(self):
        for price in ['"400"', '400', '400.0', 'null', 'true']:
            with self.subTest(price=price):
                self.probe("index.html", '"price":"1000"', '"price": ' + price, "wrong Course offer")

    def test_structured_currency_expiration_single_and_syntax(self):
        for old, new, message in [
            ('"priceCurrency":"USD"', '"priceCurrency":"EUR"', "wrong Course offer"),
            ('"category":"Paid"', '"priceValidUntil":"2026-12-31"', "wrong Course offer"),
            ('"price":"100"', '"price":"1000"', "wrong Service offer"),
            ('"@graph":[', '"@graph":{', "invalid JSON-LD"),
            ('"@type":"Course"', '"@type":"Other"', "unexpected JSON-LD offer"),
        ]:
            with self.subTest(change=new):
                self.probe("index.html", old, new, message)

    def test_labels_not_tokens(self):
        self.probe("basic/checkout.html", "14-lesson course: $1,000 USD",
                   "14-lesson course: $400 USD", "basic/checkout.html: expected")
        self.probe("index.html", 'class="price">$1,000', 'class="price">$1,000.99', "expected")
        self.probe("checkout.html", 'id="courseAmount">1,000', 'id="courseAmount">100', "expected")
        self.probe("checkout.html", "$400 less than 14", "$100 less than 14", "incorrect package savings")
        self.probe("basic/course.html", "course is $1,000", "course is $999", "expected")

    def test_metadata_and_sale_residue(self):
        self.probe("checkout.html", "course for $1,000 with", "course for $100 with", "wrong description")
        self.probe("index.html", "full course is $1,000", "full course is $999", "wrong og:description")
        self.probe("space-profiteer-privacy.html", "</body>", "<p>NEW Year <b>sale</b></p></body>",
                   "expired sale copy")
        self.probe("basic/watch.html", "</body>", "<p>Course &#36;400</p></body>", "expired sale copy")
        self.probe("watch.html", "<body>", "<body data-sale-on>", "expired sale attribute")

    def test_checkout_fallback_and_links(self):
        self.probe("checkout.html", 'id="planPicker" hidden', 'id="planPicker"', "unsafe static fallback")
        self.probe("checkout.html", "subject=14-Lesson", "subject=Single", "wrong course inquiry")
        self.probe("index.html", "?product=course", "?product=courseSale", "invalid checkout product")
        self.probe("basic/checkout.html", "#order", "#gone", "broken fragment")
        self.probe("checkout.js", "paymentURL(selected)", 'paymentURL("courseSale")', "retired sale logic")

    def test_space_profiteer_is_fully_checked(self):
        self.probe("space-profiteer-privacy.html", "onrender.com/space-profiteer-privacy.html",
                   "onrender.com/other.html", "wrong canonical")
        self.probe("space-profiteer-privacy.html", "</body>", '<input name="cc-number"></body>',
                   "local payment/card input")


if __name__ == "__main__":
    unittest.main()
