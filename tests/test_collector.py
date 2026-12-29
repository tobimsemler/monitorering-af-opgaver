import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
from urllib.parse import urlparse

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError, sync_playwright

import main


CARD = """<app-task-card data-task-id="101">
  <a class="task-item" href="https://handyhand.dk/platform/opgaver/syntetisk/101">
    <div class="title">Maling af en væg</div>
    <div><ui-icon name="location-05"></ui-icon><span>{location}</span></div>
    <span class="budget">1.500 kr.</span><span>{bids}</span>
    <span class="time-ago">10 min. siden</span>
  </a>
</app-task-card>"""
DETAIL = """<div class="task_status_bar"><span class="active">ÅBEN</span></div>
  <h1>Maling af en væg</h1>
  <app-task-details><div class="loc_details"><p class="details_body">{location}</p></div></app-task-details>
  <app-task-description-images><div class="description">
    <p>Lille væg på 8 m².</p><p>To lag maling.</p>
  </div></app-task-description-images>"""
FILTER = """
<button data-section="location">50 km fra København</button>
<input placeholder="Søg efter en by">
<button>Greve, Danmark</button>
<div role="slider" aria-label="Afstand" aria-valuetext="50 km" tabindex="0"></div>
<button id="apply">Vis 100 opgaver</button>
<script>
document.querySelector('[role=slider]').addEventListener('keydown', e => {
    if (e.key === 'ArrowRight') e.target.setAttribute('aria-valuetext', '75 km');
});
document.querySelector('#apply').addEventListener('click', () => {
    document.querySelector('[data-section=location]').textContent = '75 km fra Greve';
    const list = document.querySelector('.task_list');
    list.replaceChildren(list.firstElementChild.cloneNode(true));
    __PENDING_REQUEST__
});
</script>
"""
CONFIG = json.loads((main.ROOT / "config.json").read_text(encoding="utf-8"))


class CollectorTests(unittest.TestCase):
    def test_timeout_identifies_stage_without_exposing_source_text(self):
        with patch("playwright.sync_api.sync_playwright") as start, \
                patch.object(main, "in_window", return_value=True):
            page = start.return_value.__enter__.return_value.chromium.launch.return_value.new_page.return_value
            page.goto.side_effect = PlaywrightTimeoutError("private source text")
            with self.assertRaises(main.CollectionError) as raised:
                main.collect(CONFIG)
        self.assertIn("åbning af opgavelisten", str(raised.exception))
        self.assertNotIn("private source text", str(raised.exception))

    def test_public_ui_parsing_with_synthetic_pages(self):
        scenarios = [("2 bud", "3 bud", 3, True),
                     ("2 bud", "4 bud", 4, True),
                     ("4 bud", "3 kommentarer", 4, True),
                     ("2 kommentarer", "3 kommentarer", None, True)]
        for listing_bids, detail_bids, expected_bids, eligible in scenarios:
            with self.subTest(listing=listing_bids, detail=detail_bids):
                self.check_pages(listing_bids, detail_bids, expected_bids, eligible, "Greve")
        self.check_pages("4 bud", "5 bud", 5, True, "Ringsted")

    def test_collection_does_not_wait_for_unrelated_background_request(self):
        release = threading.Event()
        started = threading.Event()

        class PendingRequest(BaseHTTPRequestHandler):
            def do_GET(self):
                started.set()
                release.wait(15)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), PendingRequest)
        server.daemon_threads = True
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            self.check_pages("2 bud", "3 bud", 3, True, "Greve",
                             f"http://127.0.0.1:{server.server_port}/pending")
            self.assertTrue(started.wait(3))
        finally:
            release.set()
            server.shutdown()
            server.server_close()
            worker.join()

    def test_load_more_reaches_older_cards_behind_an_overlay(self):
        html = """<app-task-card>1</app-task-card>
          <button onclick="document.body.appendChild(document.createElement('app-task-card'))">
            Indlæs flere opgaver</button>
          <div style="position:fixed;inset:0">cookie</div>"""
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                page = browser.new_page()
                page.set_content(html)
                with patch.object(main, "in_window", return_value=True):
                    main.load_more(page, 3)
                self.assertEqual(page.locator("app-task-card").count(), 3)
            finally:
                browser.close()

    def test_filter_failure_still_opens_relevant_tenth_card(self):
        self.check_pages("6 bud", "6 bud", 6, True, "København", filter_fails=True)

    def check_pages(self, listing_bids, detail_bids, expected_bids, eligible, location, pending_url=None,
                    filter_fails=False):
        requests = []
        with sync_playwright() as playwright:
            real_browser = playwright.chromium.launch(headless=True)

            class Page:
                def __init__(self):
                    self.page = real_browser.new_page()
                    self.page.route("**/*", self.handle)

                def handle(self, route):
                    if urlparse(route.request.url).path == "/pending":
                        route.continue_()
                        return
                    path = urlparse(route.request.url).path
                    requests.append(path)
                    pending = f"fetch('{pending_url}').catch(() => {{}});" if pending_url else ""
                    filter_ui = FILTER.replace("__PENDING_REQUEST__", pending)
                    card = CARD.format(bids=listing_bids, location=location)
                    if filter_fails:
                        filter_ui = filter_ui.replace('id="apply"', 'id="apply" disabled')
                        card = "".join(card.replace("101", str(i)).replace("Maling af en væg", "Flytning")
                                       for i in range(102, 111)) + card.replace("Maling af en væg", "Spartling")
                    route.fulfill(status=200, content_type="text/html; charset=utf-8",
                                  body=(filter_ui +
                                        '<app-task-list><div class="task_list">' +
                                        card +
                                        '</div></app-task-list>'
                                        if path == "/platform/opgaver"
                                        else DETAIL.format(location=location) +
                                        CARD.format(bids=detail_bids, location=location)))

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

            listing = pending_url.replace("/pending", "/platform/opgaver") if pending_url else main.LISTING
            with patch("playwright.sync_api.sync_playwright", return_value=Context()), \
                    patch.object(main, "in_window", return_value=True), \
                    patch.object(main, "LISTING", listing):
                leads = main.collect(CONFIG)
            self.assertEqual(requests.count("/platform/opgaver"), 2 if filter_fails else 1)
            self.assertEqual([path for path in requests if path != "/platform/opgaver"],
                             ["/platform/opgaver/syntetisk/101"])
            self.assertEqual(len(leads), 1)
            self.assertEqual(leads[0].bids, expected_bids)
            self.assertEqual(leads[0].description, "Lille væg på 8 m².\nTo lag maling.")
            assessment = main.assess(leads[0], CONFIG)
            self.assertEqual(assessment is not None, eligible)
            if expected_bids == 3:
                self.assertEqual(assessment[0], 100)


if __name__ == "__main__":
    unittest.main()
