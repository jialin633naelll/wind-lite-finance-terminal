"""
DuckDB 本地数据库存储、并发锁安全与全市场证券字典管理层 (core/db.py)

架构特性：
1. 嵌入式单文件存储：默认位于项目目录 `data/finance_terminal.duckdb`（可通过环境变量 `FINANCE_DB_PATH` 自定义），
   网页终端与反重力全局 MCP 共享同一份数据资产。
2. 多进程并发无锁冲突：读操作全部采用 `read_only=True` 短连接，写操作采用带重试的毫秒级事务短连接。
3. 全市场覆盖表结构：
   - `datasets`: 已入库数据集目录与溯源元数据
   - `ts_futures_ohlcv`: 期货、A股个股（含复权标记、换手率、涨跌幅）、宽基及申万行业指数标准日线表
   - `ts_series`: 期现基差、现货价格、仓单库存、宏观经济指标时序表
   - `ts_stock_financials`: A股个股季度 F9 财务关键指标表（ROE、毛利率、营收、归母净利润、资产负债率等）
   - `security_directory`: 沪深京 5500+ 只 A股 + 期货 + 指数 + 宏观的离线键盘精灵检索表
   - `fetch_logs`: 数据拉取与增量更新审计表
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Generator, List, Optional

import duckdb
import pandas as pd

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "finance_terminal.duckdb"
DEFAULT_EXPORT_DIR = PROJECT_ROOT / "data" / "exports"


def get_db_path() -> Path:
    env_path = os.environ.get("FINANCE_DB_PATH")
    path = Path(env_path).expanduser().resolve() if env_path else DEFAULT_DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def get_export_dir() -> Path:
    DEFAULT_EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    return DEFAULT_EXPORT_DIR


_SCHEMA_READY: set[str] = set()
_DB_LOCK = threading.RLock()


@contextmanager
def connect_db(read_only: bool = True, retries: int = 8, delay: float = 0.2) -> Generator[duckdb.DuckDBPyConnection, None, None]:
    db_path = get_db_path()
    # 使用进程内可重入锁，避免多线程同时混开 read_only=True 与 read_only=False 触发 DuckDB 配置冲突
    with _DB_LOCK:
        # 每个进程首次连接时自动执行一次幂等建表/迁移（兼容旧版数据库文件新增表与字段）
        if str(db_path) not in _SCHEMA_READY:
            init_err: Optional[Exception] = None
            for attempt in range(retries):
                try:
                    _init_schema_internal(db_path)
                    _SCHEMA_READY.add(str(db_path))
                    init_err = None
                    break
                except Exception as exc:
                    init_err = exc
                    time.sleep(delay * (attempt + 1))
            if init_err is not None:
                logger.warning("首次初始化 DuckDB Schema 失败 (%s): %s", db_path, init_err)

        conn: Optional[duckdb.DuckDBPyConnection] = None
        last_err: Optional[Exception] = None
        for attempt in range(retries):
            try:
                conn = duckdb.connect(str(db_path), read_only=read_only)
                break
            except Exception as exc:
                last_err = exc
                time.sleep(delay * (attempt + 1))

        if conn is None:
            raise RuntimeError(f"无法连接本地 DuckDB 数据库 ({db_path}): {last_err}")

        try:
            yield conn
        finally:
            try:
                conn.close()
            except Exception:
                pass


def _init_schema_internal(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = duckdb.connect(str(db_path), read_only=False)
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS datasets (
                dataset_id VARCHAR PRIMARY KEY,
                name VARCHAR NOT NULL,
                category VARCHAR NOT NULL,
                sub_category VARCHAR,
                exchange VARCHAR,
                fetcher_type VARCHAR NOT NULL,
                symbol VARCHAR NOT NULL,
                freq VARCHAR NOT NULL,
                unit VARCHAR,
                table_type VARCHAR NOT NULL,
                default_field VARCHAR NOT NULL,
                source VARCHAR NOT NULL,
                start_date DATE,
                end_date DATE,
                row_count INTEGER DEFAULT 0,
                updated_at TIMESTAMP,
                notes VARCHAR
            );

            CREATE TABLE IF NOT EXISTS ts_futures_ohlcv (
                dataset_id VARCHAR NOT NULL,
                trade_date DATE NOT NULL,
                open DOUBLE,
                high DOUBLE,
                low DOUBLE,
                close DOUBLE,
                settle DOUBLE,
                volume DOUBLE,
                open_interest DOUBLE,
                turnover DOUBLE,
                turnover_rate DOUBLE,
                pct_chg DOUBLE,
                PRIMARY KEY (dataset_id, trade_date)
            );

            ALTER TABLE ts_futures_ohlcv ADD COLUMN IF NOT EXISTS turnover_rate DOUBLE;
            ALTER TABLE ts_futures_ohlcv ADD COLUMN IF NOT EXISTS pct_chg DOUBLE;

            CREATE TABLE IF NOT EXISTS ts_series (
                dataset_id VARCHAR NOT NULL,
                trade_date DATE NOT NULL,
                value DOUBLE,
                spot_price DOUBLE,
                futures_price DOUBLE,
                basis_rate DOUBLE,
                extra_info VARCHAR,
                PRIMARY KEY (dataset_id, trade_date)
            );

            CREATE TABLE IF NOT EXISTS ts_stock_financials (
                symbol VARCHAR NOT NULL,
                stock_name VARCHAR,
                report_date DATE NOT NULL,
                section VARCHAR,
                metric_name VARCHAR NOT NULL,
                value DOUBLE,
                updated_at TIMESTAMP,
                PRIMARY KEY (symbol, report_date, metric_name)
            );

            CREATE TABLE IF NOT EXISTS security_directory (
                sec_type VARCHAR NOT NULL,
                code VARCHAR NOT NULL,
                name VARCHAR NOT NULL,
                clean_name VARCHAR NOT NULL,
                exchange VARCHAR,
                default_dataset_id VARCHAR NOT NULL,
                PRIMARY KEY (sec_type, code)
            );

            CREATE SEQUENCE IF NOT EXISTS seq_fetch_logs START 1;

            CREATE TABLE IF NOT EXISTS fetch_logs (
                log_id INTEGER DEFAULT nextval('seq_fetch_logs'),
                dataset_id VARCHAR NOT NULL,
                fetched_at TIMESTAMP NOT NULL,
                mode VARCHAR NOT NULL,
                rows_upserted INTEGER NOT NULL,
                date_min DATE,
                date_max DATE,
                status VARCHAR NOT NULL,
                message VARCHAR
            );
            """
        )
    finally:
        conn.close()


