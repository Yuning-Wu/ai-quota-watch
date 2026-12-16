import unittest
from unittest.mock import Mock, patch

import watch
from news import google_preview, preview
from providers import codex_windows, google_windows, timestamp

NOW = timestamp("2026-01-01T00:00:00Z")
DAY = 86400
WEEK = NOW + DAY


class Alerts(unittest.TestCase):
    def test_weekly_windows(self):
        rows = [
            ("A", "weekly", 100, WEEK),
            ("B", "weekly", 12, WEEK + 1),
            ("C", "5h", 99, NOW + 3600),
            ("D", "weekly", 100, None),
            ("E", "weekly", 0, NOW),
        ]
        self.assertEqual(len(list(watch.weekly_alerts(rows, NOW))), 1)
        self.assertEqual(len(list(watch.weekly_alerts(rows, NOW + 1))), 2)

    def test_codex_primary_or_secondary(self):
        week = {"windowDurationMins": 10080, "usedPercent": 35, "resetsAt": WEEK}
        for slot in ("primary", "secondary"):
            rows = codex_windows({"rateLimitsByLimitId": {"codex": {slot: week}}})
            self.assertEqual(rows[0][1:], ("weekly", 65, WEEK))

    def test_google_group_with_no_date(self):
        buckets = [
            {
                "window": "weekly",
                "remaining_fraction": 0.4,
                "reset_time": "2026-01-02T00:00:00Z",
            },
            {"window": "5h", "remaining_fraction": 1},
        ]
        result = {
            "status": "SUCCESS",
            "command": {
                "name": "usage",
                "data": {"groups": [{"name": "Sample", "buckets": buckets}]},
            },
        }
        rows = google_windows(result)
        self.assertEqual(rows[0][1:], ("weekly", 40, WEEK))
        self.assertIsNone(rows[1][3])

    def test_expiry(self):
        credits = [
            {"id": str(i), "status": s, "expiresAt": e}
            for i, (s, e) in enumerate(
                [
                    ("available", NOW + 3 * DAY),
                    ("available", NOW + 3 * DAY + 1),
                    ("redeemed", WEEK),
                    ("available", None),
                    ("available", NOW),
                ]
            )
        ]
        info = watch.card_data(
            {"rateLimitResetCredits": {"credits": credits, "availableCount": 4}}
        )
        self.assertEqual(len(list(watch.card_alerts(info, NOW))), 1)
        self.assertEqual(len(list(watch.card_alerts(info, NOW + 1))), 2)
        with self.assertRaises(ValueError):
            watch.card_data({"rateLimitResetCredits": None})

    def test_delivery_retry_and_dedup(self):
        state = {}
        sender = Mock(side_effect=[OSError(), None, None])
        save = Mock()
        items = [("event", WEEK, "first")]
        self.assertFalse(watch.deliver(state, items, NOW, sender, save))
        for _ in range(2):
            self.assertTrue(watch.deliver(state, items, NOW, sender, save))
        self.assertEqual(sender.call_count, 2)
        self.assertEqual(save.call_count, 1)

    def test_no_prices_or_completed_events(self):
        date = "2026-01-01T00:00:00Z"
        post = {
            "at": date,
            "text": "Reset lands by 8pm PST.",
            "url": "https://x.com/thsottiaux/status/1",
        }
        feed = {"stale": False, "events": [], "fetched_at": date, "tweets": [post]}
        self.assertIn("12:00", preview(feed, NOW)[1])
        for text in [
            "Reset landed.",
            "Banked reset coming soon.",
            "No reset tomorrow.",
            "Maybe a reset tomorrow?",
        ]:
            post["text"] = text
            self.assertIsNone(preview(feed, NOW))
        feed["stale"] = True
        with self.assertRaises(ValueError):
            preview(feed, NOW)

    def test_google_announcement(self):
        date = "2026-01-01T00:00:00Z"
        event = {
            "announced_at": date,
            "status": "scheduled",
            "text": "Reset after launch",
            "source": {"url": "https://x.com/example/status/1"},
        }
        feed = {"meta": {"generated_at": date}, "data": {"scheduled_reset": event}}
        self.assertTrue(google_preview(feed, NOW))
        feed["data"]["latest_reset"] = {"announced_at": date}
        self.assertIsNone(google_preview(feed, NOW))

    def test_stale_schedule_cannot_silence_other_provider(self):
        state = {
            "quota": {
                "Antigravity": {
                    "at": NOW - 4000,
                    "value": {"rows": [("Sample", "weekly", 50, WEEK)]},
                }
            }
        }
        raw = {
            "rateLimits": {
                "primary": {
                    "usedPercent": 50,
                    "windowDurationMins": 10080,
                    "resetsAt": WEEK,
                }
            }
        }
        with (
            patch.object(watch, "codex_usage", return_value=raw),
            patch.object(watch, "google_usage", side_effect=OSError()),
            patch.object(watch, "SOURCES", {}),
            patch.object(watch, "save"),
            patch.object(watch, "send") as send,
        ):
            watch.check(state, NOW, True)
            self.assertEqual(send.call_count, 2)
            self.assertIn("无法复核", send.call_args_list[0].args[1])


if __name__ == "__main__":
    unittest.main()
