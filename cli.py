"""
命令行快捷工具 (cli.py)
支持在终端或脚本中直接完成：目录检索、拉取入库、统计对比预览、导出 Excel/CSV。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.analytics import build_aligned_panel, compute_academic_summary, compute_spread_or_ratio
from core.catalog import search_catalog
from core.db import list_stored_datasets
from core.exporter import export_dataframe_to_file
from core.fetcher import fetch_and_store


def main() -> None:
    parser = argparse.ArgumentParser(description="中国大宗商品与金融期货本地数据终端 CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_cat = sub.add_parser("catalog", help="搜索预置品种目录")
    p_cat.add_argument("--keyword", "-k", default="", help="搜索关键词")

    sub.add_parser("list", help="列出本地 DuckDB 已下载的数据集")

    p_fetch = sub.add_parser("fetch", help="拉取或增量更新数据集")
    p_fetch.add_argument("--id", default="", help="预置 dataset_id，如 FUT_MAIN_RB0")
    p_fetch.add_argument("--symbol", default="", help="任意自定义期货合约代码，如 RB2505")
    p_fetch.add_argument("--start", default="2018-01-01", help="起始日期 YYYY-MM-DD")
    p_fetch.add_argument("--end", default="", help="结束日期 YYYY-MM-DD")
    p_fetch.add_argument("--mode", default="incremental", choices=["incremental", "full"])

    p_exp = sub.add_parser("export", help="对齐多个数据集、预览统计量并可选导出 Excel/CSV")
    p_exp.add_argument("--ids", nargs="+", required=True, help="一个或多个 dataset_id")
    p_exp.add_argument("--fields", nargs="*", default=None, help="对应字段名，如 close settle value")
    p_exp.add_argument("--start", default="", help="起始日期")
    p_exp.add_argument("--end", default="", help="结束日期")
    p_exp.add_argument("--freq", default="D", choices=["D", "W", "M"])
    p_exp.add_argument("--spread", default="none", choices=["none", "diff", "ratio", "basis_pct"])
    p_exp.add_argument("--weight-a", type=float, default=1.0)
    p_exp.add_argument("--weight-b", type=float, default=1.0)
    p_exp.add_argument("--fmt", default="", choices=["", "xlsx", "csv"], help="填 xlsx 或 csv 则导出文件")
    p_exp.add_argument("--out", default="", help="输出路径")

    args = parser.parse_args()

    if args.cmd == "catalog":
        for it in search_catalog(args.keyword):
            print(f"{it.dataset_id:18s} | {it.name:28s} | {it.category} | {it.freq} | {it.unit}")
    elif args.cmd == "list":
        df = list_stored_datasets()
        if df.empty:
            print("本地数据库暂无已下载数据集。")
        else:
            print(df[["dataset_id", "name", "freq", "start_date", "end_date", "row_count"]].to_string(index=False))
    elif args.cmd == "fetch":
        res = fetch_and_store(
            dataset_id=args.id or None,
            custom_symbol=args.symbol or None,
            start_date=args.start or None,
            end_date=args.end or None,
            mode=args.mode,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
    elif args.cmd == "export":
        sels = []
        for i, dsid in enumerate(args.ids):
            fld = args.fields[i] if (args.fields and i < len(args.fields)) else ""
            sels.append({"dataset_id": dsid, "field": fld})
        panel, prov = build_aligned_panel(
            selections=sels,
            start_date=args.start or None,
            end_date=args.end or None,
            freq=args.freq,
        )
        if panel.empty:
            print("无有效交集数据，请先 fetch 数据。")
            sys.exit(1)
        if args.spread != "none" and panel.shape[1] >= 2:
            s = compute_spread_or_ratio(
                panel, panel.columns[0], panel.columns[1],
                mode=args.spread, weight_a=args.weight_a, weight_b=args.weight_b,
            )
            panel[s.name] = s
        summary = compute_academic_summary(panel)
        print("=== 数据预览 (最新 10 行) ===")
        print(panel.tail(10).round(4).to_string())
        print("\n=== 论文级描述性统计与 ADF 检验 ===")
        print(summary.to_string(index=False))
        if args.fmt:
            path = export_dataframe_to_file(
                panel, fmt=args.fmt, output_path=args.out or None,
                filename_prefix="_".join(args.ids[:3]).lower(),
                provenance=prov, summary_df=summary,
            )
            print(f"\n已成功导出文件: {path}")


if __name__ == "__main__":
    main()