def ensure_db_initialized() -> Path:
    db_path = get_db_path()
    with _DB_LOCK:
        if str(db_path) not in _SCHEMA_READY:
            last_err: Optional[Exception] = None
            for attempt in range(8):
                try:
                    _init_schema_internal(db_path)
                    _SCHEMA_READY.add(str(db_path))
                    last_err = None
                    break
                except Exception as exc:
                    last_err = exc
                    time.sleep(0.2 * (attempt + 1))
            if last_err is not None:
                raise RuntimeError(f"无法初始化本地 DuckDB 数据库 ({db_path}): {last_err}")
    return db_path


def log_fetch_error(dataset_id: str, mode: str, error_msg: str) -> None:
    """将拉取或更新失败事件记录到 fetch_logs 审计表"""
    try:
        with connect_db(read_only=False) as conn:
            conn.execute(
                """
                INSERT INTO fetch_logs (dataset_id, fetched_at, mode, rows_upserted, date_min, date_max, status, message)
                VALUES (?, ?, ?, 0, NULL, NULL, 'FAILED', ?)
                """,
                [dataset_id, datetime.now(), mode, str(error_msg)[:500]],
            )
    except Exception as exc:
        logger.warning("写入失败日志到 fetch_logs 出错 (%s): %s", dataset_id, exc)


