"""
全市场金融数据采集、自动识别与按需入库引擎 (core/fetcher.py)

支持数据源（100% 免费免积分开源接口）：
1. 国内五大期交所期货主力连续与任意交割月合约：新浪期货直连 (futures_zh_daily_sina / futures_main_sina)，保留收盘价+结算价+持仓量。
2. 大宗商品期现基差与现货价：99期货全历史期现接口 (spot_price_qh) + 生意社 (futures_spot_price_daily) 双通道。
3. 期货交易所库存与注册仓单：99期货库存接口 (futures_inventory_99) + 东方财富 (futures_inventory_em) 双通道。
4. 沪深京 A 股全市场 5500+ 只个股日线（支持后复权 hfq / 前复权 qfq / 不复权 none）：
   优先腾讯证券直连 (stock_zh_a_hist_tx，零限流极速) + 东方财富 (stock_zh_a_hist_em) 备用，统一换手率(%)与成交量(手)口径。
5. A 股个股季度 F9 核心财务摘要：新浪财经财务报表关键指标 (stock_financial_abstract，覆盖 ROE、毛利率、营收、归母净利润、资产负债率等 80 项指标)。
6. A 股宽基指数与申万一级/二级行业指数：新浪指数 (index_zh_daily_sina) + 申万宏源研究官方直连 (index_hist_sw)。
7. 外盘大宗商品 (COMEX/NYMEX/CBOT) 与中国宏观经济指标库 (EDB: PPI/CPI/PMI/M2/中债10Y收益率)。
"""

from __future__ import annotations

import logging
import re
import urllib3
import warnings
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

from core.catalog import (
    CATALOG_BY_ID,
    PRESET_CATALOG,
    CatalogItem,
    build_a_stock_item,
    build_custom_futures_item,
    build_sw_index_item,
    infer_a_share_exchange,
)
from core.db import (
    get_dataset_meta,
    get_security_directory_count,
    list_stored_datasets,
    load_stock_financial_pivot,
    log_fetch_error,
    lookup_stock_name_in_directory,
    search_security_directory,
    upsert_ohlcv_dataset,
    upsert_security_directory,
    upsert_series_dataset,
    upsert_stock_financials,
)

FOREIGN_SINA_MAP: Dict[str, str] = {
    "GC=F": "GC",
    "SI=F": "SI",
    "HG=F": "HG",
    "CL=F": "CL",
    "BZ=F": "OIL",
    "ZS=F": "S",
}

SPOT_QH_NAME_MAP: Dict[str, List[str]] = {
    "RB": ["螺纹钢"],
    "HC": ["热轧卷板", "热卷"],
    "I": ["铁矿石"],
    "CU": ["铜", "沪铜", "阴极铜"],
    "AU": ["黄金", "沪金"],
    "AG": ["白银", "沪银"],
    "M": ["豆粕"],
    "Y": ["豆油"],
    "P": ["棕榈油"],
    "TA": ["PTA"],
    "SA": ["纯碱"],
    "MA": ["甲醇"],
    "SC": ["原油"],
    "LC": ["碳酸锂"],
}

INVENTORY_CANDIDATES_MAP: Dict[str, List[str]] = {
    "螺纹钢": ["螺纹钢", "RB", "rb"],
    "沪铜": ["铜", "沪铜", "阴极铜", "CU", "cu"],
    "豆粕": ["豆粕", "M", "m"],
    "纯碱": ["纯碱", "SA", "sa"],
}


def _clean_sec_name(text: str) -> str:
    return re.sub(r"\s+", "", str(text)).replace("Ａ", "A").replace("Ｂ", "B")


def _to_num(series: pd.Series) -> pd.Series:
    if series.dtype == object or str(series.dtype).startswith("str") or str(series.dtype) == "string":
        series = series.astype(str).str.replace(",", "", regex=False).str.replace("%", "", regex=False).str.strip()
    return pd.to_numeric(series, errors="coerce")


def _parse_cn_month_to_monthend(series: pd.Series) -> pd.Series:
    extracted = series.astype(str).str.extract(r"(\d{4})\D+(\d{1,2})")
    ym_str = extracted[0] + "-" + extracted[1].str.zfill(2) + "-01"
    dt = pd.to_datetime(ym_str, errors="coerce")
    return dt + pd.offsets.MonthEnd(0)


def _filter_dates(df: pd.DataFrame, start_date: Optional[str], end_date: Optional[str]) -> pd.DataFrame:
    if df.empty:
        return df
    out = df.copy()
    out["trade_date"] = pd.to_datetime(out["trade_date"], errors="coerce")
    out = out.dropna(subset=["trade_date"])
    if start_date:
        out = out[out["trade_date"] >= pd.to_datetime(start_date)]
    if end_date:
        out = out[out["trade_date"] <= pd.to_datetime(end_date)]
    return out.sort_values("trade_date").reset_index(drop=True)


