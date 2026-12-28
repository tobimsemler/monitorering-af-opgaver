import unittest
from unittest.mock import patch
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

import main


CARD = """<app-task-card data-task-id="101">
  <a class="task-item" href="/platform/opgaver/syntetisk/101">
    <div class="title">Maling af en væg</div>
    <div><ui-icon name="location-05"></ui-icon><span>Greve</span></div>
    <span class="budget">1.500 kr.</span><span>{bids}</span>
    <span class="time-ago">10 min. siden</span>
  </a>
</app-task-card>"""
DETAIL = """<div class="task_status_bar"><span class="active">ÅBEN</span></div>
  <h1>Maling af en væg</h1>
  <app-task-details><div class="loc_details"><p class="details_body">Greve, 2670</p></div></app-task-details>
  <app-task-description-images><div class="description">
    <p>Lille væg på 8 m².</p><p>To lag maling.</p>
  </div></app-task-description-images>"""


class CollectorTests(unittest.TestCase):
    def test_public_ui_parsing_with_synthetic_pages(self):
        scenarios = [("2 bud", "3 bud", 3, True),
                     ("2 bud", "4 bud", 4, False),
                     ("4 bud", "3 kommentarer", 4, False),
                     ("2 kommentarer", "3 kommentarer", None, True)]
        for listing_bids, detail_bids, expected_bids, eligible in scenarios:
            with self.subTest(listing=listing_bids, detail=detail_bids):
                self.check_pages(listing_bids, detail_bids, expected_bids, eligible)

    def check_pages(self, listing_bids, detail_bids, expected_bids, eligible):
        requests = []
        with sync_playwright() as playwright:
            real_browser = playwright.chromium.launch(headless=True)

            class Page:
                def __init__(self):
                    self.page = real_browser.new_page()
                    self.page.route("**/*", self.handle)

                def handle(self, route):
                    path = urlparse(route.request.url).path
                    requests.append(path)
                    route.fulfill(status=200, content_type="text/html; charset=utf-8",
                                  body=(CARD.format(bids=listing_bids) if path == "/platform/opgaver"
                                        else DETAIL + CARD.format(bids=detail_bids)))

                def route(self, pattern, handler):
                    pass

                def __getattr__(self, name):
                    return getattr(self.page, name)

            class Browser:
                def new_page(self):
                    return Page()

                def close(self):
                    real_browser.close()

            class Chromium:
                def launch(self, **kwargs):
                    return Browser()

            class Context:
                chromium = Chromium()

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

            with patch("playwright.sync_api.sync_playwright", return_value=Context()), \
                    patch.object(main, "in_window", return_value=True):
                leads = main.collect({"max_cards": 30, "max_details": 8, "max_age_minutes": 1440})
            self.assertEqual(requests, ["/platform/opgaver", "/platform/opgaver/syntetisk/101"])
            self.assertEqual(len(leads), 1)
            self.assertEqual(leads[0].bids, expected_bids)
            self.assertEqual(leads[0].description, "Lille væg på 8 m².\nTo lag maling.")
            assessment = main.assess(leads[0], {"max_age_minutes": 1440})
            self.assertEqual(assessment is not None, eligible)
            if expected_bids == 3:
                self.assertEqual(assessment[0], 100)


if __name__ == "__main__":
    unittest.main()