def upsert_ohlcv_dataset(
    meta: Dict[str, Any],
    df: pd.DataFrame,
    mode: str = "incremental",
) -> Dict[str, Any]:
    if df.empty:
        return {"dataset_id": meta["dataset_id"], "rows_upserted": 0, "total_rows": 0}

    work = df.copy()
    work["dataset_id"] = meta["dataset_id"]
    work["trade_date"] = pd.to_datetime(work["trade_date"]).dt.date
    cols = [
        "dataset_id",
        "trade_date",
        "open",
        "high",
        "low",
        "close",
        "settle",
        "volume",
        "open_interest",
        "turnover",
        "turnover_rate",
        "pct_chg",
    ]
    for col in cols:
        if col not in work.columns:
            work[col] = None
    work = work[cols].dropna(subset=["trade_date"]).drop_duplicates(subset=["dataset_id", "trade_date"], keep="last")
    work = work.sort_values("trade_date")

    # 自动补齐日度涨跌幅 pct_chg (%)
    if work["pct_chg"].isna().all() and not work["close"].isna().all():
        work["pct_chg"] = pd.to_numeric(work["close"], errors="coerce").pct_change() * 100.0

    now = datetime.now()
    with connect_db(read_only=False) as conn:
        conn.register("incoming_ohlcv", work)
        conn.execute(
            """
            INSERT OR REPLACE INTO ts_futures_ohlcv (
                dataset_id, trade_date, open, high, low, close, settle,
                volume, open_interest, turnover, turnover_rate, pct_chg
            )
            SELECT
                dataset_id, trade_date, open, high, low, close, settle,
                volume, open_interest, turnover, turnover_rate, pct_chg
            FROM incoming_ohlcv
            """
        )
        conn.unregister("incoming_ohlcv")

        # 若为完整历史重算该序列的连续 pct_chg
        conn.execute(
            """
            UPDATE ts_futures_ohlcv AS t
            SET pct_chg = sub.calc_pct
            FROM (
                SELECT dataset_id, trade_date,
                       (close - LAG(close) OVER (PARTITION BY dataset_id ORDER BY trade_date))
                       / NULLIF(LAG(close) OVER (PARTITION BY dataset_id ORDER BY trade_date), 0) * 100.0 AS calc_pct
                FROM ts_futures_ohlcv
                WHERE dataset_id = ?
            ) AS sub
            WHERE t.dataset_id = sub.dataset_id AND t.trade_date = sub.trade_date AND t.pct_chg IS NULL
            """,
            [meta["dataset_id"]],
        )

        stats = conn.execute(
            "SELECT MIN(trade_date), MAX(trade_date), COUNT(*) FROM ts_futures_ohlcv WHERE dataset_id = ?",
            [meta["dataset_id"]],
        ).fetchone()
        min_d, max_d, total_cnt = stats if stats else (None, None, 0)

        conn.execute(
            """
            INSERT OR REPLACE INTO datasets (
                dataset_id, name, category, sub_category, exchange, fetcher_type,
                symbol, freq, unit, table_type, default_field, source,
                start_date, end_date, row_count, updated_at, notes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                meta["dataset_id"],
                meta["name"],
                meta["category"],
                meta.get("sub_category", ""),
                meta.get("exchange", ""),
                meta["fetcher_type"],
                meta["symbol"],
                meta["freq"],
                meta.get("unit", ""),
                "ohlcv",
                meta.get("default_field", "close"),
                meta["source"],
                min_d,
                max_d,
                total_cnt,
                now,
                meta.get("notes", ""),
            ],
        )

        conn.execute(
            """
            INSERT INTO fetch_logs (dataset_id, fetched_at, mode, rows_upserted, date_min, date_max, status, message)
            VALUES (?, ?, ?, ?, ?, ?, 'SUCCESS', ?)
            """,
            [
                meta["dataset_id"],
                now,
                mode,
                len(work),
                work["trade_date"].min(),
                work["trade_date"].max(),
                f"写入/更新 {len(work)} 条记录 (库内总计 {total_cnt} 条)",
            ],
        )

    return {
        "dataset_id": meta["dataset_id"],
        "name": meta["name"],
        "rows_upserted": int(len(work)),
        "total_rows": int(total_cnt),
        "start_date": str(min_d),
        "end_date": str(max_d),
    }


def upsert_series_dataset(
    meta: Dict[str, Any],
    df: pd.DataFrame,
    mode: str = "incremental",
) -> Dict[str, Any]:
    if df.empty:
        return {"dataset_id": meta["dataset_id"], "rows_upserted": 0, "total_rows": 0}

    work = df.copy()
    work["dataset_id"] = meta["dataset_id"]
    work["trade_date"] = pd.to_datetime(work["trade_date"]).dt.date
    cols = ["dataset_id", "trade_date", "value", "spot_price", "futures_price", "basis_rate", "extra_info"]
    for col in cols:
        if col not in work.columns:
            work[col] = None
    work = work[cols].dropna(subset=["trade_date"]).drop_duplicates(subset=["dataset_id", "trade_date"], keep="last")
    work = work.sort_values("trade_date")

    now = datetime.now()
    with connect_db(read_only=False) as conn:
        conn.register("incoming_series", work)
        conn.execute(
            """
            INSERT OR REPLACE INTO ts_series (
                dataset_id, trade_date, value, spot_price, futures_price, basis_rate, extra_info
            )
            SELECT dataset_id, trade_date, value, spot_price, futures_price, basis_rate, extra_info
            FROM incoming_series
            """
        )
        conn.unregister("incoming_series")

        stats = conn.execute(
            "SELECT MIN(trade_date), MAX(trade_date), COUNT(*) FROM ts_series WHERE dataset_id = ?",
            [meta["dataset_id"]],
        ).fetchone()
        min_d, max_d, total_cnt = stats if stats else (None, None, 0)

        conn.execute(
            """
            INSERT OR REPLACE INTO datasets (
                dataset_id, name, category, sub_category, exchange, fetcher_type,
                symbol, freq, unit, table_type, default_field, source,
                start_date, end_date, row_count, updated_at, notes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                meta["dataset_id"],
                meta["name"],
                meta["category"],
                meta.get("sub_category", ""),
                meta.get("exchange", ""),
                meta["fetcher_type"],
                meta["symbol"],
                meta["freq"],
                meta.get("unit", ""),
                "series",
                meta.get("default_field", "value"),
                meta["source"],
                min_d,
                max_d,
                total_cnt,
                now,
                meta.get("notes", ""),
            ],
        )

        conn.execute(
            """
            INSERT INTO fetch_logs (dataset_id, fetched_at, mode, rows_upserted, date_min, date_max, status, message)
            VALUES (?, ?, ?, ?, ?, ?, 'SUCCESS', ?)
            """,
            [
                meta["dataset_id"],
                now,
                mode,
                len(work),
                work["trade_date"].min(),
                work["trade_date"].max(),
                f"写入/更新 {len(work)} 条记录 (库内总计 {total_cnt} 条)",
            ],
        )

    return {
        "dataset_id": meta["dataset_id"],
        "name": meta["name"],
        "rows_upserted": int(len(work)),
        "total_rows": int(total_cnt),
        "start_date": str(min_d),
        "end_date": str(max_d),
    }