# ==============================================================================
# 全市场证券字典同步（万得键盘精灵 5500+ 只 A股 + 期货 + 指数 + 宏观）
# ==============================================================================

def sync_security_directory(fetch_remote_a_shares: bool = True) -> Dict[str, Any]:
    """将预置全品类目录以及沪深京全市场 5500+ 只 A 股代码表同步至本地 DuckDB security_directory"""
    rows: List[Dict[str, str]] = []

    type_map = {
        "futures_main": "FUTURES",
        "futures_contract": "FUTURES",
        "spot_basis": "BASIS_INV",
        "futures_inventory": "BASIS_INV",
        "a_stock": "STOCK",
        "cn_index": "CN_INDEX",
        "sw_index": "SW_INDEX",
        "foreign_futures": "FOREIGN",
        "macro_cn": "MACRO",
    }

    for it in PRESET_CATALOG:
        raw_code = it.symbol.split(":")[0] if it.fetcher_type == "a_stock" else it.symbol
        # 避免同一股票前/后复权在证券字典重复占两条 code
        if it.fetcher_type == "a_stock" and not it.dataset_id.startswith("STK_HFQ_"):
            continue
        rows.append(
            {
                "sec_type": type_map.get(it.fetcher_type, "OTHER"),
                "code": raw_code,
                "name": it.name,
                "clean_name": _clean_sec_name(it.name),
                "exchange": it.exchange,
                "default_dataset_id": it.dataset_id,
            }
        )

    a_share_cnt = 0
    if fetch_remote_a_shares:
        try:
            import akshare as ak
            stock_df = ak.stock_info_a_code_name()
            if stock_df is not None and not stock_df.empty:
                for _, r in stock_df.iterrows():
                    code6 = str(r["code"]).strip().zfill(6)
                    sname = _clean_sec_name(r["name"])
                    _, exch = infer_a_share_exchange(code6)
                    exch_short = exch.split(" ")[0]
                    rows.append(
                        {
                            "sec_type": "STOCK",
                            "code": code6,
                            "name": sname,
                            "clean_name": sname,
                            "exchange": exch_short,
                            "default_dataset_id": f"STK_HFQ_{code6}",
                        }
                    )
                a_share_cnt = len(stock_df)
        except Exception as exc:
            logger.warning("同步 A 股证券字典失败: %s", exc)

    total_written = upsert_security_directory(pd.DataFrame(rows))
    return {"directory_rows": total_written, "a_shares_synced": a_share_cnt}


def ensure_directory_populated() -> None:
    if get_security_directory_count() < 50:
        sync_security_directory(fetch_remote_a_shares=True)


# ==============================================================================
# 智能全品种标识符解析器（支持 dataset_id / 6位股票代码 / 股票中文简称 / 申万代码 / 任意期货代码）
# ==============================================================================

