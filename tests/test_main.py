import json
import os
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
        self.assertIsNone(main.assess(lead(title="Maling af hele huset"), CONFIG))
        self.assertEqual(main.assess(lead(budget="12.000 kr."), CONFIG)[0], 100)
        self.assertEqual(main.assess(lead(budget="Ukendt"), CONFIG)[0], 95)
        self.assertIsNotNone(main.assess(lead(description="En lille væg på 51 m²."), CONFIG))

    def test_compound_painting_words_without_small_words(self):
        for title in ("Færdiggøring af maleropgave ved trappeopgang i villa",
                      "Sprøjtemaling af køkkenlåger", "Vægmaling i stue", "Loftmaling",
                      "Træmaling", "Malerarbejde", "Malerfirma søges", "Ommaling", "Bundmaling",
                      "Vinduer skal overmales"):
            with self.subTest(title=title):
                item = lead(title=title, description="Opgang i ejendom.", location="København")
                self.assertIsNotNone(main.assess(item, CONFIG))
        for title in ("Flytning af lampeudtag i loftet", "Tømning af loft", "Opsætning af smalle hylder",
                      "Normale hylder", "Ophængning af maleri", "Ophængning af malerier"):
            with self.subTest(title=title):
                self.assertIsNone(main.assess(lead(title=title, description="Hjælp søges."), CONFIG))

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

    def test_dispatch_live_respects_email_flag_and_explicit_dry_run(self):
        counts = {"examined": 0, "eligible": 0, "duplicates": 0, "sent": 0}
        for enabled, arguments, dry_run in (
            ("true", [], False), ("false", [], True), ("true", ["--dry-run"], True)
        ):
            with self.subTest(enabled=enabled, arguments=arguments), \
                    patch.dict(os.environ, {"GITHUB_EVENT_NAME": "workflow_dispatch",
                                            "EMAILS_ENABLED": enabled}), \
                    patch("sys.argv", ["main.py", *arguments]), \
                    patch.object(main, "in_window", return_value=True), \
                    patch.object(main, "load_seen", return_value=set()), \
                    patch.object(main, "collect", return_value=[]), \
                    patch.object(main, "collect_facebook", return_value=[]), \
                    patch.object(main, "process", return_value=counts) as process:
                main.main()
                self.assertEqual(process.call_args.args[3], dry_run)

    def test_successful_send_is_saved_before_later_failure(self):
        other = lead(source_id="handyhand:2", title="Maling af et loft")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "seen.json"
            path.write_text("[]", encoding="utf-8")
            with patch.object(main, "send_email", side_effect=[None, RuntimeError("failed")]):
                with self.assertRaises(RuntimeError):
                    main.process([lead(), other], CONFIG, set(), False, path)
            self.assertEqual(main.load_seen(path), main.fingerprints(lead()))

    def test_disabled_facebook_never_collects(self):
        counts = {"examined": 0, "eligible": 0, "duplicates": 0, "sent": 0}
        with patch("sys.argv", ["main.py", "--dry-run"]), \
                patch.object(main, "in_window", return_value=True), \
                patch.object(main, "load_seen", return_value=set()), \
                patch.object(main, "collect", return_value=[]), \
                patch.object(main, "collect_facebook") as facebook, \
                patch.object(main, "process", return_value=counts):
            main.main()
        self.assertFalse(CONFIG["facebook_enabled"])
        facebook.assert_not_called()

    def test_email_fields_and_contact_redaction(self):
        item = lead(description="Kontakt 12 34 56 78 eller navn@example.dk. Lille væg.")
        message = main.email_for(item, main.assess(item, CONFIG), CONFIG).get_content()
        for field in ("Titel:", "Beskrivelse:", "Lokation:", "Budget:", "Alder:", "Bud:",
                      "Score: 100/100", "Link:"):
            self.assertIn(field, message)
        self.assertNotIn("12 34 56 78", message)
        self.assertNotIn("navn@example.dk", message)
        self.assertIn("ca. 0 km i luftlinje", message)
        region = lead(location="Nordsjælland")
        self.assertIn("afstand ukendt", main.email_for(region, main.assess(region, CONFIG), CONFIG).get_content())

    def test_gmail_starttls_and_ssl_are_authenticated_before_sending(self):
        settings = {"SMTP_HOST": "smtp.example.test", "SMTP_USER": "sender@example.test",
                    "SMTP_PASSWORD": "fake-password", "SMTP_FROM": "sender@example.test",
                    "SMTP_TO": "recipient@example.test"}
        for port in ("587", "465"):
            with self.subTest(port=port), patch.dict(os.environ, {**settings, "SMTP_PORT": port}, clear=True), \
                    patch.object(main.smtplib, "SMTP") as plain, \
                    patch.object(main.smtplib, "SMTP_SSL") as secure:
                factory = plain if port == "587" else secure
                smtp = factory.return_value.__enter__.return_value
                main.send_test_email()
                if port == "587":
                    secure.assert_not_called()
                    self.assertEqual([entry[0] for entry in smtp.method_calls],
                                     ["starttls", "login", "send_message"])
                else:
                    plain.assert_not_called()
                    self.assertEqual([entry[0] for entry in smtp.method_calls], ["login", "send_message"])
                smtp.login.assert_called_once_with(settings["SMTP_USER"], settings["SMTP_PASSWORD"])
                message = smtp.send_message.call_args.args[0]
                self.assertIn("Testmail", message["Subject"])
                self.assertEqual(message["To"], settings["SMTP_TO"])

    def test_manual_test_email_does_not_collect_or_change_state(self):
        with patch("sys.argv", ["main.py", "--test-email"]), \
                patch.object(main, "send_test_email") as send, \
                patch.object(main, "collect") as collect, \
                patch.object(main, "save_seen") as save:
            main.main()
        send.assert_called_once_with()
        collect.assert_not_called()
        save.assert_not_called()

    def test_missing_password_does_not_open_smtp_connection(self):
        with patch.dict(os.environ, {"SMTP_HOST": "smtp.example.test"}, clear=True), \
                patch.object(main.smtplib, "SMTP") as smtp:
            with self.assertRaisesRegex(main.SMTPConfigurationError, "SMTP_PASSWORD"):
                main.send_test_email()
        smtp.assert_not_called()


if __name__ == "__main__":
    unittest.main()
