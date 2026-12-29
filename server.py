"""
万得浅色风格金融终端本地后端服务 (server.py)
基于 FastAPI + DuckDB + AKShare，单进程同时提供 REST 数据接口与编译后的 React 前端静态资源。
"""

from __future__ import annotations

import io
import math
import sys
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, AsyncGenerator, Dict, List, Optional

import numpy as np
import pandas as pd
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.analytics import (
    FIELD_LABELS,
    build_aligned_panel,
    compute_academic_summary,
    compute_returns,
    compute_spread_or_ratio,
    get_available_fields,
    normalize_base100,
)
from core.catalog import PRESET_CATALOG
from core.db import (
    delete_dataset,
    ensure_db_initialized,
    get_db_path,
    get_recent_fetch_logs,
    get_security_directory_count,
    inspect_dataset_health,
    list_stored_datasets,
    load_dataset_df,
    run_readonly_sql,
    search_security_directory,
    get_dataset_meta,
)
from core.exporter import build_excel_bytes
from core.fetcher import (
    batch_update_stored_datasets,
    ensure_dataset_ready,
    fetch_and_store,
    get_or_fetch_stock_financials,
    resolve_any_identifier,
    sync_security_directory,
)

@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
    ensure_db_initialized()
    # 若证券字典为空，先同步本地预置目录，避免首次启动阻塞
    if get_security_directory_count() == 0:
        sync_security_directory(fetch_remote_a_shares=False)
    yield


app = FastAPI(
    title="Wind-Lite Local Financial Terminal API",
    version="2.0.0",
    description="本地大宗商品期货、A股股票与财务、申万行业指数及宏观EDB研究数据库接口",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://127.0.0.1:5173",
        "http://localhost:5173",
        "http://127.0.0.1:8787",
        "http://localhost:8787",
    ],
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Content-Type"],
)


def _clean_json_records(df: pd.DataFrame) -> List[Dict[str, Any]]:
    """将 DataFrame 安全序列化为无 NaN/Inf 的 JSON 字典列表"""
    if df is None or df.empty:
        return []
    work = df.copy()
    for col in work.columns:
        if pd.api.types.is_datetime64_any_dtype(work[col]):
            work[col] = work[col].dt.strftime("%Y-%m-%d")
    records = work.to_dict(orient="records")
    cleaned: List[Dict[str, Any]] = []
    for row in records:
        item: Dict[str, Any] = {}
        for k, v in row.items():
            if v is None:
                item[k] = None
            elif isinstance(v, (float, np.floating)):
                item[k] = None if (math.isnan(float(v)) or math.isinf(float(v))) else round(float(v), 4)
            elif isinstance(v, (int, np.integer)):
                item[k] = int(v)
            elif isinstance(v, pd.Timestamp):
                item[k] = v.strftime("%Y-%m-%d %H:%M:%S")
            else:
                item[k] = str(v) if not isinstance(v, (bool, str, list, dict)) else v
        cleaned.append(item)
    return cleaned


class FetchRequest(BaseModel):
    identifier: str
    start_date: str = "2018-01-01"
    end_date: Optional[str] = None
    mode: str = "incremental"
    adjust: str = "hfq"


class SelectionItem(BaseModel):
    dataset_id: str
    field: str = ""
    alias: str = ""


class CompareRequest(BaseModel):
    selections: List[SelectionItem]
    start_date: Optional[str] = "2021-01-01"
    end_date: Optional[str] = None
    freq: str = "D"
    agg: str = "last"
    join_mode: str = "inner"
    ffill: bool = False
    spread_mode: str = "none"
    weight_a: float = 1.0
    weight_b: float = 1.0
    include_log_returns: bool = False
    adf_regression: str = "c"
    auto_fetch: bool = True


class ExportRequest(CompareRequest):
    fmt: str = "xlsx"
    utf8_bom: bool = True


class SqlRequest(BaseModel):
    sql: str
    limit: int = 500