def resolve_any_identifier(
    dataset_id: Optional[str] = None,
    custom_symbol: Optional[str] = None,
    adjust: str = "hfq",
) -> CatalogItem:
    """
    将任意用户输入（如 'FUT_MAIN_RB0', 'STK_QFQ_601899', '600519', '002460.SZ', '赣锋锂业', '801050.SI', 'RB2510'）
    统一解析为标准 CatalogItem。
    """
    token = (dataset_id or custom_symbol or "").strip()
    if not token:
        raise ValueError("必须提供 dataset_id 或证券/期货代码")

    # 1. 命中预置目录
    if token in CATALOG_BY_ID:
        return CATALOG_BY_ID[token]

    # 2. 命中本地已入库数据集
    existing = get_dataset_meta(token)
    if existing:
        return CatalogItem(
            dataset_id=existing["dataset_id"],
            name=existing["name"],
            category=existing["category"],
            sub_category=existing.get("sub_category", ""),
            exchange=existing.get("exchange", ""),
            fetcher_type=existing["fetcher_type"],
            symbol=existing["symbol"],
            freq=existing["freq"],
            unit=existing.get("unit", ""),
            table_type=existing["table_type"],
            default_field=existing.get("default_field", "close"),
            notes=existing.get("notes", ""),
        )

    up = token.upper()

    # 3. 显式 STK_(HFQ|QFQ|NONE)_600519 格式
    m_stk_id = re.match(r"^STK_(HFQ|QFQ|NONE)_(\d{6})$", up)
    if m_stk_id:
        adj_part, code6 = m_stk_id.group(1).lower(), m_stk_id.group(2)
        sname = lookup_stock_name_in_directory(code6)
        if not sname:
            ensure_directory_populated()
            sname = lookup_stock_name_in_directory(code6)
        return build_a_stock_item(code6, stock_name=sname, adjust=adj_part)

    # 4. 申万行业指数代码 (801xxx / SW_IDX_801xxx / 801xxx.SI)
    m_sw = re.match(r"^(?:SW_IDX_)?(80[12]\d{3})(?:\.SI)?$", up)
    if m_sw:
        sw_code = m_sw.group(1)
        return build_sw_index_item(sw_code)

    # 5. 6位A股代码 (如 600519, 600519.SH, 002460.SZ, sh600519, sz002460)
    m_code6 = re.match(r"^(?:SH|SZ|BJ)?(\d{6})(?:\.(?:SH|SZ|BJ))?$", up)
    if m_code6:
        code6 = m_code6.group(1)
        sname = lookup_stock_name_in_directory(code6)
        if not sname:
            ensure_directory_populated()
            sname = lookup_stock_name_in_directory(code6)
        return build_a_stock_item(code6, stock_name=sname, adjust=adjust)

    # 6. 国内期货合约代码 (如 RB0, RB2505, CU2506, IF2509, AP0, AO0)
    m_fut = re.match(r"^([A-Z]{1,2}\d{1,4})(?:\.(?:SHF|SHFE|DCE|CZC|CZCE|INE|GFE|GFEX|CFE|CFFEX))?$", up)
    if m_fut:
        fut_sym = m_fut.group(1)
        is_main = bool(re.match(r"^[A-Z]{1,2}0$", fut_sym))
        cand_id = f"FUT_MAIN_{fut_sym}" if is_main else f"FUT_CONT_{fut_sym}"
        if cand_id in CATALOG_BY_ID:
            return CATALOG_BY_ID[cand_id]
        return build_custom_futures_item(fut_sym)

    # 7. 中文简称检索（例如直接传入 '赣锋锂业'、'宁德时代'、'贵州茅台'、'螺纹钢'）
    ensure_directory_populated()
    hits = search_security_directory(token, limit=5)
    if hits:
        best = hits[0]
        if best["sec_type"] == "STOCK" and adjust.lower() in ("hfq", "qfq", "none"):
            return build_a_stock_item(best["code"], stock_name=best["name"], adjust=adjust)
        target_id = best["default_dataset_id"]
        if target_id in CATALOG_BY_ID:
            return CATALOG_BY_ID[target_id]
        if best["sec_type"] == "STOCK":
            return build_a_stock_item(best["code"], stock_name=best["name"], adjust=adjust)

    # 兜底按期货自定义代码尝试
    return build_custom_futures_item(up)


# ==============================================================================
# 各市场数据抓取适配器
# ==============================================================================

def _fetch_a_stock_ohlcv(symbol_with_adj: str, start_date: Optional[str], end_date: Optional[str]) -> Tuple[pd.DataFrame, str]:
    """
    拉取沪深京 A 股日线：
    1. 优先使用腾讯证券接口 (stock_zh_a_hist_tx)，不触发东财 push2 限流，单次 0.2s 返回完整复权序列。
    2. 东方财富接口 (stock_zh_a_hist_em) 作为备用通道。
    统一量纲：成交量 volume 单位为【手(100股)】，成交额 turnover 单位为【元】，换手率 turnover_rate 单位为【%】。
    """
    import akshare as ak

    parts = symbol_with_adj.split(":")
    code6 = parts[0].strip()
    adj = parts[1].strip().lower() if len(parts) > 1 else "hfq"
    ak_adj = "" if adj == "none" else adj

    mkt_prefix, _ = infer_a_share_exchange(code6)
    s_arg = (start_date or "2010-01-01").replace("-", "")
    e_arg = (end_date or date.today().strftime("%Y-%m-%d")).replace("-", "")

    # 通道 1: 腾讯证券 (极速免限流)
    try:
        raw_tx = ak.stock_zh_a_hist_tx(
            symbol=f"{mkt_prefix}{code6}",
            start_date=s_arg,
            end_date=e_arg,
            adjust=ak_adj,
        )
        if raw_tx is not None and not raw_tx.empty:
            source = f"AKShare - 腾讯证券A股历史日线 (stock_zh_a_hist_tx, symbol={mkt_prefix}{code6}, adjust={adj})"
            df = pd.DataFrame(
                {
                    "trade_date": raw_tx["date"],
                    "open": _to_num(raw_tx["open"]),
                    "high": _to_num(raw_tx["high"]),
                    "low": _to_num(raw_tx["low"]),
                    "close": _to_num(raw_tx["close"]),
                    "settle": np.nan,
                    "volume": _to_num(raw_tx["volume"]) / 100.0,  # 股 -> 手
                    "open_interest": np.nan,
                    "turnover": _to_num(raw_tx["amount"]),
                    "turnover_rate": _to_num(raw_tx["turnover"]) * 100.0,  # 小数 -> %
                    "pct_chg": np.nan,
                }
            )
            df["pct_chg"] = df["close"].pct_change() * 100.0
            df = _filter_dates(df, start_date, end_date)
            return df, source
    except Exception as exc:
        logger.warning("腾讯证券 A 股通道失败 (%s), 切换东方财富备用通道: %s", code6, exc)

    # 通道 2: 东方财富备用
    raw_em = ak.stock_zh_a_hist_em(
        symbol=code6,
        period="daily",
        start_date=s_arg,
        end_date=e_arg,
        adjust=ak_adj,
    )
    source = f"AKShare - 东方财富A股历史日线 (stock_zh_a_hist_em, symbol={code6}, adjust={adj})"
    if raw_em is None or raw_em.empty:
        return pd.DataFrame(), source

    df = pd.DataFrame(
        {
            "trade_date": raw_em["日期"],
            "open": _to_num(raw_em["开盘"]),
            "high": _to_num(raw_em["最高"]),
            "low": _to_num(raw_em["最低"]),
            "close": _to_num(raw_em["收盘"]),
            "settle": np.nan,
            "volume": _to_num(raw_em["成交量"]),
            "open_interest": np.nan,
            "turnover": _to_num(raw_em["成交额"]),
            "turnover_rate": _to_num(raw_em["换手率"]) if "换手率" in raw_em.columns else np.nan,
            "pct_chg": _to_num(raw_em["涨跌幅"]) if "涨跌幅" in raw_em.columns else np.nan,
        }
    )
    df = _filter_dates(df, start_date, end_date)
    return df, source