def upsert_stock_financials(symbol: str, stock_name: str, fin_df: pd.DataFrame) -> int:
    """将个股季度 F9 财务关键指标幂等写入 ts_stock_financials"""
    if fin_df.empty:
        return 0
    work = fin_df.copy()
    work["symbol"] = symbol
    work["stock_name"] = stock_name
    work["report_date"] = pd.to_datetime(work["report_date"]).dt.date
    work["updated_at"] = datetime.now()
    cols = ["symbol", "stock_name", "report_date", "section", "metric_name", "value", "updated_at"]
    work = work[cols].dropna(subset=["report_date", "metric_name", "value"]).drop_duplicates(
        subset=["symbol", "report_date", "metric_name"], keep="last"
    )
    if work.empty:
        return 0
    with connect_db(read_only=False) as conn:
        conn.register("incoming_fin", work)
        conn.execute(
            """
            INSERT OR REPLACE INTO ts_stock_financials (
                symbol, stock_name, report_date, section, metric_name, value, updated_at
            )
            SELECT symbol, stock_name, report_date, section, metric_name, value, updated_at
            FROM incoming_fin
            """
        )
        conn.unregister("incoming_fin")
    return int(len(work))


def load_stock_financial_pivot(symbol: str, limit_quarters: int = 20) -> pd.DataFrame:
    """读取个股 F9 核心季度财务摘要宽表（按报告期降序排列，对标万得 F9 财务摘要视图）"""
    clean_code = re.sub(r"\D", "", symbol)[:6]
    if not clean_code:
        return pd.DataFrame()
    core_metrics = [
        "营业总收入",
        "归母净利润",
        "扣非净利润",
        "基本每股收益",
        "每股净资产",
        "每股经营现金流",
        "净资产收益率(ROE)",
        "毛利率",
        "销售净利率",
        "资产负债率",
    ]
    with connect_db(read_only=True) as conn:
        raw = conn.execute(
            """
            SELECT report_date, section, metric_name, value
            FROM ts_stock_financials
            WHERE symbol = ?
            ORDER BY report_date DESC
            """,
            [clean_code],
        ).df()

    if raw.empty:
        return pd.DataFrame()

    # 筛选核心财务指标并转为以报告期为行、指标为列的高密度表格
    sub = raw[raw["metric_name"].isin(core_metrics)].copy()
    if sub.empty:
        sub = raw.copy()
    piv = sub.pivot_table(index="report_date", columns="metric_name", values="value", aggfunc="first")
    piv = piv.sort_index(ascending=False).head(limit_quarters)
    ordered_cols = [m for m in core_metrics if m in piv.columns] + [c for c in piv.columns if c not in core_metrics]
    piv = piv[ordered_cols].reset_index()
    piv["report_date"] = pd.to_datetime(piv["report_date"]).dt.strftime("%Y-%m-%d")
    return piv