@app.get("/api/status")
def api_status() -> Dict[str, Any]:
    db_file = get_db_path()
    stored = list_stored_datasets()
    size_mb = db_file.stat().st_size / (1024 * 1024) if db_file.exists() else 0.0
    return {
        "db_path": str(db_file),
        "db_size_mb": round(size_mb, 2),
        "stored_datasets_count": int(len(stored)),
        "total_rows": int(stored["row_count"].sum()) if not stored.empty else 0,
        "a_share_directory_count": get_security_directory_count(),
        "field_labels": FIELD_LABELS,
    }


@app.get("/api/directory/search")
def api_directory_search(q: str = Query(""), limit: int = Query(35, ge=1, le=100)) -> Dict[str, Any]:
    hits = search_security_directory(q, limit=limit)
    return {"query": q, "results": hits}


@app.post("/api/directory/sync")
def api_directory_sync() -> Dict[str, Any]:
    return sync_security_directory(fetch_remote_a_shares=True)


@app.get("/api/datasets")
def api_list_datasets(category: Optional[str] = None, keyword: Optional[str] = None) -> Dict[str, Any]:
    df = list_stored_datasets(category=category, keyword=keyword)
    rows = _clean_json_records(df)
    for r in rows:
        r["available_fields"] = get_available_fields(r["table_type"], r["fetcher_type"])
    return {"datasets": rows}


@app.get("/api/catalog")
def api_catalog(category: Optional[str] = None, keyword: Optional[str] = None) -> Dict[str, Any]:
    stored_df = list_stored_datasets()
    stored_map = {r["dataset_id"]: r for r in _clean_json_records(stored_df)}
    items = []
    kw = (keyword or "").strip().lower()
    for it in PRESET_CATALOG:
        if category and category not in ("全部", "ALL") and it.category != category:
            continue
        if kw:
            hay = f"{it.dataset_id} {it.name} {it.symbol} {it.exchange} {it.category} {it.notes}".lower()
            if kw not in hay:
                continue
        st = stored_map.get(it.dataset_id)
        items.append(
            {
                "dataset_id": it.dataset_id,
                "name": it.name,
                "category": it.category,
                "sub_category": it.sub_category,
                "exchange": it.exchange,
                "fetcher_type": it.fetcher_type,
                "symbol": it.symbol,
                "freq": it.freq,
                "unit": it.unit,
                "table_type": it.table_type,
                "default_field": it.default_field,
                "notes": it.notes,
                "is_stored": st is not None,
                "start_date": st["start_date"] if st else None,
                "end_date": st["end_date"] if st else None,
                "row_count": st["row_count"] if st else 0,
                "latest_value": st.get("latest_value") if st else None,
                "latest_pct_chg": st.get("latest_pct_chg") if st else None,
            }
        )
    return {"catalog": items}


@app.post("/api/fetch")
def api_fetch(req: FetchRequest) -> Dict[str, Any]:
    res = fetch_and_store(
        dataset_id=req.identifier,
        start_date=req.start_date,
        end_date=req.end_date,
        mode=req.mode,
        adjust=req.adjust,
    )
    if res.get("status") != "success":
        raise HTTPException(status_code=400, detail=res.get("error", "数据拉取失败"))
    return res


@app.post("/api/update-all")
def api_update_all() -> Dict[str, Any]:
    results = batch_update_stored_datasets()
    return {"updated_count": len(results), "results": results}


def _resample_ohlcv(df: pd.DataFrame, period: str) -> pd.DataFrame:
    if period not in ("W", "M") or df.empty:
        return df
    rule = "W-FRI" if period == "W" else "ME"
    w = df.set_index("trade_date").sort_index()
    agg_map: Dict[str, str] = {
        "open": "first",
        "high": "max",
        "low": "min",
        "close": "last",
        "settle": "last",
        "volume": "sum",
        "open_interest": "last",
        "turnover": "sum",
        "turnover_rate": "sum",
    }
    valid_agg = {k: v for k, v in agg_map.items() if k in w.columns}
    res = w.resample(rule).agg(valid_agg).dropna(subset=["close"])
    res["pct_chg"] = res["close"].pct_change() * 100.0
    return res.reset_index()