def fetch_and_store_stock_financials(symbol: str, stock_name: str = "") -> Dict[str, Any]:
    """拉取个股新浪财经季度 F9 财务报表关键指标并存入 ts_stock_financials"""
    import akshare as ak

    code6 = re.sub(r"\D", "", symbol)[:6]
    if not code6:
        return {"status": "error", "error": "无效的股票代码"}

    if not stock_name:
        stock_name = lookup_stock_name_in_directory(code6) or code6

    raw = ak.stock_financial_abstract(symbol=code6)
    if raw is None or raw.empty:
        return {"status": "empty", "symbol": code6, "rows": 0}

    date_cols = [c for c in raw.columns if re.match(r"^\d{8}$", str(c))]
    melted = raw.melt(
        id_vars=["选项", "指标"],
        value_vars=date_cols,
        var_name="report_date_raw",
        value_name="val_raw",
    )
    melted["report_date"] = pd.to_datetime(melted["report_date_raw"], format="%Y%m%d", errors="coerce")
    melted["value"] = _to_num(melted["val_raw"])
    melted = melted.rename(columns={"选项": "section", "指标": "metric_name"})
    melted = melted.dropna(subset=["report_date", "value"])

    cnt = upsert_stock_financials(code6, stock_name, melted)
    return {"status": "success", "symbol": code6, "stock_name": stock_name, "financial_cells_stored": cnt}


def get_or_fetch_stock_financials(symbol: str) -> pd.DataFrame:
    """按需读取个股 F9 财务摘要：本地有则毫秒级直出，本地没有则自动联网拉取入库后返回"""
    code6 = re.sub(r"\D", "", symbol)[:6]
    piv = load_stock_financial_pivot(code6)
    if piv.empty:
        try:
            fetch_and_store_stock_financials(code6)
            piv = load_stock_financial_pivot(code6)
        except Exception as exc:
            logger.warning("拉取个股 F9 财务数据失败 (%s): %s", code6, exc)
    return piv


def _fetch_sw_index(sw_code: str, start_date: Optional[str], end_date: Optional[str]) -> Tuple[pd.DataFrame, str]:
    """拉取申万宏源研究官方行业指数日线 (index_hist_sw)"""
    import akshare as ak

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", urllib3.exceptions.InsecureRequestWarning)
        raw = ak.index_hist_sw(symbol=sw_code, period="day")

    source = f"AKShare - 申万宏源研究行业指数历史日线 (index_hist_sw, symbol={sw_code})"
    if raw is None or raw.empty:
        return pd.DataFrame(), source

    df = pd.DataFrame(
        {
            "trade_date": raw["日期"],
            "open": _to_num(raw["开盘"]),
            "high": _to_num(raw["最高"]),
            "low": _to_num(raw["最低"]),
            "close": _to_num(raw["收盘"]),
            "settle": np.nan,
            "volume": _to_num(raw["成交量"]),
            "open_interest": np.nan,
            "turnover": _to_num(raw["成交额"]),
            "turnover_rate": np.nan,
            "pct_chg": np.nan,
        }
    )
    df = _filter_dates(df, start_date, end_date)
    return df, source


