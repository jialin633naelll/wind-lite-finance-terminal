"""
论文级多格式导出模块 (core/exporter.py)

支持：
1. Excel (.xlsx)：
   - Sheet 1 `Data`: 规整时间序列/面板数据（首行标准列名、无多余合并单元格，Stata/R/Python/EViews 可直接读取）
   - Sheet 2 `Descriptive_Stats` (可选): 自动附带描述性统计与 ADF 单位根检验表
   - Sheet 3 `Metadata_Provenance`: 自动记录数据来源、交易所、频率、单位、拉取入库时间与口径说明
2. CSV (.csv)：
   - 默认 `utf-8-sig` (带 BOM 头，Mac/Windows Excel 双击打开中文绝不乱码)
   - 可选 `utf-8` (纯 UTF-8，适合脚本批量读取)
"""

from __future__ import annotations

import io
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd

from core.db import get_export_dir


def _prepare_export_df(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    if isinstance(out.index, pd.DatetimeIndex) or out.index.name == "trade_date":
        out = out.reset_index()
    if "trade_date" in out.columns:
        out["trade_date"] = pd.to_datetime(out["trade_date"]).dt.strftime("%Y-%m-%d")
    return out


def build_excel_bytes(
    df: pd.DataFrame,
    provenance: Optional[List[Dict[str, Any]]] = None,
    summary_df: Optional[pd.DataFrame] = None,
) -> bytes:
    """在内存中构建论文级多工作表 .xlsx 字节流（同时供网页端一键下载和本地落盘复用）"""
    clean_df = _prepare_export_df(df)
    buf = io.BytesIO()

    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        clean_df.to_excel(writer, sheet_name="Data", index=False)

        if summary_df is not None and not summary_df.empty:
            summary_df.to_excel(writer, sheet_name="Descriptive_Stats", index=False)

        meta_rows = list(provenance or [])
        if not meta_rows:
            meta_rows = [
                {
                    "导出时间": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "说明": "由本地开源金融期货数据终端 (DuckDB + AKShare) 导出",
                }
            ]
        else:
            for r in meta_rows:
                r["本次导出时间"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        pd.DataFrame(meta_rows).to_excel(writer, sheet_name="Metadata_Provenance", index=False)

        # 美化列宽与冻结首行，提升阅读体验但不破坏 Stata/Python 读取兼容性
        for sheet_name, ws in writer.sheets.items():
            ws.freeze_panes = "A2"
            for col_cells in ws.columns:
                max_len = 0
                col_letter = col_cells[0].column_letter
                for cell in col_cells[:200]:
                    val = "" if cell.value is None else str(cell.value)
                    # 中文字符宽度按约 1.7 倍估算
                    est = sum(1.7 if ord(ch) > 127 else 1.0 for ch in val)
                    if est > max_len:
                        max_len = est
                ws.column_dimensions[col_letter].width = min(max(max_len + 3, 12), 48)

    return buf.getvalue()


def export_dataframe_to_file(
    df: pd.DataFrame,
    fmt: str = "xlsx",
    output_path: Optional[str] = None,
    filename_prefix: str = "futures_data",
    provenance: Optional[List[Dict[str, Any]]] = None,
    summary_df: Optional[pd.DataFrame] = None,
    utf8_bom: bool = True,
) -> Path:
    """
    将 DataFrame 导出到指定路径（若未指定则自动保存到 data/exports/ 时间戳文件）。
    fmt: 'xlsx' 或 'csv'
    """
    fmt_clean = fmt.lower().lstrip(".")
    if fmt_clean not in ("xlsx", "csv"):
        raise ValueError(f"不支持的导出格式: {fmt}，请使用 'xlsx' 或 'csv'")

    if output_path:
        target = Path(output_path).expanduser().resolve()
        if target.is_dir():
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            target = target / f"{filename_prefix}_{ts}.{fmt_clean}"
    else:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        target = get_export_dir() / f"{filename_prefix}_{ts}.{fmt_clean}"

    target.parent.mkdir(parents=True, exist_ok=True)

    if fmt_clean == "xlsx":
        xlsx_bytes = build_excel_bytes(df, provenance=provenance, summary_df=summary_df)
        target.write_bytes(xlsx_bytes)
    else:
        clean_df = _prepare_export_df(df)
        encoding = "utf-8-sig" if utf8_bom else "utf-8"
        clean_df.to_csv(target, index=False, encoding=encoding)

    return target