@app.get("/api/quote/{identifier}")
def api_quote(
    identifier: str,
    period: str = Query("D", pattern="^(D|W|M)$"),
    adjust: str = Query("hfq", pattern="^(hfq|qfq|none)$"),
    start_date: Optional[str] = Query(None),
    end_date: Optional[str] = Query(None),
    auto_fetch: bool = Query(True),
) -> Dict[str, Any]:
    """
    获取单个证券/期货/指数/宏观品种的行情序列与顶部报价摘要。
    若本地尚未入库且 auto_fetch=True，自动从上游开源权威接口拉取并永久写入本地 DuckDB。
    """
    item = resolve_any_identifier(dataset_id=identifier, adjust=adjust)
    # 若该品种是 A 股且请求了不同复权口径，切换到对应复权 dataset_id
    if item.fetcher_type == "a_stock":
        code6 = item.symbol.split(":")[0]
        target_id = f"STK_{adjust.upper()}_{code6}"
        if target_id != item.dataset_id:
            item = resolve_any_identifier(dataset_id=target_id, adjust=adjust)

    meta = get_dataset_meta(item.dataset_id)
    auto_fetched = False
    if (not meta or meta.get("row_count", 0) == 0) and auto_fetch:
        f_res = fetch_and_store(dataset_id=item.dataset_id, start_date="2018-01-01", mode="full", adjust=adjust)
        if f_res.get("status") != "success":
            raise HTTPException(status_code=404, detail=f"本地未找到且自动拉取失败: {f_res.get('error')}")
        meta = get_dataset_meta(item.dataset_id)
        auto_fetched = True

    if not meta:
        raise HTTPException(status_code=404, detail=f"数据集 {item.dataset_id} 尚未入库")

    df = load_dataset_df(item.dataset_id, start_date=start_date, end_date=end_date)
    if meta["table_type"] == "ohlcv" and period in ("W", "M"):
        df = _resample_ohlcv(df, period)

    records = _clean_json_records(df)
    # 为 KLineChart 补充毫秒级 timestamp 字段
    if meta["table_type"] == "ohlcv":
        for r in records:
            if r.get("trade_date"):
                dt_obj = datetime.strptime(r["trade_date"], "%Y-%m-%d")
                r["timestamp"] = int(dt_obj.timestamp() * 1000)

    latest_bar = records[-1] if records else {}
    prev_bar = records[-2] if len(records) >= 2 else {}
    if meta["table_type"] == "ohlcv" and latest_bar:
        c_now = latest_bar.get("close")
        c_prev = prev_bar.get("close")
        chg = round(c_now - c_prev, 4) if (c_now is not None and c_prev is not None) else None
        latest_summary = {
            "date": latest_bar.get("trade_date"),
            "close": c_now,
            "change": chg,
            "pct_chg": latest_bar.get("pct_chg"),
            "open": latest_bar.get("open"),
            "high": latest_bar.get("high"),
            "low": latest_bar.get("low"),
            "settle": latest_bar.get("settle"),
            "volume": latest_bar.get("volume"),
            "open_interest": latest_bar.get("open_interest"),
            "turnover": latest_bar.get("turnover"),
            "turnover_rate": latest_bar.get("turnover_rate"),
        }
    elif latest_bar:
        v_now = latest_bar.get("value")
        v_prev = prev_bar.get("value")
        chg = round(v_now - v_prev, 4) if (v_now is not None and v_prev is not None) else None
        latest_summary = {
            "date": latest_bar.get("trade_date"),
            "value": v_now,
            "change": chg,
            "spot_price": latest_bar.get("spot_price"),
            "futures_price": latest_bar.get("futures_price"),
            "basis_rate": latest_bar.get("basis_rate"),
        }
    else:
        latest_summary = {}

    meta_clean = _clean_json_records(pd.DataFrame([meta]))[0]
    meta_clean["available_fields"] = get_available_fields(meta["table_type"], meta["fetcher_type"])

    return {
        "meta": meta_clean,
        "auto_fetched": auto_fetched,
        "period": period,
        "latest": latest_summary,
        "bars": records,
    }