def _fetch_cn_futures_ohlcv(symbol: str, start_date: Optional[str], end_date: Optional[str]) -> Tuple[pd.DataFrame, str]:
    import akshare as ak

    df_raw = pd.DataFrame()
    source = ""
    try:
        df_raw = ak.futures_zh_daily_sina(symbol=symbol)
        source = f"AKShare - 新浪财经国内期货日线 (futures_zh_daily_sina, symbol={symbol})"
    except Exception:
        df_raw = pd.DataFrame()

    if df_raw is not None and not df_raw.empty:
        col_map = {
            "date": "trade_date",
            "日期": "trade_date",
            "open": "open",
            "开盘价": "open",
            "high": "high",
            "最高价": "high",
            "low": "low",
            "最低价": "low",
            "close": "close",
            "收盘价": "close",
            "settle": "settle",
            "结算价": "settle",
            "动态结算价": "settle",
            "volume": "volume",
            "成交量": "volume",
            "hold": "open_interest",
            "持仓量": "open_interest",
            "turnover": "turnover",
            "成交额": "turnover",
        }
        df = df_raw.rename(columns={k: v for k, v in col_map.items() if k in df_raw.columns}).copy()
    else:
        s_arg = (start_date or "2010-01-01").replace("-", "")
        e_arg = (end_date or date.today().strftime("%Y-%m-%d")).replace("-", "")
        df_raw = ak.futures_main_sina(symbol=symbol, start_date=s_arg, end_date=e_arg)
        source = f"AKShare - 新浪主力连续期货接口 (futures_main_sina, symbol={symbol})"
        df = df_raw.rename(
            columns={
                "日期": "trade_date",
                "开盘价": "open",
                "最高价": "high",
                "最低价": "low",
                "收盘价": "close",
                "动态结算价": "settle",
                "结算价": "settle",
                "成交量": "volume",
                "持仓量": "open_interest",
            }
        ).copy()

    for num_col in ["open", "high", "low", "close", "settle", "volume", "open_interest", "turnover"]:
        if num_col in df.columns:
            df[num_col] = _to_num(df[num_col])
            if num_col in ("open", "high", "low", "close", "settle"):
                df.loc[df[num_col] <= 0, num_col] = np.nan
        else:
            df[num_col] = np.nan
    df["turnover_rate"] = np.nan
    df["pct_chg"] = np.nan
    df = _filter_dates(df, start_date, end_date)
    return df, source


def _fetch_spot_basis(symbol: str, start_date: Optional[str], end_date: Optional[str]) -> Tuple[pd.DataFrame, str]:
    import akshare as ak

    sym_upper = symbol.strip().upper()
    candidates = SPOT_QH_NAME_MAP.get(sym_upper, [symbol])
    try:
        tbl = ak.spot_price_table_qh()
        valid_names = set(tbl["品种名称"].astype(str).tolist())
        matched_qh = next((c for c in candidates if c in valid_names), None)
        if matched_qh:
            raw_qh = ak.spot_price_qh(symbol=matched_qh)
            if raw_qh is not None and not raw_qh.empty:
                source = f"AKShare - 99期货大宗商品期现历史走势 (spot_price_qh, symbol={matched_qh})"
                spot = _to_num(raw_qh["现货价格"])
                fut = _to_num(raw_qh["期货收盘价"])
                spot = spot.where(spot > 0, np.nan)
                fut = fut.where(fut > 0, np.nan)
                basis = spot - fut
                basis_rate = basis / spot * 100.0
                df = pd.DataFrame(
                    {
                        "trade_date": raw_qh["日期"],
                        "value": basis,
                        "spot_price": spot,
                        "futures_price": fut,
                        "basis_rate": basis_rate,
                        "extra_info": matched_qh,
                    }
                ).dropna(subset=["spot_price", "futures_price"])
                df = _filter_dates(df, start_date, end_date)
                return df, source
    except Exception as exc:
        logger.warning("99期货期现基差通道失败 (%s), 切换生意社分段备用通道: %s", sym_upper, exc)

    end_dt = pd.to_datetime(end_date).date() if end_date else date.today()
    req_start = pd.to_datetime(start_date).date() if start_date else (end_dt - timedelta(days=365))
    if req_start > end_dt:
        req_start = end_dt - timedelta(days=90)

    # 生意社单次查询窗口约 90 天，按 90 天分段循环拉取并拼接完整区间
    chunks: List[pd.DataFrame] = []
    cur_start = req_start
    while cur_start <= end_dt:
        cur_end = min(cur_start + timedelta(days=89), end_dt)
        try:
            chunk_raw = ak.futures_spot_price_daily(
                start_date=cur_start.strftime("%Y%m%d"),
                end_date=cur_end.strftime("%Y%m%d"),
                symbols=sym_upper,
            )
            if chunk_raw is not None and not chunk_raw.empty:
                chunks.append(chunk_raw)
        except Exception as exc:
            logger.warning("生意社基差分段拉取失败 (%s %s~%s): %s", sym_upper, cur_start, cur_end, exc)
        cur_start = cur_end + timedelta(days=1)

    source = f"AKShare - 生意社大宗商品期现基差 (futures_spot_price_daily 分段拉取, symbols={sym_upper})"
    if not chunks:
        return pd.DataFrame(), source

    df_raw = pd.concat(chunks, ignore_index=True)

    spot = _to_num(df_raw["spot_price"])
    fut = _to_num(df_raw["dominant_contract_price"])
    basis = spot - fut
    basis_rate = basis / spot.replace(0, np.nan) * 100.0
    df = pd.DataFrame(
        {
            "trade_date": pd.to_datetime(df_raw["date"].astype(str), format="%Y%m%d", errors="coerce"),
            "value": basis,
            "spot_price": spot,
            "futures_price": fut,
            "basis_rate": basis_rate,
            "extra_info": df_raw.get("dominant_contract", sym_upper),
        }
    ).dropna(subset=["trade_date"]).drop_duplicates(subset=["trade_date"], keep="last")
    df = _filter_dates(df, req_start.strftime("%Y-%m-%d"), end_dt.strftime("%Y-%m-%d"))
    return df, source


