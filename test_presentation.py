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
        self.assertIn("周期 | 剩余 | 刷新时间", text)
        self.assertIn("周额度 | 72% | 01/01 09:00", text)
        self.assertIn("周 / 5 小时 | 100% | 待定", text)
        self.assertEqual(text.count("Gemini"), 1)
        self.assertEqual(text.count("Claude / GPT"), 1)
        self.assertEqual(text.count("暂无临时刷新预告"), 1)

    def test_no_false_all_clear(self):
        text = digest({}, None, NOW, issues=["Antigravity 公开预告"])
        self.assertNotIn("暂无", text)
        self.assertNotIn("0 张", text)
        self.assertIn("暂不可用", text)

    def test_deadlines(self):
        self.assertIn("剩余 | 92.45%", weekly_message("Gemini", 92.45, NOW))
        self.assertIn("https://chatgpt.com/settings/usage", credit_message(NOW))
