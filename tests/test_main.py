import json
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import main


CONFIG = json.loads((main.ROOT / "config.json").read_text(encoding="utf-8"))


def lead(**changes):
    base = main.Lead("handyhand:1", "Maling af en væg", "En lille væg på 8 m².",
                     "Greve, 2670", "1.500 kr.", 35, 2, "ÅBEN",
                     "https://handyhand.dk/platform/opgaver/test/1")
    return replace(base, **changes)


class LeadTests(unittest.TestCase):
    def test_timezone_gate_including_dst(self):
        for date, expected in [
            (datetime(2026, 1, 1, 6, 59, tzinfo=timezone.utc), False),
            (datetime(2026, 1, 1, 7, 0, tzinfo=timezone.utc), True),
            (datetime(2026, 1, 1, 20, 0, tzinfo=timezone.utc), False),
            (datetime(2026, 7, 1, 6, 0, tzinfo=timezone.utc), True),
            (datetime(2026, 7, 1, 19, 0, tzinfo=timezone.utc), False),
        ]:
            self.assertEqual(main.in_window(date), expected)

    def test_outside_window_never_collects(self):
        with patch.object(main, "in_window", return_value=False), \
                patch.object(main, "collect") as collect, \
                patch("sys.argv", ["main.py", "--dry-run"]):
            main.main()
        collect.assert_not_called()

    def test_bids_never_infer_comments_or_missing(self):
        self.assertEqual(main.parse_bids("3 bud"), 3)
        for text in ("3 kommentarer", "3 svar", "", "3 bud og 2 kommentarer"):
            self.assertIsNone(main.parse_bids(text))
        score, reasons = main.assess(lead(bids=None), CONFIG)
        self.assertEqual(score, 75)
        self.assertNotIn("højst 3 bud", reasons)
        self.assertEqual(main.assess(lead(bids=4), CONFIG)[0], 75)
        self.assertIn("mere end 3 bud", main.assess(lead(bids=4), CONFIG)[1])
        self.assertEqual(main.assess(lead(bids=3), CONFIG)[0], 100)

    def test_age_status_and_unknown_distance_fail_closed(self):
        self.assertEqual(main.parse_age("2 timer siden"), 120)
        self.assertIsNone(main.parse_age("for nylig"))
        for changes in ({"age_minutes": None}, {"age_minutes": 1441},
                        {"status": "LUKKET"}, {"status": "AFSAT"},
                        {"status": ""}, {"location": "Ukendt by"}):
            with self.subTest(changes=changes):
                self.assertIsNone(main.assess(lead(**changes), CONFIG))
        self.assertEqual(main.assess(lead(age_minutes=120), CONFIG)[0], 75)

    def test_approximate_places_and_region(self):
        for place in ("Greve", "Køge, 4600", "Bjæverskov", "Ringsted", "København, 2100",
                      "Hillerød", "Gilleleje", "Nordsjælland"):
            with self.subTest(place=place):
                self.assertIsNotNone(main.assess(lead(location=place), CONFIG))
        self.assertGreater(main.location_estimate("Gilleleje", CONFIG)[0], CONFIG["max_distance_km"])
        self.assertEqual(main.location_estimate("Nordsjælland", CONFIG), (None, True))
        self.assertIsNone(main.location_estimate("Ikke et kendt sted", CONFIG))
        config = {**CONFIG, "places": {**CONFIG["places"], "teststed": [56.2, 12.3]}}
        self.assertGreater(main.location_estimate("teststed", config)[0], 50)
        self.assertIsNone(main.assess(lead(location="teststed"), config))
        self.assertLess(main.location_estimate("Ringsted", CONFIG)[0], 50)
        self.assertIsNotNone(main.assess(lead(location="Greve, 9999"), CONFIG))
        self.assertIsNotNone(main.assess(lead(location="Gilleleje", bids=8, budget="200 kr."), CONFIG))
        self.assertIsNotNone(main.assess(lead(location="Ringsted", budget="Ukendt"), CONFIG))

    def test_scope_and_area(self):
        self.assertEqual(main.assess(lead(), CONFIG)[0], 100)
        for changes in ({"title": "Maling", "description": "Opgave på 15 m²"},
                        {"title": "Maling", "description": "Opgave med ukendt omfang"},
                        {"title": "Maling af hele huset"}):
            self.assertIsNone(main.assess(lead(**changes), CONFIG))
        self.assertEqual(main.assess(lead(budget="12.000 kr."), CONFIG)[0], 100)
        self.assertEqual(main.assess(lead(budget="Ukendt"), CONFIG)[0], 95)
        self.assertIsNotNone(main.assess(lead(description="En lille væg på 51 m²."), CONFIG))

    def test_dedupe_across_sources_and_dry_run_never_sends_or_saves(self):
        duplicate = lead(source_id="facebook:123", location="Greve",
                         title="MALING AF EN VÆG", description="En lille væg på 8 m²!")
        self.assertTrue(main.fingerprints(lead()) & main.fingerprints(duplicate))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "seen.json"
            path.write_text("[]", encoding="utf-8")
            with patch.object(main, "send_email") as send:
                counts = main.process([lead(), duplicate], CONFIG, set(), True, path)
            send.assert_not_called()
            self.assertEqual(counts["eligible"], 1)
            self.assertEqual(counts["duplicates"], 1)
            self.assertEqual(path.read_text(encoding="utf-8"), "[]")

    def test_only_hashes_saved_after_successful_send(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "seen.json"
            path.write_text("[]", encoding="utf-8")
            with patch.object(main, "send_email"):
                result = main.process([lead()], CONFIG, set(), False, path)
            self.assertEqual(result["sent"], 1)
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(len(data), 2)
            self.assertTrue(all(main.HASH_RE.fullmatch(value) for value in data))
            self.assertEqual(main.process([lead()], CONFIG, main.load_seen(path), True, path)["duplicates"], 1)

    def test_email_fields_and_contact_redaction(self):
        item = lead(description="Kontakt 12 34 56 78 eller navn@example.dk. Lille væg.")
        message = main.email_for(item, main.assess(item, CONFIG), CONFIG).get_content()
        for field in ("Titel:", "Beskrivelse:", "Sted:", "Budget:", "Alder:", "Bud:",
                      "Score: 100/100", "Link:"):
            self.assertIn(field, message)
        self.assertNotIn("12 34 56 78", message)
        self.assertNotIn("navn@example.dk", message)
        self.assertIn("ca. 0 km i luftlinje", message)
        region = lead(location="Nordsjælland")
        self.assertIn("afstand ukendt", main.email_for(region, main.assess(region, CONFIG), CONFIG).get_content())


if __name__ == "__main__":
    unittest.main()