def _fetch_futures_inventory(symbol: str, start_date: Optional[str], end_date: Optional[str]) -> Tuple[pd.DataFrame, str]:
    import akshare as ak

    candidates = INVENTORY_CANDIDATES_MAP.get(symbol, [symbol, symbol.upper(), symbol.lower()])
    for cand in candidates:
        try:
            raw99 = ak.futures_inventory_99(symbol=cand)
            if raw99 is not None and not raw99.empty and (_to_num(raw99["库存"]).fillna(0) > 0).any():
                source = f"AKShare - 99期货大宗商品交易所库存数据 (futures_inventory_99, symbol={cand})"
                df = pd.DataFrame(
                    {
                        "trade_date": raw99["日期"],
                        "value": _to_num(raw99["库存"]),
                        "spot_price": np.nan,
                        "futures_price": _to_num(raw99["收盘价"]),
                        "basis_rate": np.nan,
                        "extra_info": cand,
                    }
                )
                df = _filter_dates(df, start_date, end_date)
                return df, source
        except Exception:
            continue

    last_exc = None
    for cand in candidates:
        try:
            df_raw = ak.futures_inventory_em(symbol=cand)
            if df_raw is not None and not df_raw.empty:
                source = f"AKShare - 东方财富期货库存/注册仓单 (futures_inventory_em, symbol={cand})"
                df = pd.DataFrame(
                    {
                        "trade_date": df_raw["日期"],
                        "value": _to_num(df_raw["库存"]),
                        "spot_price": np.nan,
                        "futures_price": np.nan,
                        "basis_rate": np.nan,
                        "extra_info": df_raw.get("增减", "").astype(str),
                    }
                )
                df = _filter_dates(df, start_date, end_date)
                return df, source
        except Exception as exc:
            last_exc = exc

    raise RuntimeError(f"无法获取期货库存数据 ({symbol}): {last_exc}")


def _fetch_foreign_futures(symbol: str, start_date: Optional[str], end_date: Optional[str]) -> Tuple[pd.DataFrame, str]:
    import akshare as ak

    sina_sym = FOREIGN_SINA_MAP.get(symbol.upper())
    if sina_sym:
        try:
            df_raw = ak.futures_foreign_hist_sina(symbol=sina_sym)
            if df_raw is not None and not df_raw.empty:
                source = f"AKShare - 新浪财经外盘期货历史日线 (futures_foreign_hist_sina, symbol={sina_sym})"
                settle_col = "settlement" if "settlement" in df_raw.columns else "s"
                df = pd.DataFrame(
                    {
                        "trade_date": df_raw["date"],
                        "open": _to_num(df_raw["open"]),
                        "high": _to_num(df_raw["high"]),
                        "low": _to_num(df_raw["low"]),
                        "close": _to_num(df_raw["close"]),
                        "settle": _to_num(df_raw[settle_col]) if settle_col in df_raw.columns else np.nan,
                        "volume": _to_num(df_raw["volume"]) if "volume" in df_raw.columns else np.nan,
                        "open_interest": _to_num(df_raw["position"]) if "position" in df_raw.columns else np.nan,
                        "turnover": np.nan,
                        "turnover_rate": np.nan,
                        "pct_chg": np.nan,
                    }
                )
                for pcol in ["open", "high", "low", "close", "settle"]:
                    df.loc[df[pcol] <= 0, pcol] = np.nan
                df = _filter_dates(df, start_date, end_date)
                return df, source
        except Exception:
            pass

    import yfinance as yf

    df_yf = yf.download(symbol, start=start_date or "2010-01-01", end=end_date or None, progress=False, auto_adjust=False)
    source = f"Yahoo Finance 外盘期货日线 (yfinance, symbol={symbol})"
    if df_yf is None or df_yf.empty:
        return pd.DataFrame(), source
    if isinstance(df_yf.columns, pd.MultiIndex):
        df_yf.columns = df_yf.columns.get_level_values(0)
    df = df_yf.reset_index().rename(
        columns={"Date": "trade_date", "Open": "open", "High": "high", "Low": "low", "Close": "close", "Volume": "volume"}
    )
    df["settle"] = np.nan
    df["open_interest"] = np.nan
    df["turnover"] = np.nan
    df["turnover_rate"] = np.nan
    df["pct_chg"] = np.nan
    df = _filter_dates(df, start_date, end_date)
    return df, source