@app.get("/api/stock/{symbol}/financials")
def api_stock_financials(symbol: str) -> Dict[str, Any]:
    piv = get_or_fetch_stock_financials(symbol)
    return {
        "symbol": symbol,
        "columns": list(piv.columns) if not piv.empty else [],
        "rows": _clean_json_records(piv),
    }


@app.post("/api/compare")
def api_compare(req: CompareRequest) -> Dict[str, Any]:
    if not req.selections:
        raise HTTPException(status_code=400, detail="请至少选择一个品种或指标")

    sels = [s.model_dump() for s in req.selections]
    panel, provenance = build_aligned_panel(
        selections=sels,
        start_date=req.start_date or None,
        end_date=req.end_date or None,
        freq=req.freq,
        agg=req.agg,
        join_mode=req.join_mode,
        ffill=req.ffill,
        auto_fetch=req.auto_fetch,
    )
    if panel.empty:
        raise HTTPException(status_code=400, detail="所选区间无交集数据，请调整起始日期或将对齐方式切换为并集前值填充(outer + ffill)")

    base100 = normalize_base100(panel)
    work_panel = panel.copy()
    spread_info: Optional[Dict[str, Any]] = None

    if req.spread_mode in ("diff", "ratio", "basis_pct") and panel.shape[1] >= 2:
        col_a, col_b = panel.columns[0], panel.columns[1]
        sp = compute_spread_or_ratio(
            panel, col_a, col_b, mode=req.spread_mode, weight_a=req.weight_a, weight_b=req.weight_b
        )
        work_panel[sp.name] = sp
        sp_clean = sp.dropna()
        if not sp_clean.empty:
            mu = float(sp_clean.mean())
            sd = float(sp_clean.std(ddof=1)) if len(sp_clean) > 1 else 0.0
            latest_v = float(sp_clean.iloc[-1])
            pct_rank = float((sp_clean <= latest_v).mean() * 100.0)
            spread_info = {
                "name": sp.name,
                "latest": round(latest_v, 4),
                "mean": round(mu, 4),
                "std": round(sd, 4),
                "upper_2sd": round(mu + 2 * sd, 4),
                "lower_2sd": round(mu - 2 * sd, 4),
                "percentile": round(pct_rank, 2),
                "dates": [d.strftime("%Y-%m-%d") for d in sp_clean.index],
                "values": [round(float(x), 4) for x in sp_clean.values],
            }

    stats_target = work_panel.copy()
    ret_df = compute_returns(panel, method="log") if (req.include_log_returns or panel.shape[1] >= 2) else pd.DataFrame()
    if req.include_log_returns and not ret_df.empty:
        stats_target = pd.concat([work_panel, ret_df], axis=1)

    summary_df = compute_academic_summary(stats_target, adf_regression=req.adf_regression)
    corr_matrix: List[Dict[str, Any]] = []
    return_corr_matrix: List[Dict[str, Any]] = []
    if work_panel.shape[1] >= 2:
        corr = work_panel.corr().round(4).reset_index().rename(columns={"index": "变量"})
        corr_matrix = _clean_json_records(corr)
    if not ret_df.empty and ret_df.shape[1] >= 2:
        ret_corr = ret_df.corr().round(4).reset_index().rename(columns={"index": "变量"})
        return_corr_matrix = _clean_json_records(ret_corr)

    dates_list = [d.strftime("%Y-%m-%d") for d in panel.index]
    raw_series = [
        {"name": col, "data": [None if pd.isna(v) else round(float(v), 4) for v in panel[col].values]}
        for col in panel.columns
    ]
    norm_series = [
        {"name": col, "data": [None if pd.isna(v) else round(float(v), 4) for v in base100[col].values]}
        for col in base100.columns
    ]

    table_df = stats_target.sort_index(ascending=False).reset_index()
    return {
        "sample_count": int(len(panel)),
        "start_date": dates_list[0],
        "end_date": dates_list[-1],
        "freq": req.freq,
        "dates": dates_list,
        "raw_series": raw_series,
        "norm_series": norm_series,
        "spread": spread_info,
        "summary_stats": _clean_json_records(summary_df),
        "correlation": corr_matrix,
        "return_correlation": return_corr_matrix,
        "provenance": provenance,
        "columns": list(table_df.columns),
        "rows": _clean_json_records(table_df.head(1500)),
    }


