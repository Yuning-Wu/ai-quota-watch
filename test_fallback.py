"""Simulate feed outages without a real token or any network requests."""

import json
import unittest
from email.utils import formatdate
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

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

    def poll(self, seconds, names=BOTH, *, deferred=()):
        now = NOW + seconds

        def notify(events):
            return watch.deliver(self.state, events, now, self.sender, self.persist)

        result = fb.handle(
            self.state, names, now, self.persist, notify, deferred=deferred
        )
        self.state = json.loads(json.dumps(self.state))
        return result

    def first_two(self, names=BOTH):
        self.poll(-600, names)
        self.poll(-300, names)
        self.sender.assert_not_called()
        self.auth.assert_not_called()
        self.lookup.assert_not_called()
        self.assertNotIn("outage", self.state)

    def test_success_resets_only_that_feed(self):
        self.poll(0, {"Codex"})
        self.poll(300)
        self.poll(600, {"Antigravity"})
        self.assertEqual(self.state["feed_streaks"], {"Antigravity": 2})
        self.sender.assert_not_called()
        self.lookup.assert_not_called()
        self.poll(900)
        self.lookup.assert_called_once_with({"Antigravity"}, "fixture")
        self.assertEqual(self.state["outage"]["since"], NOW + 900)
        self.poll(1200, {"Codex"})
        self.assertNotIn("outage", self.state)
        self.assertEqual(self.state["feed_streaks"], {"Codex": 2})
        self.poll(1500, set())
        self.assertEqual(self.state["feed_streaks"], {})

    def test_retry_after_is_not_a_failed_attempt(self):
        self.poll(0)
        self.poll(300, deferred=BOTH)
        self.poll(600, deferred=BOTH)
        self.poll(900)
        self.lookup.assert_not_called()
        self.sender.assert_not_called()
        self.poll(1200, deferred={"Codex"})
        self.lookup.assert_called_once_with({"Antigravity"}, "fixture")
        self.poll(1500, deferred=BOTH)
        self.assertEqual(self.state["outage"]["sources"], ["Antigravity"])
        self.assertEqual(self.sender.call_count, 1)

    def test_second_feed_qualifies_without_an_extra_paid_call(self):
        self.first_two({"Codex"})
        self.poll(0, {"Codex"})
        self.poll(300)
        self.poll(600)
        self.assertEqual(self.sender.call_count, 1)
        self.assertEqual(self.state["outage"]["sources"], ["Codex"])
        self.poll(900)
        self.poll(1200)
        self.assertEqual(self.sender.call_count, 2)
        self.assertIn("Antigravity", self.sender.call_args.args[1])
        self.assertEqual(self.state["outage"]["since"], NOW)
        self.lookup.assert_called_once_with({"Codex"}, "fixture")
        self.poll(3600)
        self.lookup.assert_called_with(BOTH, "fixture")
        self.assertEqual(self.lookup.call_count, 2)
        self.poll(3900, {"Antigravity"})
        self.assertEqual(self.sender.call_count, 2)

    def test_short_notice_and_recovery(self):
        self.first_two({"Antigravity"})
        self.poll(0, {"Antigravity"})
        self.assertEqual(
            self.sender.call_args.args[1],
            "免费预告连续 3 次查询失败\n影响范围 | Antigravity\nApify 补查 | 每小时最多 1 次",
        )
        self.poll(300, set())
        self.assertNotIn("outage", self.state)
        self.lookup.assert_called_once()

    def test_log_category_never_includes_request_or_response(self):
        self.assertEqual(
            watch.feed_error(HTTPError("private", 503, "body", {}, None)), "HTTP 503"
        )
        self.assertEqual(
            watch.feed_error(URLError(TimeoutError("private"))), "TimeoutError"
        )
        self.assertEqual(watch.feed_error(ValueError("private")), "ValueError")

    def test_limit_survives_restarts_and_does_not_renew(self):
        self.first_two()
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
        self.first_two()
        self.poll(0)
        self.poll(3600, {"Codex"})
        self.lookup.assert_called_with({"Codex"}, "fixture")
        self.poll(3900, set())
        self.poll(4200, {"Antigravity"})
        self.poll(4500, {"Antigravity"})
        self.poll(4800, {"Antigravity"})
        self.assertEqual(self.lookup.call_count, 2)
        self.poll(7200, {"Antigravity"})
        self.assertEqual(self.lookup.call_count, 3)
        self.poll(7500, set())
        self.poll(fb.DAY + 4200, set())
        self.assertEqual(self.sender.call_count, 2)

    def test_no_secret_and_24h_reminder(self):
        self.first_two()
        self.auth.side_effect = ValueError()
        self.poll(0)
        self.poll(300)
        self.poll(fb.DAY)
        self.poll(fb.DAY + 300)
        self.lookup.assert_not_called()
        self.assertEqual(self.sender.call_count, 2)

    def test_timeout_and_retry(self):
        self.first_two()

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
        self.first_two()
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
            patch.object(watch, "send") as send,
        ):
            watch.check(self.state, NOW)
            self.assertNotIn("feed_streaks", self.state)
            watch.check(self.state, NOW + 300, True)
            watch.check(self.state, NOW + 600, True)
            send.assert_not_called()
            self.lookup.assert_not_called()
            watch.check(self.state, NOW + 900, True)
            send.assert_called_once()
        self.lookup.assert_called_once_with(BOTH, "fixture")

    def test_both_providers_one_request_and_dedupe(self):
        self.first_two()

        def post(user, number, text):
            return {
                "username": user,
                "id": str(number),
                "full_text": text,
                "created_at": formatdate(NOW - 120),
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
    def test_native_tweet_url_and_retweet_filter(self):
        item = {
            "created_at": "Thu Jan 01 00:00:00 +0000 2026",
            "username": "@ThSottiaux",
            "id": 123,
            "text": "Reset coming soon.",
        }
        now = 1767225600
        result = fb.announcements([item], BOTH, now)
        self.assertEqual(result[0][0], "https://x.com/thsottiaux/status/123")
        item["is_retweet"] = True
        self.assertEqual(fb.announcements([item], BOTH, now), [])

    @patch.object(fb, "HTTPSConnection")
    def test_price_and_query(self, client):
        conn = client.return_value
        conn.getresponse.return_value.status = 201
        conn.getresponse.return_value.read.return_value = b"[]"
        self.assertEqual(fb.search(BOTH, "fixture"), [])
        conn.request.assert_called_once()
        url = conn.request.call_args.args[1]
        self.assertIn("scrape.badger~twitter-tweets-scraper", url)
        self.assertIn("maxTotalChargeUsd=0.006", url)
        self.assertNotIn("fixture", url)
        body = json.loads(conn.request.call_args.kwargs["body"])
        self.assertEqual(body["mode"], "Advanced Search")
        self.assertEqual(body["query_type"], "Latest")
        self.assertEqual(body["max_results"], 40)
        self.assertIn("from:thsottiaux", body["query"])
        self.assertIn("from:_mohansolo", body["query"])