def _fetch_cn_index(symbol: str, start_date: Optional[str], end_date: Optional[str]) -> Tuple[pd.DataFrame, str]:
    import akshare as ak

    try:
        df_raw = ak.index_zh_daily_sina(symbol=symbol)
        source = f"AKShare - 新浪国内股票指数日线 (index_zh_daily_sina, symbol={symbol})"
    except Exception:
        df_raw = ak.index_zh_daily_em(symbol=symbol)
        source = f"AKShare - 东方财富国内股票指数日线 (index_zh_daily_em, symbol={symbol})"

    df = df_raw.rename(
        columns={
            "date": "trade_date",
            "日期": "trade_date",
            "open": "open",
            "high": "high",
            "low": "low",
            "close": "close",
            "volume": "volume",
            "amount": "turnover",
        }
    ).copy()
    for c in ["open", "high", "low", "close", "volume", "turnover"]:
        df[c] = _to_num(df[c]) if c in df.columns else np.nan
    df["settle"] = np.nan
    df["open_interest"] = np.nan
    df["turnover_rate"] = np.nan
    df["pct_chg"] = np.nan
    df = _filter_dates(df, start_date, end_date)
    return df, source


def _fetch_macro_cn(symbol: str, start_date: Optional[str], end_date: Optional[str]) -> Tuple[pd.DataFrame, str]:
    import akshare as ak

    if symbol == "CN10Y":
        raw = ak.bond_zh_us_yield_em(start_date=(start_date or "2010-01-01").replace("-", ""))
        source = "AKShare - 东方财富中美国债收益率历史序列 (bond_zh_us_yield_em -> 中国国债收益率10年)"
        df = pd.DataFrame(
            {
                "trade_date": pd.to_datetime(raw["日期"], errors="coerce"),
                "value": _to_num(raw["中国国债收益率10年"]),
            }
        ).dropna(subset=["trade_date", "value"])
    elif symbol == "PPI_YOY":
        raw = ak.macro_china_ppi()
        source = "AKShare - 国家统计局中国 PPI 工业品出厂价格同比 (macro_china_ppi -> 当月同比增长)"
        df = pd.DataFrame(
            {
                "trade_date": _parse_cn_month_to_monthend(raw["月份"]),
                "value": _to_num(raw["当月同比增长"]),
            }
        ).dropna(subset=["trade_date", "value"])
    elif symbol == "CPI_YOY":
        raw = ak.macro_china_cpi()
        source = "AKShare - 国家统计局中国 CPI 居民消费价格同比 (macro_china_cpi -> 全国-同比增长)"
        df = pd.DataFrame(
            {
                "trade_date": _parse_cn_month_to_monthend(raw["月份"]),
                "value": _to_num(raw["全国-同比增长"]),
            }
        ).dropna(subset=["trade_date", "value"])
    elif symbol == "PMI_MFG":
        raw = ak.macro_china_pmi()
        source = "AKShare - 国家统计局中国官方制造业 PMI (macro_china_pmi -> 制造业-指数)"
        df = pd.DataFrame(
            {
                "trade_date": _parse_cn_month_to_monthend(raw["月份"]),
                "value": _to_num(raw["制造业-指数"]),
            }
        ).dropna(subset=["trade_date", "value"])
    elif symbol == "M2_YOY":
        raw = ak.macro_china_money_supply_em()
        source = "AKShare - 中国人民银行 M2 货币供应同比 (macro_china_money_supply_em -> 货币和准货币(M2)-同比增长)"
        df = pd.DataFrame(
            {
                "trade_date": _parse_cn_month_to_monthend(raw["月份"]),
                "value": _to_num(raw["货币和准货币(M2)-同比增长"]),
            }
        ).dropna(subset=["trade_date", "value"])
    else:
        raise ValueError(f"暂未配置的宏观指标代码: {symbol}")

    df["spot_price"] = np.nan
    df["futures_price"] = np.nan
    df["basis_rate"] = np.nan
    df["extra_info"] = symbol
    df = _filter_dates(df, start_date, end_date)
    return df, source


# ==============================================================================
# 对外统一拉取、按需自动缓存与批量增量更新主入口
# ==============================================================================