def upsert_security_directory(df: pd.DataFrame) -> int:
    """批量写入全市场证券与品种检索目录表（供万得键盘精灵毫秒级离线搜索）"""
    if df.empty:
        return 0
    work = df[["sec_type", "code", "name", "clean_name", "exchange", "default_dataset_id"]].drop_duplicates(
        subset=["sec_type", "code"], keep="last"
    )
    with connect_db(read_only=False) as conn:
        conn.register("incoming_dir", work)
        conn.execute(
            """
            INSERT OR REPLACE INTO security_directory (
                sec_type, code, name, clean_name, exchange, default_dataset_id
            )
            SELECT sec_type, code, name, clean_name, exchange, default_dataset_id
            FROM incoming_dir
            """
        )
        conn.unregister("incoming_dir")
    return int(len(work))


def get_security_directory_count() -> int:
    with connect_db(read_only=True) as conn:
        row = conn.execute("SELECT COUNT(*) FROM security_directory WHERE sec_type = 'STOCK'").fetchone()
    return int(row[0]) if row else 0


def lookup_stock_name_in_directory(code6: str) -> Optional[str]:
    with connect_db(read_only=True) as conn:
        row = conn.execute(
            "SELECT name FROM security_directory WHERE sec_type = 'STOCK' AND code = ? LIMIT 1",
            [code6],
        ).fetchone()
    return str(row[0]) if row else None


