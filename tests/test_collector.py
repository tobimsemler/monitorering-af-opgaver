import unittest
from unittest.mock import patch
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

import main


CARD = """<app-task-card data-task-id="101">
  <a class="task-item" href="/platform/opgaver/syntetisk/101">
    <div class="title">Maling af en væg</div>
    <div><ui-icon name="location-05"></ui-icon><span>Greve</span></div>
    <span class="budget">1.500 kr.</span><span>{bids} bud</span>
    <span class="time-ago">10 min. siden</span>
  </a>
</app-task-card>"""
LISTING = CARD.format(bids=2)
DETAIL = """<div class="task_status_bar"><span class="active">ÅBEN</span></div>
  <h1>Maling af en væg</h1>
  <app-task-details><div class="loc_details"><p class="details_body">Greve, 2670</p></div></app-task-details>
  <app-task-description-images><div class="description">
    <p>Lille væg på 8 m².</p><p>To lag maling.</p>
  </div></app-task-description-images>""" + CARD.format(bids=3)


class CollectorTests(unittest.TestCase):
    def test_public_ui_parsing_with_synthetic_pages(self):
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
                                  body=LISTING if path == "/platform/opgaver" else DETAIL)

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
            self.assertEqual(leads[0].bids, 3)
            self.assertEqual(leads[0].description, "Lille væg på 8 m².\nTo lag maling.")
            self.assertEqual(main.assess(leads[0], {"max_age_minutes": 1440, "max_area_m2": 50,
                                                    "max_budget_dkk": 10000})[0], 100)


if __name__ == "__main__":
    unittest.main()