def fetch_and_store(
    dataset_id: Optional[str] = None,
    custom_symbol: Optional[str] = None,
    start_date: Optional[str] = "2018-01-01",
    end_date: Optional[str] = None,
    mode: str = "incremental",
    adjust: str = "hfq",
    with_financials: bool = True,
) -> Dict[str, Any]:
    """
    统一数据拉取与本地 DuckDB 幂等落盘主入口。
    支持传入预置 dataset_id、6 位 A 股代码、股票中文名、申万行业代码或任意期货合约代码。
    若拉取的是 A 股个股且本地尚无其 F9 财务数据，会自动一并缓存该股季度财务关键指标。
    """
    try:
        item = resolve_any_identifier(dataset_id=dataset_id, custom_symbol=custom_symbol, adjust=adjust)
        existing = get_dataset_meta(item.dataset_id)

        effective_mode = mode
        effective_start = start_date
        # 前复权 (qfq) 每次分红除权后会重算全部历史价格，增量拼接会导致除权日断裂，必须强制全量刷新
        if item.fetcher_type == "a_stock" and item.symbol.lower().endswith(":qfq"):
            effective_mode = "full"
            if existing and existing.get("start_date"):
                prev_start = str(pd.to_datetime(existing["start_date"]).date())
                effective_start = min(prev_start, start_date) if start_date else prev_start
        elif mode == "incremental" and existing and existing.get("end_date"):
            prev_end = pd.to_datetime(existing["end_date"]).date()
            lookback = 45 if item.freq == "M" else 5
            effective_start = (prev_end - timedelta(days=lookback)).strftime("%Y-%m-%d")

        ft = item.fetcher_type
        if ft in ("futures_main", "futures_contract"):
            df, source = _fetch_cn_futures_ohlcv(item.symbol, effective_start, end_date)
        elif ft == "a_stock":
            df, source = _fetch_a_stock_ohlcv(item.symbol, effective_start, end_date)
        elif ft == "sw_index":
            df, source = _fetch_sw_index(item.symbol, effective_start, end_date)
        elif ft == "spot_basis":
            df, source = _fetch_spot_basis(item.symbol, effective_start, end_date)
        elif ft == "futures_inventory":
            df, source = _fetch_futures_inventory(item.symbol, effective_start, end_date)
        elif ft == "foreign_futures":
            df, source = _fetch_foreign_futures(item.symbol, effective_start, end_date)
        elif ft == "cn_index":
            df, source = _fetch_cn_index(item.symbol, effective_start, end_date)
        elif ft == "macro_cn":
            df, source = _fetch_macro_cn(item.symbol, effective_start, end_date)
        else:
            raise ValueError(f"未知的 fetcher_type: {ft}")

        meta_dict = {
            "dataset_id": item.dataset_id,
            "name": item.name,
            "category": item.category,
            "sub_category": item.sub_category,
            "exchange": item.exchange,
            "fetcher_type": item.fetcher_type,
            "symbol": item.symbol,
            "freq": item.freq,
            "unit": item.unit,
            "table_type": item.table_type,
            "default_field": item.default_field,
            "source": source,
            "notes": item.notes,
        }

        if item.table_type == "ohlcv":
            db_res = upsert_ohlcv_dataset(meta_dict, df, mode=effective_mode)
        else:
            db_res = upsert_series_dataset(meta_dict, df, mode=effective_mode)

        fin_info = None
        if ft == "a_stock" and with_financials:
            code6 = item.symbol.split(":")[0]
            if load_stock_financial_pivot(code6).empty:
                try:
                    fin_info = fetch_and_store_stock_financials(code6, stock_name=item.name.split(" ")[0])
                except Exception as exc:
                    logger.warning("自动补充拉取个股 F9 财务数据失败 (%s): %s", code6, exc)
                    fin_info = None

        out = {
            "status": "success",
            **db_res,
            "source": source,
        }
        if fin_info:
            out["financials_cached"] = fin_info.get("financial_cells_stored", 0)
        return out
    except Exception as exc:
        target_id = dataset_id or custom_symbol or "unknown"
        logger.error("数据拉取/入库失败 (%s): %s", target_id, exc)
        log_fetch_error(target_id, mode, str(exc))
        return {
            "status": "error",
            "dataset_id": target_id,
            "error": str(exc),
        }


def ensure_dataset_ready(
    identifier: str,
    start_date: str = "2018-01-01",
    adjust: str = "hfq",
) -> str:
    """
    智能按需拉取保证器：
    给定任意标识符（dataset_id / 6位A股代码 / 股票简称 / 期货合约 / 申万指数），
    若本地 DuckDB 尚未缓存，自动立即联网拉取并永久写入本地 DuckDB，返回规范化后的 dataset_id。
    """
    item = resolve_any_identifier(dataset_id=identifier, adjust=adjust)
    existing = get_dataset_meta(item.dataset_id)
    if not existing or existing.get("row_count", 0) == 0:
        fetch_and_store(dataset_id=item.dataset_id, start_date=start_date, mode="full", adjust=adjust)
    return item.dataset_id


def batch_update_stored_datasets() -> List[Dict[str, Any]]:
    stored = list_stored_datasets()
    if stored.empty:
        return []
    results = []
    for dsid in stored["dataset_id"].tolist():
        results.append(fetch_and_store(dataset_id=dsid, mode="incremental"))
    return results