def search_security_directory(query: str, limit: int = 30) -> List[Dict[str, Any]]:
    """
    万得键盘精灵检索：同时搜索本地已入库数据集、预置全品种目录以及沪深京 5500+ 只 A 股字典，
    并标注每一项当前是否已下载在本地库中 (is_stored)。
    """
    q = query.strip()
    q_clean = re.sub(r"\s+", "", q).lower()
    with connect_db(read_only=True) as conn:
        if not q_clean:
            df = conn.execute(
                """
                SELECT d.sec_type, d.code, d.name, d.exchange, d.default_dataset_id,
                       CASE WHEN s.dataset_id IS NOT NULL THEN TRUE ELSE FALSE END AS is_stored,
                       s.end_date, s.row_count
                FROM security_directory d
                LEFT JOIN datasets s ON d.default_dataset_id = s.dataset_id
                ORDER BY is_stored DESC, d.sec_type, d.code
                LIMIT ?
                """,
                [limit],
            ).df()
        else:
            like_pat = f"%{q_clean}%"
            prefix_pat = f"{q_clean}%"
            df = conn.execute(
                """
                SELECT d.sec_type, d.code, d.name, d.exchange, d.default_dataset_id,
                       CASE WHEN s.dataset_id IS NOT NULL THEN TRUE ELSE FALSE END AS is_stored,
                       s.end_date, s.row_count
                FROM security_directory d
                LEFT JOIN datasets s ON d.default_dataset_id = s.dataset_id
                WHERE LOWER(d.code) LIKE ?
                   OR LOWER(d.clean_name) LIKE ?
                   OR LOWER(d.default_dataset_id) LIKE ?
                ORDER BY
                    CASE WHEN LOWER(d.code) = ? THEN 0
                         WHEN LOWER(d.clean_name) = ? THEN 1
                         WHEN LOWER(d.code) LIKE ? THEN 2
                         WHEN is_stored THEN 3
                         ELSE 4 END,
                    d.sec_type, d.code
                LIMIT ?
                """,
                [like_pat, like_pat, like_pat, q_clean, q_clean, prefix_pat, limit],
            ).df()

    results = []
    for _, r in df.iterrows():
        results.append(
            {
                "sec_type": r["sec_type"],
                "code": r["code"],
                "name": r["name"],
                "exchange": r["exchange"],
                "default_dataset_id": r["default_dataset_id"],
                "is_stored": bool(r["is_stored"]),
                "end_date": str(r["end_date"]) if pd.notna(r["end_date"]) else None,
                "row_count": int(r["row_count"]) if pd.notna(r["row_count"]) else 0,
            }
        )
    return results


def list_stored_datasets(category: Optional[str] = None, keyword: Optional[str] = None) -> pd.DataFrame:
    with connect_db(read_only=True) as conn:
        df = conn.execute(
            """
            SELECT
                d.dataset_id, d.name, d.category, d.sub_category, d.exchange,
                d.fetcher_type, d.symbol, d.freq, d.unit, d.table_type, d.default_field,
                d.start_date, d.end_date, d.row_count, d.updated_at, d.source, d.notes,
                COALESCE(o.latest_close, s.latest_val) AS latest_value,
                o.latest_pct_chg AS latest_pct_chg
            FROM datasets d
            LEFT JOIN (
                SELECT dataset_id, close AS latest_close, pct_chg AS latest_pct_chg
                FROM ts_futures_ohlcv
                QUALIFY ROW_NUMBER() OVER (PARTITION BY dataset_id ORDER BY trade_date DESC) = 1
            ) o ON d.dataset_id = o.dataset_id
            LEFT JOIN (
                SELECT dataset_id, value AS latest_val
                FROM ts_series
                QUALIFY ROW_NUMBER() OVER (PARTITION BY dataset_id ORDER BY trade_date DESC) = 1
            ) s ON d.dataset_id = s.dataset_id
            ORDER BY d.category, d.dataset_id
            """
        ).df()

    if df.empty:
        return df
    if category and category not in ("全部", "ALL"):
        df = df[df["category"] == category]
    if keyword and keyword.strip():
        kw = keyword.strip().lower()
        mask = (
            df["dataset_id"].str.lower().str.contains(kw, na=False)
            | df["name"].str.lower().str.contains(kw, na=False)
            | df["symbol"].str.lower().str.contains(kw, na=False)
            | df["exchange"].str.lower().str.contains(kw, na=False)
        )
        df = df[mask]
    return df.reset_index(drop=True)


def get_dataset_meta(dataset_id: str) -> Optional[Dict[str, Any]]:
    with connect_db(read_only=True) as conn:
        df = conn.execute("SELECT * FROM datasets WHERE dataset_id = ?", [dataset_id]).df()
    if df.empty:
        return None
    return df.iloc[0].to_dict()


def load_dataset_df(
    dataset_id: str,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
) -> pd.DataFrame:
    meta = get_dataset_meta(dataset_id)
    if not meta:
        return pd.DataFrame()

    table_name = "ts_futures_ohlcv" if meta["table_type"] == "ohlcv" else "ts_series"
    clauses = ["dataset_id = ?"]
    params: List[Any] = [dataset_id]
    if start_date:
        clauses.append("trade_date >= ?")
        params.append(start_date)
    if end_date:
        clauses.append("trade_date <= ?")
        params.append(end_date)

    where_sql = " AND ".join(clauses)
    with connect_db(read_only=True) as conn:
        df = conn.execute(
            f"SELECT * FROM {table_name} WHERE {where_sql} ORDER BY trade_date ASC",
            params,
        ).df()

    if not df.empty:
        df["trade_date"] = pd.to_datetime(df["trade_date"])
    return df


