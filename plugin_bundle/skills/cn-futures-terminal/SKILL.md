---
name: cn-futures-terminal
description: >-
  本地中国大宗商品期货、金融期货、A股股票与F9财务、申万行业指数及宏观EDB数据库（类万得 Wind 终端）查询、按需自动拉取、对比分析与论文级导出技能。
  当用户需要拉取、查询或对比国内商品期货、金融期货、期现基差、交易所库存、沪深京A股个股行情（前复权/后复权/不复权）、上市公司季度财务报表指标（ROE/毛利率/营收/净利润）、
  宽基指数、申万行业指数、外盘商品或宏观经济指标，或者需要做价差/比价、描述性统计、ADF单位根平稳性检验及导出 Excel (.xlsx) / CSV (.csv) 时，必须激活此技能。
---

# 万得级本地金融研究数据库工作流 (CN Futures & Stock Terminal)

本技能连接用户本地嵌入式列式数据库（默认 `data/finance_terminal.duckdb`，可通过 `FINANCE_DB_PATH` 配置），配合 `cn-futures-db` MCP 服务，覆盖期货、期现基差、A股股票、F9季度财务、申万行业指数与宏观 EDB。

## 一、 核心 MCP 工具与按需自动拉取机制

所有工具均在全局任意工作目录下可用，并内置**按需自动拉取（On-Demand Auto-Fetch）**：
- `search_preset_catalog`：检索预置品种以及沪深京全市场 5500+ 只 A 股股票代码字典。
- `list_local_datasets`：列出本地 DuckDB 已缓存的数据集及样本区间。
- `fetch_or_update_dataset`：支持传入预置 `dataset_id`、任意 6 位 A 股代码（如 `600519`、`002460`）、股票中文名（如 `宁德时代`）、申万行业代码（如 `801050`）或任意期货合约代码（如 `RB2510`），自动联网抓取并永久落盘至本地 DuckDB。
- `get_stock_f9_financials`：获取任意 A 股最近 N 个季度的 F9 核心财务指标（营收、归母净利、扣非净利、EPS、BPS、ROE%、毛利率%、资产负债率%），本地未缓存时自动拉取入库。
- `preview_and_compare`：默认开启 `auto_fetch=True`，可直接混传期货、股票、指数、宏观代码（如 `['FUT_MAIN_LC0', '002460']`），自动补齐缺失数据、按日期对齐、重采样、计算价差/比价/对数收益率，并返回首尾预览与**描述性统计 + ADF 单位根检验表 + Pearson 相关系数矩阵**。
- `export_research_data`：导出对齐后的面板/时间序列至 `.xlsx`（含 `Data`、`Descriptive_Stats`、`Metadata_Provenance` 三张表）或 `.csv`（默认 `UTF-8-SIG` 防 Excel 中文乱码）。
- `query_duckdb_sql`：对 `datasets`、`ts_futures_ohlcv`、`ts_series`、`ts_stock_financials`、`security_directory` 执行只读分析 SQL。

## 二、 金融实证论文数据处理口径规范

1. **A股股票复权口径**：
   - **后复权 (`adjust='hfq'`)**：默认标准，计入历次分红送转再投资，是学术论文计算个股收益率与跨市场溢出模型的唯一推荐口径（ID 形如 `STK_HFQ_601899`）。
   - **前复权 (`adjust='qfq'`)**：适合最新价对齐当前盘面的 K 线技术走势展示（ID 形如 `STK_QFQ_601899`）。
   - **不复权 (`adjust='none'`)**：历史当日名义成交价。
2. **期货收盘价 (`close`) 与结算价 (`settle`)**：
   - `ts_futures_ohlcv` 同时存储期货 `close`、`settle` 与 `open_interest`。期现清算与官方基差研究建议关注 `settle`，高频跨市场股票-期货日度联动建议统一用 `close` 以对齐下午 15:00 收盘时点。
3. **跨品种量纲与混频对齐**：
   - 国内金银比：沪金 (`AU0`) 为元/克，沪银 (`AG0`) 为元/千克，计算比价时需设 `weight_a=1000, weight_b=1`。
   - 日度期货/股票 vs 月度宏观（PPI/CPI/PMI/M2）：设置 `freq="M"` 重采样至月末（宏观数据入库时已统一规范化至当月自然月末日，可直接 `join_mode="inner"` 精确对齐）。
