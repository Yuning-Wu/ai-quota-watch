import unittest

from presentation import credit_message, digest, weekly_message

NOW = 1767225600


class Display(unittest.TestCase):
    def test_summary(self):
        groups = {
            "Codex": [("ChatGPT / Codex", "weekly", 72, NOW + 3600)],
            "Antigravity": [
                ("Antigravity · Gemini Models", p, 92.45, NOW + 3600)
                for p in ("weekly", "5h")
            ]
            + [
                ("Antigravity · Claude and GPT models", p, 100, None)
                for p in ("weekly", "5h")
            ],
        }
        text = digest(groups, {"count": 0, "cards": []}, NOW)
        self.assertIn("模型 | 周剩余 | 下次刷新", text)
        self.assertIn("Codex | 72% | 01/01 09:00", text)
        self.assertIn("Claude / GPT | 100% | 时间未知", text)
        self.assertEqual(text.count("Gemini"), 1)
        self.assertEqual(text.count("Claude / GPT"), 1)
        self.assertNotIn("5 小时", text)
        self.assertIn("官方刷新预告 | 暂未发现额外刷新", text)
        self.assertIn("Codex 重置卡 | 可用 0 张", text)

    def test_short_window_is_never_a_weekly_balance(self):
        text = digest({"Google": [("Gemini", "5h", 99.89, NOW)]}, None, NOW)
        self.assertNotIn("99.89%", text)
        self.assertIn("暂时无法读取周额度", text)
        self.assertIn("Codex 重置卡 | 暂时无法查询", text)

    def test_announcement_and_expiry(self):
        url = "https://x.com/example/status/1"
        text = digest(
            {},
            {"count": 2, "cards": [("a", NOW + 7200), ("b", NOW + 3600)]},
            NOW,
            signals=[("Codex · 即将刷新", url)],
            issues=["Antigravity 公开预告"],
        )
        self.assertIn("官方刷新预告 | Codex · 即将刷新", text)
        self.assertIn(url, text)
        self.assertIn("Antigravity 预告源暂不可用", text)
        self.assertNotIn("暂未发现", text)
        self.assertIn("Codex 重置卡 | 可用 2 张 · 最早到期 01/01 09:00", text)

    def test_no_false_all_clear(self):
        text = digest({}, None, NOW, issues=["Antigravity 公开预告"])
        self.assertNotIn("暂无", text)
        self.assertNotIn("0 张", text)
        self.assertIn("暂不可用", text)

    def test_deadlines(self):
        self.assertIn("剩余 | 92.45%", weekly_message("Gemini", 92.45, NOW))
        self.assertIn("https://chatgpt.com/settings/usage", credit_message(NOW))
