import json
import unittest
from datetime import datetime
from unittest.mock import patch

from playwright.sync_api import sync_playwright

import main


CONFIG = json.loads((main.ROOT / "config.json").read_text(encoding="utf-8"))
NOW = datetime(2026, 12, 28, 20, 30, tzinfo=main.ZONE)
URL = "https://www.facebook.com/groups/haandvaerkertilbud/posts/123/"


def item(body="En væg skal males", age="15 min.", shared=False, url=URL):
    return {"body": body, "age": age, "shared": shared, "url": url}


class FacebookTests(unittest.TestCase):
    def test_age_and_location_and_explicit_fields(self):
        self.assertEqual(main.facebook_age("2 t.", NOW), 120)
        self.assertEqual(main.facebook_age("Mandag den 28. december 2026 kl. 18.13", NOW), 137)
        self.assertIsNone(main.facebook_age("i går", NOW))
        post = main.facebook_leads([item("Maling af væg i Greve. Budget: 1.500 kr. 4 bud.")],
                                   CONFIG, NOW)[0]
        self.assertEqual((post.location, post.budget, post.bids), ("Greve", "1.500 kr.", 4))
        self.assertEqual(post.url, URL)
        self.assertIsNotNone(main.assess(post, CONFIG))
        self.assertIn(URL, main.email_for(post, main.assess(post, CONFIG), CONFIG).get_content())

    def test_unknown_location_and_false_positives(self):
        posts = main.facebook_leads([item("Maling af en væg. 7 kommentarer")], CONFIG, NOW)
        self.assertEqual(posts[0].location, "Ukendt")
        self.assertIsNone(posts[0].bids)
        self.assertIsNotNone(main.assess(posts[0], CONFIG))
        self.assertIn("Lokation: Ukendt", main.email_for(posts[0], main.assess(posts[0], CONFIG), CONFIG).get_content())
        self.assertEqual(main.facebook_leads([item("Tømning af loft")], CONFIG, NOW), [])
        self.assertIsNone(main.assess(main.facebook_leads([item("Maling i Gilleleje")], CONFIG, NOW)[0], CONFIG))
        self.assertIsNone(main.assess(main.facebook_leads([item("Maling i Greve og Gilleleje")], CONFIG, NOW)[0], CONFIG))
        self.assertIsNone(main.assess(main.facebook_leads([item("Maling", age="2 d.")], CONFIG, NOW)[0], CONFIG))

    def test_rejects_shares_unknown_age_and_untrusted_urls(self):
        for entry in (item(shared=True), item(age="ukendt"), item(url="https://evil.test/groups/haandvaerkertilbud/posts/123/")):
            self.assertEqual(main.facebook_leads([entry], CONFIG, NOW), [])

    def test_dom_uses_post_body_not_author_or_comments(self):
        html = f"""<div role="article" aria-posinset="1">
          <h3>Forfatternavn</h3><a href="{URL}?tracking=1" aria-label="15 min.">15 min.</a>
          <div data-ad-rendering-role="story_message">En væg skal males</div>
          <div role="article"><div data-ad-rendering-role="story_message">Kommentar 99 bud</div></div>
        </div>
        <div role="article" aria-posinset="2">
          <h3>En person har delt et opslag</h3><a href="{URL.replace('123', '456')}" aria-label="2 t.">2 t.</a>
          <div data-ad-rendering-role="story_message">Maling af loft</div>
        </div>"""
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                page = browser.new_page()
                page.set_content(html)
                items = main.facebook_items(page, 10)
            finally:
                browser.close()
        self.assertEqual(len(items), 2)
        leads = main.facebook_leads(items, CONFIG, NOW)
        self.assertEqual(len(leads), 1)
        self.assertEqual(leads[0].description, "En væg skal males")
        self.assertIsNone(leads[0].bids)

    def test_cross_source_content_hash(self):
        body = "En lille væg skal males i Greve og opgaven kan udføres snarest muligt."
        facebook = main.facebook_leads([item(body)], CONFIG, NOW)[0]
        handyhand = main.Lead("handyhand:1", "Maling af væg", body, "Greve, 2670", "", 15, None,
                              "ÅBEN", "https://handyhand.dk/platform/opgaver/test/1")
        self.assertTrue(main.fingerprints(facebook) & main.fingerprints(handyhand))

    def test_source_failure_does_not_expose_exception(self):
        from playwright.sync_api import Error
        with patch("playwright.sync_api.sync_playwright", side_effect=Error("private post")), \
                patch.object(main, "in_window", return_value=True), \
                patch("sys.stderr") as stderr:
            self.assertEqual(main.collect_facebook(CONFIG), [])
        self.assertNotIn("private post", "".join(str(call) for call in stderr.write.call_args_list))


if __name__ == "__main__":
    unittest.main()
