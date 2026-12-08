"""规范化工具的单元测试。

为什么这三条必须有测试：
  - normalize_url 决定"重复率 < 5%"这个简历指标是否可信
  - fix_timestamp 决定时间线是否正序（D1 实测 InfoQ 超前 8 小时）
  - simhash64 决定跨源近重复能不能被识别

跑法：python -m unittest discover -s tests -v
"""

from __future__ import annotations

import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.normalize import fix_timestamp, normalize_url, simhash64  # noqa: E402


class TestNormalizeUrl(unittest.TestCase):
    def test_strip_utm_params(self):
        # D1 探测到的真实样本：InfoQ 的 RSS 带 utm，页面里不带
        a = "https://www.infoq.cn/article/YEuOLUXkGDBjuqGyuhRE?utm_source=rss&utm_medium=article"
        b = "https://www.infoq.cn/article/YEuOLUXkGDBjuqGyuhRE"
        self.assertEqual(normalize_url(a), normalize_url(b))

    def test_strip_www_and_trailing_slash(self):
        self.assertEqual(
            normalize_url("https://www.qbitai.com/2026/12/515661.html/"),
            normalize_url("https://qbitai.com/2026/12/515661.html"),
        )

    def test_drop_fragment(self):
        self.assertEqual(
            normalize_url("https://news.ycombinator.com/item?id=1#comment"),
            normalize_url("https://news.ycombinator.com/item?id=1"),
        )

    def test_param_order_irrelevant(self):
        self.assertEqual(
            normalize_url("https://x.com/a?b=1&a=2"),
            normalize_url("https://x.com/a?a=2&b=1"),
        )

    def test_keep_meaningful_params(self):
        # get 参数承载内容，不能删
        self.assertNotEqual(
            normalize_url("https://www.solidot.org/story?sid=86091"),
            normalize_url("https://www.solidot.org/story?sid=86092"),
        )

    def test_empty_and_relative(self):
        self.assertEqual(normalize_url(""), "")
        self.assertEqual(normalize_url("/path/only"), "/path/only")


class TestSimhash(unittest.TestCase):
    def test_identical(self):
        t = "OpenAI 发布新模型，支持 1M 上下文与工具调用"
        self.assertEqual(simhash64(t), simhash64(t))

    def test_near_duplicate_is_close(self):
        a = "OpenAI 发布新模型，支持 1M 上下文与工具调用。"
        b = "OpenAI 发布新模型，支持 1M 上下文与工具调用！"
        self.assertLessEqual(bin(simhash64(a) ^ simhash64(b)).count("1"), 3)

    def test_different_is_far(self):
        a = "OpenAI 发布新模型，支持 1M 上下文与工具调用"
        b = "英伟达财报超预期，数据中心收入同比增长百分之六十"
        self.assertGreater(bin(simhash64(a) ^ simhash64(b)).count("1"), 10)


class TestFixTimestamp(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 7, 4, 32, tzinfo=timezone.utc)

    def test_normal_kept(self):
        dt = self.now - timedelta(hours=1)
        fixed_dt, fixed, action = fix_timestamp(dt, self.now)
        self.assertEqual(action, "keep")
        self.assertFalse(fixed)
        self.assertEqual(fixed_dt, dt)

    def test_infoq_offset_corrected(self):
        # 真实情况：InfoQ 把北京时间 12:32 标成 GMT，超前 8 小时
        dt = datetime(2026, 12, 7, 12, 32, tzinfo=timezone.utc)
        fixed_dt, fixed, action = fix_timestamp(dt, self.now)
        self.assertTrue(fixed)
        self.assertEqual(action, "fixed")
        self.assertEqual(fixed_dt, datetime(2026, 12, 7, 4, 32, tzinfo=timezone.utc))

    def test_too_old_rejected(self):
        dt = datetime(2020, 2, 14, tzinfo=timezone.utc)
        _, _, action = fix_timestamp(dt, self.now)
        self.assertEqual(action, "reject")

    def test_none_passthrough(self):
        self.assertEqual(fix_timestamp(None, self.now), (None, False, "keep"))


if __name__ == "__main__":
    unittest.main()
