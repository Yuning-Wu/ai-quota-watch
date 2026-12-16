"""Simulate feed outages without a real token or any network requests."""

import json
import unittest
from email.utils import formatdate
from unittest.mock import Mock, patch

import fallback as fb
import watch

NOW = 1800000000
BOTH = {"Codex", "Antigravity"}


class Outage(unittest.TestCase):
    def setUp(self):
        self.state = {}
        self.sender = Mock()
        self.persist = Mock()
        auth = patch.object(fb, "token", return_value="fixture")
        self.auth = auth.start()
        self.addCleanup(auth.stop)
        lookup = patch.object(fb, "search", return_value=[])
        self.lookup = lookup.start()
        self.addCleanup(lookup.stop)

    def poll(self, seconds, names=BOTH):
        now = NOW + seconds

        def notify(events):
            return watch.deliver(self.state, events, now, self.sender, self.persist)

        result = fb.handle(self.state, names, now, self.persist, notify)
        self.state = json.loads(json.dumps(self.state))
        return result

    def test_limit_survives_restarts_and_does_not_renew(self):
        for elapsed in range(0, fb.DAY, 300):
            self.poll(elapsed)
        self.assertEqual(self.lookup.call_count, 24)
        self.assertEqual(self.sender.call_count, 1)
        self.poll(fb.DAY)
        self.poll(5 * fb.DAY)
        self.assertEqual(self.lookup.call_count, 24)
        self.assertEqual(self.sender.call_count, 2)
        self.assertIn("24 小时", self.sender.call_args.args[1])
        self.poll(6 * fb.DAY, set())
        self.assertNotIn("outage", self.state)

    def test_partial_and_full_recovery(self):
        self.poll(0)
        self.poll(3600, {"Codex"})
        self.lookup.assert_called_with({"Codex"}, "fixture")
        self.poll(3900, set())
        self.poll(4200, {"Antigravity"})
        self.assertEqual(self.lookup.call_count, 2)
        self.poll(7200, {"Antigravity"})
        self.assertEqual(self.lookup.call_count, 3)
        self.poll(7500, set())
        self.poll(fb.DAY + 4200, set())
        self.assertEqual(self.sender.call_count, 2)

    def test_no_secret_and_24h_reminder(self):
        self.auth.side_effect = ValueError()
        self.poll(0)
        self.poll(300)
        self.poll(fb.DAY)
        self.poll(fb.DAY + 300)
        self.lookup.assert_not_called()
        self.assertEqual(self.sender.call_count, 2)

    def test_timeout_and_retry(self):
        def timeout(*_args):
            self.assertEqual(self.state["next_paid"], NOW + 3600)
            self.persist.assert_called_with(self.state)
            raise TimeoutError

        self.lookup.side_effect = timeout
        self.poll(0)
        self.poll(3599)
        self.assertEqual(self.lookup.call_count, 1)
        self.assertEqual(self.sender.call_count, 2)
        self.lookup.side_effect = None
        self.poll(3600)
        self.assertNotIn("error", self.state["outage"])

    def test_notification_retries_without_paid_retry(self):
        self.sender.side_effect = [OSError(), None]
        self.assertFalse(self.poll(0))
        self.assertTrue(self.poll(300))
        self.assertEqual(self.lookup.call_count, 1)
        self.assertEqual(self.sender.call_count, 2)

    def test_account_outage_and_empty_feed_do_not_trigger_apify(self):
        with (
            patch.object(watch, "codex_usage", side_effect=OSError()),
            patch.object(watch, "google_usage", side_effect=OSError()),
            patch.object(watch, "get_feed", return_value={}),
            patch.object(
                watch, "SOURCES", {"Codex": ("url", lambda *_: None, "credit")}
            ),
            patch.object(watch, "save"),
        ):
            watch.check(self.state, NOW, True)
        self.lookup.assert_not_called()
        self.auth.assert_not_called()

    def test_real_feed_failure_and_preview_only(self):
        with (
            patch.object(watch, "codex_usage", side_effect=OSError()),
            patch.object(watch, "google_usage", side_effect=OSError()),
            patch.object(watch, "get_feed", side_effect=TimeoutError),
            patch.object(watch, "save"),
            patch.object(watch, "send"),
        ):
            watch.check({}, NOW)
            self.lookup.assert_not_called()
            watch.check(self.state, NOW, True)
        self.lookup.assert_called_once_with(BOTH, "fixture")

    def test_both_providers_one_request_and_dedupe(self):
        def post(user, number, text):
            return {
                "url": f"https://x.com/{user}/status/{number}",
                "text": text,
                "createdAt": formatdate(NOW - 120),
            }

        self.lookup.return_value = [
            post("thsottiaux", 1, "Reset coming soon."),
            post("_mohansolo", 2, "Will issue a reset after the change."),
            post("unknown", 3, "Reset coming soon."),
            post("GoogleAIDevs", 4, "Reset tomorrow for AI Studio."),
        ]
        self.poll(0)
        self.poll(3600)
        self.assertEqual(self.sender.call_count, 3)
        self.assertEqual(self.lookup.call_count, 2)
        self.assertNotIn("fixture", json.dumps(self.state))


class Request(unittest.TestCase):
    @patch.object(fb, "HTTPSConnection")
    def test_price_and_query(self, client):
        conn = client.return_value
        conn.getresponse.return_value.status = 201
        conn.getresponse.return_value.read.return_value = b"[]"
        self.assertEqual(fb.search(BOTH, "fixture"), [])
        conn.request.assert_called_once()
        url = conn.request.call_args.args[1]
        self.assertIn("maxTotalChargeUsd=0.016", url)
        self.assertNotIn("fixture", url)
        body = json.loads(conn.request.call_args.kwargs["body"])
        self.assertEqual(len(body["searchTerms"]), 1)
        self.assertIn("from:thsottiaux", body["searchTerms"][0])
        self.assertIn("from:_mohansolo", body["searchTerms"][0])
