"""核心模块单元测试 (tests/test_core.py)"""

from __future__ import annotations

import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

from core import db
from core.analytics import compute_academic_summary, compute_returns, compute_spread_or_ratio
from core.fetcher import fetch_and_store, resolve_any_identifier


class TestCoreSystem(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._db_file = Path(self._tmpdir.name) / "test_terminal.duckdb"
        self._old_env = os.environ.get("FINANCE_DB_PATH")
        os.environ["FINANCE_DB_PATH"] = str(self._db_file)
        db._SCHEMA_READY.clear()
        db.ensure_db_initialized()

    def tearDown(self) -> None:
        if self._old_env is None:
            os.environ.pop("FINANCE_DB_PATH", None)
        else:
            os.environ["FINANCE_DB_PATH"] = self._old_env
        db._SCHEMA_READY.clear()
        self._tmpdir.cleanup()

    def test_resolve_any_identifier(self) -> None:
        self.assertEqual(resolve_any_identifier("FUT_MAIN_RB0").dataset_id, "FUT_MAIN_RB0")
        self.assertEqual(resolve_any_identifier("STK_QFQ_600519").symbol, "600519:qfq")
        self.assertEqual(resolve_any_identifier("600519", adjust="hfq").dataset_id, "STK_HFQ_600519")
        self.assertEqual(resolve_any_identifier("801050.SI").dataset_id, "SW_IDX_801050")
        self.assertEqual(resolve_any_identifier("RB2510").dataset_id, "FUT_CONT_RB2510")

    def test_concurrent_read_write_no_duckdb_conflict(self) -> None:
        meta = {
            "dataset_id": "FUT_MAIN_TEST0",
            "name": "测试期货",
            "category": "01 期货-测试",
            "fetcher_type": "futures_main",
            "symbol": "TEST0",
            "freq": "D",
            "source": "unit-test",
        }
        dates = pd.date_range("2025-01-01", periods=30, freq="B")
        df = pd.DataFrame(
            {
                "trade_date": dates,
                "open": np.linspace(100, 120, len(dates)),
                "high": np.linspace(101, 121, len(dates)),
                "low": np.linspace(99, 119, len(dates)),
                "close": np.linspace(100, 120, len(dates)),
            }
        )
        db.upsert_ohlcv_dataset(meta, df)

        errors: list[Exception] = []

        def writer() -> None:
            try:
                for _ in range(5):
                    db.upsert_ohlcv_dataset(meta, df)
            except Exception as exc:
                errors.append(exc)

        def reader() -> None:
            try:
                for _ in range(10):
                    res = db.list_stored_datasets()
                    assert len(res) >= 1
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=writer), threading.Thread(target=reader), threading.Thread(target=reader)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(errors, [])

    def test_log_fetch_error_recorded(self) -> None:
        with patch("core.fetcher._fetch_cn_futures_ohlcv", side_effect=RuntimeError("mock network down")):
            res = fetch_and_store(dataset_id="FUT_MAIN_RB0", mode="incremental")
        self.assertEqual(res["status"], "error")
        logs = db.get_recent_fetch_logs(limit=5)
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs.iloc[0]["status"], "FAILED")
        self.assertIn("mock network down", logs.iloc[0]["message"])

    def test_qfq_forces_full_refresh(self) -> None:
        dates = pd.date_range("2025-01-01", periods=5, freq="B")
        df = pd.DataFrame(
            {
                "trade_date": dates,
                "open": [10, 11, 12, 13, 14],
                "high": [11, 12, 13, 14, 15],
                "low": [9, 10, 11, 12, 13],
                "close": [10, 11, 12, 13, 14],
            }
        )
        captured_starts: list[str | None] = []

        def fake_fetch(_sym: str, start_date: str | None, _end_date: str | None):
            captured_starts.append(start_date)
            return df, "mock"

        with patch("core.fetcher._fetch_a_stock_ohlcv", side_effect=fake_fetch):
            # 第一次入库
            fetch_and_store(dataset_id="STK_QFQ_601899", start_date="2025-01-01", mode="full", with_financials=False)
            # 第二次以 incremental 调用，qfq 应强制回退为 full 并保留起始日期
            fetch_and_store(dataset_id="STK_QFQ_601899", start_date="2025-01-01", mode="incremental", with_financials=False)

        self.assertEqual(captured_starts[1], "2025-01-01")
        logs = db.get_recent_fetch_logs(limit=2)
        self.assertEqual(logs.iloc[0]["mode"], "full")

    def test_academic_summary_jb_and_adf(self) -> None:
        rng = np.random.default_rng(42)
        panel = pd.DataFrame(
            {
                "A": 100.0 + np.cumsum(rng.normal(0, 1, 120)),
                "B": 50.0 + rng.normal(0, 1, 120),
            }
        )
        summary = compute_academic_summary(panel, adf_regression="ct")
        self.assertIn("JB统计量", summary.columns)
        self.assertIn("JB_p值", summary.columns)
        self.assertEqual(len(summary), 2)

        ret = compute_returns(panel, method="log")
        self.assertEqual(ret.shape[1], 2)

        sp = compute_spread_or_ratio(panel, "A", "B", mode="diff")
        self.assertEqual(len(sp), 120)


if __name__ == "__main__":
    unittest.main()