@app.post("/api/export")
def api_export(req: ExportRequest) -> StreamingResponse:
    sels = [s.model_dump() for s in req.selections]
    panel, provenance = build_aligned_panel(
        selections=sels,
        start_date=req.start_date or None,
        end_date=req.end_date or None,
        freq=req.freq,
        agg=req.agg,
        join_mode=req.join_mode,
        ffill=req.ffill,
        auto_fetch=req.auto_fetch,
    )
    if panel.empty:
        raise HTTPException(status_code=400, detail="导出数据为空")

    if req.spread_mode in ("diff", "ratio", "basis_pct") and panel.shape[1] >= 2:
        sp = compute_spread_or_ratio(
            panel, panel.columns[0], panel.columns[1],
            mode=req.spread_mode, weight_a=req.weight_a, weight_b=req.weight_b,
        )
        panel[sp.name] = sp

    if req.include_log_returns:
        ret_df = compute_returns(panel.iloc[:, : len(sels)], method="log")
        panel = pd.concat([panel, ret_df], axis=1)

    summary_df = compute_academic_summary(panel, adf_regression=req.adf_regression)
    ts_str = datetime.now().strftime("%Y%m%d_%H%M%S")

    if req.fmt.lower() == "xlsx":
        xlsx_bytes = build_excel_bytes(panel, provenance=provenance, summary_df=summary_df)
        fname = f"wind_lite_export_{ts_str}.xlsx"
        return StreamingResponse(
            io.BytesIO(xlsx_bytes),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="{fname}"'},
        )

    out_df = panel.reset_index()
    out_df["trade_date"] = pd.to_datetime(out_df["trade_date"]).dt.strftime("%Y-%m-%d")
    enc = "utf-8-sig" if req.utf8_bom else "utf-8"
    csv_bytes = out_df.to_csv(index=False).encode(enc)
    fname = f"wind_lite_export_{ts_str}.csv"
    return StreamingResponse(
        io.BytesIO(csv_bytes),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@app.get("/api/health/{dataset_id}")
def api_health(dataset_id: str) -> Dict[str, Any]:
    return inspect_dataset_health(dataset_id)


@app.delete("/api/datasets/{dataset_id}")
def api_delete_dataset(dataset_id: str) -> Dict[str, Any]:
    delete_dataset(dataset_id)
    return {"status": "deleted", "dataset_id": dataset_id}


@app.get("/api/logs")
def api_logs(limit: int = 40) -> Dict[str, Any]:
    return {"logs": _clean_json_records(get_recent_fetch_logs(limit))}


@app.post("/api/sql")
def api_sql(req: SqlRequest) -> Dict[str, Any]:
    try:
        df = run_readonly_sql(req.sql, limit=req.limit)
        return {
            "row_count": int(len(df)),
            "columns": list(df.columns),
            "rows": _clean_json_records(df),
        }
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# ==============================================================================
# 托管编译后的万得浅色 React 单页终端静态文件
# ==============================================================================
FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"
if FRONTEND_DIST.exists():
    app.mount("/assets", StaticFiles(directory=str(FRONTEND_DIST / "assets")), name="assets")

    @app.get("/{full_path:path}")
    def serve_spa(full_path: str):
        candidate = FRONTEND_DIST / full_path
        if full_path and candidate.exists() and candidate.is_file():
            return FileResponse(str(candidate))
        return FileResponse(str(FRONTEND_DIST / "index.html"))
