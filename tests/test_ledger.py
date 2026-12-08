"""记账模块的测试。

为什么要测费用：简历上"单日成本 ¥X"这个数字必须可复现。
如果计价逻辑错了，后面所有成本结论都是错的，而且没有人会发现。
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import db, ledger  # noqa: E402


class TestPricing(unittest.TestCase):
    def test_flash_standard_rate(self):
        # 空闲时段（官方价）：1M 未命中输入 1 元 + 1M 输出 4 元 = 5 元
        cost = ledger.estimate_cost(
            "deepseek-flash",
            miss_tokens=1_000_000,
            out_tokens=1_000_000,
            at=datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc),  # UTC 12 点 = 北京 20 点，空闲
        )
        self.assertAlmostEqual(cost, 5.0, places=4)

    def test_peak_doubles(self):
        peak = datetime(2026, 12, 7, 2, 0, tzinfo=timezone.utc)   # 周一 02:00 属高峰
        normal = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
        self.assertTrue(ledger.is_peak(peak))
        self.assertFalse(ledger.is_peak(normal))
        a = ledger.estimate_cost("deepseek-flash", miss_tokens=1_000_000, at=peak)
        b = ledger.estimate_cost("deepseek-flash", miss_tokens=1_000_000, at=normal)
        self.assertAlmostEqual(a, b * 2, places=4)

    def test_weekend_never_peak(self):
        self.assertFalse(
            ledger.is_peak(datetime(2026, 12, 12, 2, 0, tzinfo=timezone.utc))  # 周六
        )

    def test_cache_hit_is_cheaper(self):
        at = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
        miss = ledger.estimate_cost("deepseek-flash", miss_tokens=1_000_000, at=at)
        hit = ledger.estimate_cost("deepseek-flash", hit_tokens=1_000_000, at=at)
        self.assertLess(hit, miss / 10)

    def test_unknown_model_returns_zero(self):
        self.assertEqual(ledger.estimate_cost("some-unknown-model", miss_tokens=1000), 0.0)


class TestRecord(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.db_path = root / "t.db"
        self.log_path = root / "AI_log.md"
        db.init_db(self.db_path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_writes_both_db_and_markdown(self):
        cost = ledger.record(
            stage="extract", model="deepseek-flash",
            tokens_in=1832, tokens_out=241, cache_hit_tokens=128, ref_id=12,
            prompt="请抽取以下条目的主题与关键论断……" * 20,
            response='{"topic":"模型发布"}',
            at=datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc),
            db_path=self.db_path, log_path=self.log_path,
        )
        self.assertGreater(cost, 0)

        conn = db.connect(self.db_path)
        row = conn.execute("SELECT * FROM llm_call").fetchone()
        conn.close()
        self.assertEqual(row["stage"], "extract")
        self.assertEqual(row["tokens_in"], 1832)
        # 缓存命中必须存 token 数，否则算不出命中率
        self.assertEqual(row["cache_hit"], 128)
        self.assertAlmostEqual(row["cost_cny"], cost, places=6)

        text = self.log_path.read_text(encoding="utf-8")
        self.assertIn("extract", text)
        self.assertIn("deepseek-flash", text)
        # 提示词必须被截断，否则日志文件会失控
        self.assertIn("…", text)
        self.assertNotIn("（尚无调用记录", text)


if __name__ == "__main__":
    unittest.main()
