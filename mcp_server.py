"""
反重力 (Antigravity) 全局本地金融数据库 MCP Server (mcp_server.py)

覆盖市场：
- 国内五大期交所大宗商品主力连续与具体交割月合约（含收盘价 close + 结算价 settle + 持仓量 open_interest）
- 大宗商品期现基差与交易所仓单库存
- 沪深京全市场 5500+ 只 A 股个股日线（支持后复权 hfq / 前复权 qfq / 不复权 none）与季度 F9 财务关键指标
- A 股宽基指数与申万一级/二级行业指数
- 中金所股指/国债期货、外盘商品对照 (COMEX/NYMEX/CBOT) 及中国宏观经济指标库 (EDB)

智能按需拉取机制：
所有对比预览与导出工具均默认开启 `auto_fetch=True`，若请求的代码尚未存在于本地 DuckDB，会自动从上游开源权威接口下载并永久缓存至本地库。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from mcp.server.mcpserver import MCPServer

from core.analytics import (
    build_aligned_panel,
    compute_academic_summary,
    compute_returns,
    compute_spread_or_ratio,
)
from core.catalog import search_catalog
from core.db import (
    ensure_db_initialized,
    get_db_path,
    inspect_dataset_health,
    list_stored_datasets,
    run_readonly_sql,
    search_security_directory,
)
from core.exporter import export_dataframe_to_file
from core.fetcher import (
    ensure_directory_populated,
    fetch_and_store,
    get_or_fetch_stock_financials,
)

mcp = MCPServer(
    "cn-futures-db",
    instructions=(
        "本地万得级金融研究数据库 (DuckDB + AKShare)。"
        "支持国内大宗商品与金融期货、期现基差、库存仓单、全市场A股股票(前/后/不复权及F9季度财务)、宽基与申万行业指数、外盘及宏观EDB的自动按需拉取、对比分析、ADF平稳性检验预览与 Excel/CSV 导出。"
    ),
)


def _df_to_text_block(df: pd.DataFrame, max_rows: int = 20) -> str:
    if df is None or df.empty:
        return "(无数据)"
    work = df.copy()
    if len(work) > max_rows:
        half = max_rows // 2
        head_str = work.head(half).to_string()
        tail_str = work.tail(max_rows - half).to_string()
        return f"[前 {half} 行]\n```\n{head_str}\n```\n[后 {max_rows - half} 行 (共 {len(work)} 行)]\n```\n{tail_str}\n```"
    return f"```\n{work.to_string()}\n```"


@mcp.tool()
def search_preset_catalog(keyword: str = "", category: str = "全部") -> str:
    """
    检索证券与品种目录（同时检索预置期货/指数/宏观目录，以及沪深京全市场 5500+ 只 A 股股票字典）。
    - keyword: 关键词或代码，例如 '螺纹', '601899', '紫金', '赣锋', '申万', '801050', '基差', 'PPI'
    - category: 可选板块过滤，默认 '全部'
    """
    ensure_directory_populated()
    if keyword.strip():
        dir_hits = search_security_directory(keyword.strip(), limit=30)
        if dir_hits:
            lines = [f"键盘精灵检索 '{keyword}' 匹配到 {len(dir_hits)} 项 (数据库: `{get_db_path()}`):"]
            for h in dir_hits:
                st = f"本地已存({h['row_count']}条, 至{h['end_date']})" if h["is_stored"] else "未入库(调用时自动按需下载)"
                lines.append(
                    f"- {h['default_dataset_id']} | 代码:{h['code']} | {h['name']} | 类型:{h['sec_type']} | 市场:{h['exchange']} | [{st}]"
                )
            return "\n".join(lines)

    items = search_catalog(keyword=keyword, category=category)
    if not items:
        return f"未匹配到 '{keyword}'。若为有效6位A股代码或国内期货合约代码(如 RB2510)，可直接传入 fetch_or_update_dataset 或 preview_and_compare 自动拉取。"

    stored_df = list_stored_datasets()
    stored_map: Dict[str, Dict[str, Any]] = {r["dataset_id"]: r.to_dict() for _, r in stored_df.iterrows()} if not stored_df.empty else {}
    lines = [f"预置目录共 {len(items)} 项:"]
    for it in items:
        st = stored_map.get(it.dataset_id)
        tag = f"已入库: {st['start_date']}~{st['end_date']} ({st['row_count']}条)" if st else "未入库"
        lines.append(f"- {it.dataset_id} | {it.name} | {it.category} | 频率:{it.freq} | 单位:{it.unit} | [{tag}]")
    return "\n".join(lines)


@mcp.tool()
def list_local_datasets(keyword: str = "") -> str:
    """查看本地 DuckDB 数据库已下载缓存的所有期货、股票、指数与宏观数据集。"""
    ensure_db_initialized()
    df = list_stored_datasets(keyword=keyword)
    if df.empty:
        return "本地数据库暂无已缓存数据集。"
    cols = ["dataset_id", "name", "category", "freq", "unit", "start_date", "end_date", "row_count", "updated_at"]
    view = df[cols].copy()
    view["updated_at"] = view["updated_at"].astype(str).str.slice(0, 19)
    return f"本地 DuckDB 已缓存 {len(view)} 个数据集:\n" + _df_to_text_block(view, max_rows=80)


@mcp.tool()
def fetch_or_update_dataset(
    dataset_id: str = "",
    custom_symbol: str = "",
    start_date: str = "2018-01-01",
    end_date: str = "",
    mode: str = "incremental",
    adjust: str = "hfq",
) -> str:
    """
    按需拉取或增量更新任意期货、A股股票、申万行业指数、宽基指数、期现基差、库存或宏观指标至本地 DuckDB。
    - dataset_id / custom_symbol: 支持预置ID(如 'FUT_MAIN_RB0', 'SW_IDX_801050')、任意6位A股代码(如 '600519', '002460')、A股中文简称(如 '宁德时代')、或任意期货交割月合约(如 'RB2510', 'IF2509')。
    - adjust: A股复权口径，'hfq'(后复权，学术论文计算股票收益率标准，默认)、'qfq'(前复权，看盘用)、'none'(不复权)。
    - mode: 'incremental'(增量补充最新数据) 或 'full'(全量重拉)。
    """
    target = dataset_id or custom_symbol
    if not target:
        return "错误：请提供 dataset_id 或证券/期货代码。"

    res = fetch_and_store(
        dataset_id=target,
        start_date=start_date or None,
        end_date=end_date or None,
        mode=mode,
        adjust=adjust,
    )
    return json.dumps(res, ensure_ascii=False, indent=2)


@mcp.tool()
def get_stock_f9_financials(symbol: str, quarters: int = 16) -> str:
    """
    获取任意 A 股上市公司的季度 F9 财务报表关键指标（含营业总收入、归母净利润、扣非净利润、EPS、BPS、ROE%、毛利率%、净利率%、资产负债率%）。
    若本地 DuckDB 尚未缓存该公司财报，将自动从新浪财经拉取并永久存入本地 ts_stock_financials 表。
    - symbol: 6位股票代码（如 '601899', '002460', '600519'）
    """
    piv = get_or_fetch_stock_financials(symbol)
    if piv.empty:
        return f"未获取到股票 {symbol} 的财务报表摘要数据，请检查代码是否为有效 A 股代码。"
    return f"股票 {symbol} 最近 {min(quarters, len(piv))} 个报告期 F9 核心财务指标:\n" + _df_to_text_block(piv.head(quarters), max_rows=quarters)


@mcp.tool()
def preview_and_compare(
    dataset_ids: List[str],
    fields: Optional[List[str]] = None,
    start_date: str = "",
    end_date: str = "",
    freq: str = "D",
    agg: str = "last",
    join_mode: str = "inner",
    ffill: bool = False,
    spread_mode: str = "none",
    weight_a: float = 1.0,
    weight_b: float = 1.0,
    include_log_returns: bool = False,
    adf_regression: str = "c",
    preview_rows: int = 16,
    auto_fetch: bool = True,
) -> str:
    """
    跨市场对齐 1~N 个序列（支持期货 + A股个股 + 申万行业指数 + 期现基差 + 宏观指标混搭），若本地未入库则自动按需拉取入库，
    计算价差/比价/收益率，并返回首尾预览 + 论文级描述性统计与 ADF 单位根平稳性检验表 + 相关系数矩阵。
    - dataset_ids: 标识符列表，可直接混传如 ['FUT_MAIN_LC0', '002460'] 或 ['FUT_MAIN_RB0', 'SW_IDX_801040']。
    - fields: 对应提取字段列表（期货可选 close/settle/open_interest/volume；股票可选 close/turnover_rate/turnover/pct_chg；基差宏观可选 value/spot_price/basis_rate）。
    - freq: 'D'(日度), 'W'(周度), 'M'(月度，适合与宏观指标对齐)。
    - spread_mode: 'none', 'diff'(w1*A - w2*B), 'ratio'(w1*A / w2*B), 'basis_pct'((A-B)/A*100%)。
    """
    selections = []
    for idx, ds_id in enumerate(dataset_ids):
        fld = fields[idx] if (fields and idx < len(fields)) else ""
        selections.append({"dataset_id": ds_id, "field": fld})

    panel, _ = build_aligned_panel(
        selections=selections,
        start_date=start_date or None,
        end_date=end_date or None,
        freq=freq,
        agg=agg,
        join_mode=join_mode,
        ffill=ffill,
        auto_fetch=auto_fetch,
    )
    if panel.empty:
        return "查询结果为空：请检查所选品种在指定日期区间内是否存在交集（日度数据与月度宏观对齐时请设置 freq='M'）。"

    if spread_mode in ("diff", "ratio", "basis_pct") and panel.shape[1] >= 2:
        col_a, col_b = panel.columns[0], panel.columns[1]
        derived = compute_spread_or_ratio(panel, col_a, col_b, mode=spread_mode, weight_a=weight_a, weight_b=weight_b)
        panel[derived.name] = derived

    target_for_stats = panel.copy()
    ret_df = compute_returns(panel.iloc[:, : len(selections)], method="log") if (include_log_returns or panel.shape[1] >= 2) else pd.DataFrame()
    if include_log_returns and not ret_df.empty:
        target_for_stats = pd.concat([panel, ret_df], axis=1)

    summary_df = compute_academic_summary(target_for_stats, adf_regression=adf_regression)
    corr_df = panel.corr().round(4) if panel.shape[1] >= 2 else None
    ret_corr_df = ret_df.corr().round(4) if (not ret_df.empty and ret_df.shape[1] >= 2) else None

    out = [
        "### 1. 对齐样本概览",
        f"- 有效区间: `{panel.index.min().strftime('%Y-%m-%d')}` 至 `{panel.index.max().strftime('%Y-%m-%d')}` (共 **{len(panel)}** 期, 频率 `{freq}`)",
        "\n### 2. 数据首尾预览",
        _df_to_text_block(panel.round(4), max_rows=preview_rows),
        "\n### 3. 论文描述性统计、Jarque-Bera 与 ADF 单位根平稳性检验",
        _df_to_text_block(summary_df, max_rows=30),
    ]
    if ret_corr_df is not None:
        out.append("\n### 4. 收益率 Pearson 相关系数矩阵（避免价格非平稳伪相关）")
        out.append(_df_to_text_block(ret_corr_df, max_rows=20))
    if corr_df is not None:
        out.append("\n### 5. 价格水平 Pearson 相关系数矩阵")
        out.append(_df_to_text_block(corr_df, max_rows=20))
    return "\n".join(out)


@mcp.tool()
def export_research_data(
    dataset_ids: List[str],
    fmt: str = "xlsx",
    output_path: str = "",
    fields: Optional[List[str]] = None,
    start_date: str = "",
    end_date: str = "",
    freq: str = "D",
    agg: str = "last",
    join_mode: str = "inner",
    ffill: bool = False,
    spread_mode: str = "none",
    weight_a: float = 1.0,
    weight_b: float = 1.0,
    include_returns: bool = False,
    utf8_bom: bool = True,
    auto_fetch: bool = True,
) -> str:
    """
    按需拉取并对齐 1~N 个期货/股票/指数/宏观序列，导出为论文级 Excel (.xlsx 含 Data + Descriptive_Stats + Metadata_Provenance 三工作表) 或 CSV (.csv)。
    """
    selections = []
    for idx, ds_id in enumerate(dataset_ids):
        fld = fields[idx] if (fields and idx < len(fields)) else ""
        selections.append({"dataset_id": ds_id, "field": fld})

    panel, provenance = build_aligned_panel(
        selections=selections,
        start_date=start_date or None,
        end_date=end_date or None,
        freq=freq,
        agg=agg,
        join_mode=join_mode,
        ffill=ffill,
        auto_fetch=auto_fetch,
    )
    if panel.empty:
        return "导出失败：所选数据集为空或日期无交集。"

    if spread_mode in ("diff", "ratio", "basis_pct") and panel.shape[1] >= 2:
        col_a, col_b = panel.columns[0], panel.columns[1]
        derived = compute_spread_or_ratio(panel, col_a, col_b, mode=spread_mode, weight_a=weight_a, weight_b=weight_b)
        panel[derived.name] = derived

    if include_returns:
        ret_df = compute_returns(panel.iloc[:, : len(selections)], method="log")
        panel = pd.concat([panel, ret_df], axis=1)

    summary_df = compute_academic_summary(panel)
    prefix = "_".join(str(x).replace(":", "_") for x in dataset_ids[:3]).lower()
    saved_path = export_dataframe_to_file(
        df=panel,
        fmt=fmt,
        output_path=output_path or None,
        filename_prefix=prefix,
        provenance=provenance,
        summary_df=summary_df,
        utf8_bom=utf8_bom,
    )

    return json.dumps(
        {
            "status": "exported",
            "format": fmt,
            "file_path": str(saved_path),
            "rows": int(len(panel)),
            "columns": list(panel.columns),
            "start_date": panel.index.min().strftime("%Y-%m-%d"),
            "end_date": panel.index.max().strftime("%Y-%m-%d"),
        },
        ensure_ascii=False,
        indent=2,
    )


@mcp.tool()
def check_dataset_health(dataset_id: str) -> str:
    """对本地已缓存数据集执行质量体检（检查缺失值、结算价完整性、异常跳空）。"""
    return json.dumps(inspect_dataset_health(dataset_id), ensure_ascii=False, indent=2)


@mcp.tool()
def query_duckdb_sql(sql: str, limit: int = 100) -> str:
    """
    对本地 DuckDB 执行只读 SQL 查询（表包含: `datasets`, `ts_futures_ohlcv`, `ts_series`, `ts_stock_financials`, `security_directory`, `fetch_logs`）。
    """
    df = run_readonly_sql(sql, limit=limit)
    return f"查询返回 {len(df)} 行:\n" + _df_to_text_block(df, max_rows=min(limit, 50))


if __name__ == "__main__":
    mcp.run(transport="stdio")
