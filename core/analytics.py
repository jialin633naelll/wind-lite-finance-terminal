"""
类 Wind 多序列对比、价差/比价引擎与学术论文计量统计模块 (core/analytics.py)

提供四大能力：
1. 多品种/混频时间序列对齐与重采样（日度 / 周度 / 月度，支持交集 Inner Join 或前值填充 ffill，解决内外盘节假日错位与宏观混频对齐痛点）。
2. 大宗商品产业链价差与比价计算（如卷螺差 RB-HC、螺矿比 RB/I、金银比 1000*AU/AG、油粕比 Y/M、期现基差率）。
3. 起点=100 归一化净值与对数收益率序列转换。
4. 论文级《描述性统计与 ADF 单位根平稳性检验表》一键生成（对标《金融研究》《期货与金融衍生品》实证表格规范）。
"""

from __future__ import annotations

import warnings
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd
from scipy import stats as sp_stats
from statsmodels.tsa.stattools import adfuller

from core.db import get_dataset_meta, load_dataset_df
from core.fetcher import ensure_dataset_ready

FIELD_LABELS: Dict[str, str] = {
    "close": "收盘价",
    "settle": "结算价",
    "open": "开盘价",
    "high": "最高价",
    "low": "最低价",
    "volume": "成交量",
    "open_interest": "持仓量",
    "turnover": "成交额",
    "turnover_rate": "换手率(%)",
    "pct_chg": "涨跌幅(%)",
    "value": "指标值/基差",
    "spot_price": "现货价",
    "futures_price": "主力期货价",
    "basis_rate": "基差率(%)",
}


def get_available_fields(table_type: str, fetcher_type: str = "") -> List[str]:
    if table_type == "ohlcv":
        if fetcher_type == "a_stock":
            return ["close", "turnover_rate", "turnover", "volume", "pct_chg", "open", "high", "low"]
        if fetcher_type in ("cn_index", "sw_index"):
            return ["close", "turnover", "volume", "pct_chg", "open", "high", "low"]
        return ["close", "settle", "open_interest", "volume", "pct_chg", "open", "high", "low"]
    return ["value", "spot_price", "futures_price", "basis_rate"]


def build_aligned_panel(
    selections: List[Dict[str, str]],
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    freq: str = "D",
    agg: str = "last",
    join_mode: str = "inner",
    ffill: bool = False,
    auto_fetch: bool = True,
) -> tuple[pd.DataFrame, List[Dict[str, Any]]]:
    """
    将多个选定的数据集与字段合并为按日期对齐的宽表 (Panel/Time-Series Wide Table)。

    selections 元素示例:
        {"dataset_id": "FUT_MAIN_RB0", "field": "close", "alias": "螺纹钢_收盘价"}
    freq:
        "D" (原始日度), "W" (周度-周五), "M" (月度-月末)
    agg:
        "last" (期末值) 或 "mean" (期均值)
    join_mode:
        "inner" (仅保留所有序列共同有效日期) 或 "outer" (日期并集)
    """
    series_list: List[pd.Series] = []
    provenance: List[Dict[str, Any]] = []
    used_names: Dict[str, int] = {}

    for sel in selections:
        raw_id = sel["dataset_id"]
        ds_id = ensure_dataset_ready(raw_id, start_date=start_date or "2018-01-01") if auto_fetch else raw_id
        meta = get_dataset_meta(ds_id)
        if not meta:
            continue
        field = sel.get("field") or meta.get("default_field", "close")
        df = load_dataset_df(ds_id, start_date=start_date, end_date=end_date)
        if df.empty or field not in df.columns:
            continue

        s = df.set_index("trade_date")[field].astype(float).dropna()
        if s.empty:
            continue

        # 频率重采样（混频回归与周/月度平滑必备）
        if freq == "W":
            s = s.resample("W-FRI").last() if agg == "last" else s.resample("W-FRI").mean()
            s = s.dropna()
        elif freq == "M":
            s = s.resample("ME").last() if agg == "last" else s.resample("ME").mean()
            s = s.dropna()

        raw_alias = sel.get("alias") or f"{meta['name']}_{FIELD_LABELS.get(field, field)}"
        if raw_alias in used_names:
            used_names[raw_alias] += 1
            alias = f"{raw_alias}_{used_names[raw_alias]}"
        else:
            used_names[raw_alias] = 1
            alias = raw_alias

        s.name = alias
        series_list.append(s)

        provenance.append(
            {
                "列名(变量名)": alias,
                "数据集ID": ds_id,
                "品种/指标名称": meta["name"],
                "提取字段": f"{field} ({FIELD_LABELS.get(field, field)})",
                "交易所/机构": meta.get("exchange", ""),
                "原始频率": meta.get("freq", ""),
                "输出频率": freq,
                "单位": meta.get("unit", ""),
                "数据来源": meta.get("source", ""),
                "最后入库时间": str(meta.get("updated_at", ""))[:19],
                "口径说明": meta.get("notes", ""),
            }
        )

    if not series_list:
        return pd.DataFrame(), provenance

    how = "inner" if join_mode == "inner" else "outer"
    panel = pd.concat(series_list, axis=1, join=how).sort_index()
    if ffill:
        panel = panel.ffill()
    if join_mode == "inner":
        panel = panel.dropna(how="any")

    panel.index.name = "trade_date"
    return panel, provenance


