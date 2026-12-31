"""Offline Chromium checks. Install Playwright and Chromium or point CHROME to a local binary."""

from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import unittest
from urllib.parse import parse_qs, unquote, urlsplit

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
ORIGIN = "https://site.invalid/"
END = datetime(2027, 1, 1, 8, tzinfo=timezone.utc)
COURSE = "checkout.html?product=course#order"


class CheckoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pw = sync_playwright().start()
        cls.addClassCleanup(pw.stop)
        cls.browser = pw.chromium.launch(executable_path=os.getenv("CHROME"))
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.errors = []

    def tearDown(self):
        self.assertEqual(self.errors, [])

    def page(self, *, width=1280, scripts=True, block=None, zone="America/Los_Angeles"):
        context = self.browser.new_context(
            viewport={"width": width, "height": 844}, java_script_enabled=scripts,
            timezone_id=zone, service_workers="block",
        )
        self.addCleanup(context.close)

        def serve(route):
            url = route.request.url
            if not url.startswith(ORIGIN):
                if urlsplit(url).hostname != "www.youtube-nocookie.com":
                    self.errors.append(url)
                return route.abort()
            name = unquote(urlsplit(url).path.lstrip("/")) or "index.html"
            if name == block:
                return route.abort()
            path = (ROOT / name).resolve()
            if ROOT not in path.parents or not path.is_file():
                self.errors.append(name)
                return route.abort()
            route.fulfill(path=path)

        context.route("**/*", serve)
        page = context.new_page()
        page.set_default_timeout(6000)
        page.on("pageerror", lambda exc: self.errors.append(str(exc)))
        return page

    def check_plan(self, page, plan):
        course = plan == "course"
        self.assertTrue(page.locator("#planPicker").is_visible())
        self.assertTrue(page.locator("#emailOrder").is_hidden())
        self.assertEqual(page.locator("input:checked").get_attribute("value"), plan)
        self.assertEqual(page.inner_text("#productPrice"), "1,000" if course else "100")
        self.assertEqual(page.locator("#productSavings").is_visible(), course)
        if course:
            self.assertEqual(page.inner_text("#productSavings"), "$400 less than 14 individual lessons.")
        self.assertTrue(page.locator("#checkoutButton").is_hidden())
        self.assertTrue(page.locator("#checkoutButton").is_disabled())
        title = "14-Lesson C/C++ Course" if course else "Single C/C++ Lesson"
        self.assertEqual(page.inner_text("#productTitle"), title)
        self.check_inquiry(page.locator("#bookingEmail"), title)
        self.assertEqual(page.locator("[data-plan-switch]").evaluate_all(
            "(links) => links.map(a => a.href)"), [ORIGIN + "basic/checkout.html#" + plan] * 2)
        self.assertNotRegex(page.inner_text("body"), r"New Year|60% off|\$400(?! less)")

    def check_inquiry(self, link, title):
        address = urlsplit(link.get_attribute("href"))
        self.assertEqual(address.scheme, "mailto")
        self.assertEqual(address.path.lower(), "jacob.w.wood.cs@gmail.com")
        self.assertEqual(parse_qs(address.query)["subject"], [title + " inquiry"])

    def test_clock_independent_and_open_tabs(self):
        for zone in ["America/Los_Angeles", "Asia/Tokyo"]:
            page = self.page(zone=zone)
            # Observe reads without providing any payment URLs. Simulate an old cached sale helper.
            page.add_init_script("""window.COURSE_SALE = {isActive: () => true, salePrice: "400"};
                window.readKeys = [];
                let links;
                Object.defineProperty(window, 'CHECKOUT_LINKS', {
                  set(value) { links = new Proxy(value, {get(obj,key) {
                    window.readKeys.push(key); return obj[key];
                  }}); },
                  get() {return links;}
                });""")
            page.clock.install(time=END - timedelta(minutes=1))
            page.clock.pause_at(END - timedelta(milliseconds=1))
            page.goto(ORIGIN + COURSE)
            self.check_plan(page, "course")
            page.clock.run_for(1)
            self.check_plan(page, "course")
            for offset in (0, 1, 86400000):
                page.clock.set_system_time(END + timedelta(milliseconds=offset))
                page.reload()
                self.check_plan(page, "course")
            page.clock.set_system_time(END - timedelta(days=1))
            for key in ("single", "course"):
                page.locator(f"input[value={key}]").evaluate("radio => radio.click()")
                self.check_plan(page, key)
                self.assertEqual(page.evaluate("readKeys.at(-1)"), key)
            page.clock.set_system_time(END + timedelta(minutes=5))
            page.evaluate("""() => {
              window.dispatchEvent(new PageTransitionEvent("pageshow", {persisted: true}));
              document.dispatchEvent(new Event("visibilitychange"));
              window.dispatchEvent(new Event("focus"));
            }""")
            self.check_plan(page, "course")
            self.assertEqual(set(page.evaluate("readKeys")), {"course", "single"})

    def test_static_choices_when_scripts_unavailable(self):
        for scripts, block in [(False, None), (True, "checkout.js")]:
            page = self.page(width=390, scripts=scripts, block=block)
            page.goto(ORIGIN + COURSE)
            self.assertTrue(page.locator("#planPicker").is_hidden())
            self.assertTrue(page.locator("#emailOrder").is_visible())
            self.assertEqual(page.locator("input:visible").count(), 0)
            for product, price, title in [("single", "$100", "Single C/C++ Lesson"),
                                          ("course", "$1,000", "14-Lesson C/C++ Course")]:
                link = page.locator("#" + product + "Inquiry")
                self.assertTrue(link.is_visible())
                self.assertIn(price, link.inner_text())
                self.check_inquiry(link, title)
            self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), 390)

    def test_selection_round_trip(self):
        page = self.page(width=390)
        page.goto(ORIGIN + COURSE)
        for plan in ("single", "course"):
            page.locator(f"input[value={plan}]").check()
            self.check_plan(page, plan)
            self.assertTrue(page.url.endswith(f"?product={plan}#order"))
            page.locator("[data-plan-switch]").first.click()
            page.wait_for_url(ORIGIN + "basic/checkout.html#" + plan)
            self.assertEqual(page.locator(":target").get_attribute("id"), plan)
            page.locator(":target a").click()
            page.wait_for_url(ORIGIN + f"checkout.html?product={plan}#order")
            self.check_plan(page, plan)

    def test_bad_query_and_missing_configuration(self):
        page = self.page(block="checkout-config.js")
        for product in ("courseSale", "constructor", "unknown", ""):
            page.goto(ORIGIN + "checkout.html?product=" + product)
            self.check_plan(page, "single")
        page.goto(ORIGIN + COURSE)
        self.check_plan(page, "course")

    def test_site_and_checkout_destinations(self):
        paths = [*ROOT.glob("*.html"), *(ROOT / "basic").glob("*.html")]
        links = set()
        for width in (390, 1280):
            page = self.page(width=width)
            for path in paths:
                page.goto(ORIGIN + path.relative_to(ROOT).as_posix())
                self.assertNotRegex(page.inner_text("body"), r"New Year sale|60% off|\$400(?! less)")
                if path.name == "checkout.html":
                    self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), width)
                links.update(page.locator('a[href*="checkout.html"]').evaluate_all(
                    "(anchors) => anchors.map(a => a.href)"))
        self.assertIn(ORIGIN + COURSE, links)
        for url in sorted(links):
            page.goto(url)
            parts = urlsplit(url)
            if parts.fragment:
                self.assertEqual(page.locator(":target").count(), 1, url)
            if parts.path == "/checkout.html":
                self.check_plan(page, parse_qs(parts.query).get("product", ["single"])[0])
            else:
                self.assertIn("14-lesson course: $1,000 USD", page.inner_text("main"))
                self.assertEqual(page.locator("script").count(), 0)


if __name__ == "__main__":
    unittest.main()