def delete_dataset(dataset_id: str) -> bool:
    with connect_db(read_only=False) as conn:
        conn.execute("DELETE FROM ts_futures_ohlcv WHERE dataset_id = ?", [dataset_id])
        conn.execute("DELETE FROM ts_series WHERE dataset_id = ?", [dataset_id])
        conn.execute("DELETE FROM datasets WHERE dataset_id = ?", [dataset_id])
    return True


def inspect_dataset_health(dataset_id: str) -> Dict[str, Any]:
    meta = get_dataset_meta(dataset_id)
    if not meta:
        return {"error": f"数据集 {dataset_id} 不存在"}

    df = load_dataset_df(dataset_id)
    if df.empty:
        return {"dataset_id": dataset_id, "row_count": 0, "status": "EMPTY"}

    report: Dict[str, Any] = {
        "dataset_id": dataset_id,
        "name": meta["name"],
        "fetcher_type": meta["fetcher_type"],
        "row_count": int(len(df)),
        "start_date": str(df["trade_date"].min().date()),
        "end_date": str(df["trade_date"].max().date()),
        "duplicate_dates": int(df["trade_date"].duplicated().sum()),
    }

    warnings_list: List[str] = []

    if meta["table_type"] == "ohlcv":
        close_nulls = int(df["close"].isna().sum())
        settle_nulls = int(df["settle"].isna().sum())
        oi_nulls = int(df["open_interest"].isna().sum())
        pct = df["close"].pct_change().abs()
        jump_cnt = int((pct > 0.095).sum())
        jump_days = df.loc[pct > 0.095, ["trade_date", "close"]].tail(5)
        if meta["fetcher_type"] == "futures_main" and jump_cnt > 0:
            warnings_list.append(
                f"检测到 {jump_cnt} 个交易日单日涨跌幅超过 9.5%，期货主力连续合约可能存在换月跳空，建议实证研究时结合具体交割月合约或做换月平滑处理。"
            )
        report.update(
            {
                "close_missing_count": close_nulls,
                "settle_missing_count": settle_nulls,
                "open_interest_missing_count": oi_nulls,
                "large_jump_days_gt_9_5pct": jump_cnt,
                "recent_jump_samples": [
                    {"date": str(r["trade_date"].date()), "close": float(r["close"])}
                    for _, r in jump_days.iterrows()
                ],
            }
        )
    else:
        if meta["fetcher_type"] == "spot_basis" and len(df) < 120:
            warnings_list.append(
                f"当前期现基差仅包含 {len(df)} 条记录（可能走了生意社短期通道），用于长期实证研究前请确认样本长度是否足够。"
            )
        report.update({"value_missing_count": int(df["value"].isna().sum())})

    if warnings_list:
        report["warnings"] = warnings_list

    return report


def get_recent_fetch_logs(limit: int = 30) -> pd.DataFrame:
    with connect_db(read_only=True) as conn:
        return conn.execute(
            """
            SELECT log_id, dataset_id, fetched_at, mode, rows_upserted, date_min, date_max, status, message
            FROM fetch_logs
            ORDER BY log_id DESC
            LIMIT ?
            """,
            [limit],
        ).df()


def run_readonly_sql(sql: str, limit: int = 500) -> pd.DataFrame:
    cleaned = sql.strip().rstrip(";")
    forbidden = ("drop ", "delete ", "truncate ", "alter ", "update ", "insert ", "create ", "attach ")
    low = cleaned.lower()
    if any(low.startswith(tok) or f" {tok}" in low for tok in forbidden):
        raise ValueError("安全限制：仅允许只读 SELECT / WITH 查询语句。")
    with connect_db(read_only=True) as conn:
        conn.execute("SET enable_external_access = false")
        return conn.execute(f"SELECT * FROM ({cleaned}) AS subq LIMIT {int(limit)}").df()