def normalize_base100(panel: pd.DataFrame) -> pd.DataFrame:
    """将各列以首个非空观测值归一化为 100，用于不同单价品种同屏涨跌幅对比"""
    if panel.empty:
        return panel
    normed = pd.DataFrame(index=panel.index)
    for col in panel.columns:
        valid = panel[col].dropna()
        if not valid.empty and valid.iloc[0] != 0:
            normed[col] = panel[col] / valid.iloc[0] * 100.0
    return normed


def compute_returns(panel: pd.DataFrame, method: str = "log") -> pd.DataFrame:
    """
    计算收益率序列（单位：%）：
    - method='log': 对数收益率 ln(P_t / P_{t-1}) * 100（仅适用于全正价格序列，学术论文首选）
    - method='simple': 简单涨跌幅 (P_t - P_{t-1}) / |P_{t-1}| * 100
    """
    if panel.empty:
        return panel
    ret = pd.DataFrame(index=panel.index)
    for col in panel.columns:
        s = panel[col]
        if method == "log" and (s.dropna() > 0).all():
            ret[f"{col}_对数收益率(%)"] = np.log(s / s.shift(1)) * 100.0
        else:
            ret[f"{col}_涨跌幅(%)"] = s.pct_change() * 100.0
    return ret.dropna(how="all")


def compute_spread_or_ratio(
    panel: pd.DataFrame,
    col_a: str,
    col_b: str,
    mode: str = "diff",
    weight_a: float = 1.0,
    weight_b: float = 1.0,
) -> pd.Series:
    """
    计算双品种/期现衍生指标：
    - diff: 线性价差 = weight_a * A - weight_b * B （如基差、跨期价差、卷螺差、提油压榨价差）
    - ratio: 比价 = (weight_a * A) / (weight_b * B) （如螺矿比 RB/I、金银比 1000*AU/AG、油粕比 Y/M）
    - basis_pct: 相对百分比价差 = (A - B) / A * 100%
    """
    a = panel[col_a] * float(weight_a)
    b = panel[col_b] * float(weight_b)

    if mode == "ratio":
        res = a / b.replace(0, np.nan)
        w_str = f"({weight_a:g}*{col_a}) / ({weight_b:g}*{col_b})" if (weight_a != 1 or weight_b != 1) else f"{col_a} / {col_b}"
        res.name = f"比价[{w_str}]"
    elif mode == "basis_pct":
        res = (panel[col_a] - panel[col_b]) / panel[col_a].replace(0, np.nan) * 100.0
        res.name = f"相对价差率%[({col_a}-{col_b})/{col_a}]"
    else:
        res = a - b
        w_str = f"{weight_a:g}*{col_a} - {weight_b:g}*{col_b}" if (weight_a != 1 or weight_b != 1) else f"{col_a} - {col_b}"
        res.name = f"价差[{w_str}]"
    return res


def compute_academic_summary(df: pd.DataFrame, adf_regression: str = "c") -> pd.DataFrame:
    """
    生成金融学实证论文标准《描述性统计、Jarque-Bera 正态性检验与 ADF 单位根平稳性检验表》。
    - adf_regression: 'c'(含常数项，默认), 'ct'(含常数项与趋势项), 'n'(无常数项)
    """
    reg_mode = adf_regression if adf_regression in ("c", "ct", "n") else "c"
    rows: List[Dict[str, Any]] = []
    for col in df.columns:
        s = pd.to_numeric(df[col], errors="coerce").dropna()
        n = len(s)
        if n < 3:
            continue

        jb_stat = np.nan
        jb_p = np.nan
        if n >= 8 and s.nunique() > 2:
            try:
                jb_res = sp_stats.jarque_bera(s.values)
                jb_stat = float(jb_res.statistic)
                jb_p = float(jb_res.pvalue)
            except Exception:
                pass

        adf_stat = np.nan
        adf_p = np.nan
        stationarity = "样本过短"
        if n >= 12 and s.nunique() > 2:
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", FutureWarning)
                    adf_res = adfuller(s.values, regression=reg_mode, autolag="AIC")
                adf_stat = float(adf_res[0])
                adf_p = float(adf_res[1])
                if adf_p < 0.01:
                    stationarity = "平稳 (1%显著***)"
                elif adf_p < 0.05:
                    stationarity = "平稳 (5%显著**)"
                elif adf_p < 0.10:
                    stationarity = "弱平稳 (10%显著*)"
                else:
                    stationarity = "非平稳 (存在单位根)"
            except Exception:
                stationarity = "检验未收敛"

        rows.append(
            {
                "变量名称": col,
                "样本量(N)": int(n),
                "均值(Mean)": round(float(s.mean()), 4),
                "标准差(Std)": round(float(s.std(ddof=1)), 4),
                "最小值(Min)": round(float(s.min()), 4),
                "中位数(Median)": round(float(s.median()), 4),
                "最大值(Max)": round(float(s.max()), 4),
                "偏度(Skew)": round(float(sp_stats.skew(s, bias=False)), 4) if n > 3 else np.nan,
                "峰度(Kurt)": round(float(sp_stats.kurtosis(s, fisher=False, bias=False)), 4) if n > 3 else np.nan,
                "JB统计量": round(jb_stat, 4) if not np.isnan(jb_stat) else None,
                "JB_p值": round(jb_p, 4) if not np.isnan(jb_p) else None,
                "ADF统计量": round(adf_stat, 4) if not np.isnan(adf_stat) else None,
                "ADF_p值": round(adf_p, 4) if not np.isnan(adf_p) else None,
                "ADF平稳性结论": stationarity,
            }
        )

    return pd.DataFrame(rows)
