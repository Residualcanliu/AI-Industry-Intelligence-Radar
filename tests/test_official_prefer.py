"""同 URL 去重的取舍规则。

这一条规则决定了"官方原文"会不会被社区短帖顶掉，
之前 GPT-6.3 Astra 就是因为判错而整条丢失的，所以单独测。
"""

import unittest

from app.official import prefer_new


class PreferNewTest(unittest.TestCase):
    URL = "https://openai.com/index/x"

    def test_official_beats_community_even_if_shorter(self):
        # HN 帖链接就是原文地址，社区先到；官方必须能顶替
        self.assertTrue(prefer_new(self.URL, 78, self.URL, 192, "openai", "hn"))

    def test_community_never_beats_official(self):
        self.assertFalse(prefer_new(self.URL, 9000, self.URL, 78, "hn", "openai"))

    def test_longer_body_wins_between_communities(self):
        self.assertTrue(prefer_new(self.URL, 800, self.URL, 100, "qbitai", "hn"))

    def test_short_difference_does_not_flip(self):
        # 摘要长短抖动不该引起主条目切换
        self.assertFalse(prefer_new(self.URL, 120, self.URL, 100, "qbitai", "hn"))


if __name__ == "__main__":
    unittest.main()
