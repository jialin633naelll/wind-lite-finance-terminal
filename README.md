# WIND-LITE 本地金融研究数据终端

面向金融期货与金融学实证研究的本地开源金融数据库与桌面级研究终端。  
支持 **网页终端 + AI MCP 工具 + 命令行 CLI** 三端共享同一份本地 DuckDB 单文件数据库。

技术栈：**DuckDB + AKShare + FastAPI + React (TypeScript) + KLineChart + AG Grid + Apache ECharts + MCP**。

---

## 一、核心特性与数据覆盖

所有数据采用**按需自动拉取 + 本地永久缓存**架构，首次请求时自动从公开免费接口拉取并落盘至 `data/finance_terminal.duckdb`：

1. **国内五大期交所商品期货 & 中金所金融期货**：支持主力连续与任意具体交割月合约（如 `RB2510`、`IF2509`），保留收盘价 `close`、结算价 `settle`、成交量 `volume`、持仓量 `open_interest`。
2. **大宗商品期现基差与交易所仓单库存**：99期货 + 生意社（自动分段拼接）/ 东方财富双通道容错。
3. **沪深京全市场 5500+ 只 A 股 & F9 季度财务**：
   - 日线行情（腾讯证券 + 东方财富双通道）：支持**后复权 (`hfq`，论文收益率标准)**、**前复权 (`qfq`，自动全量刷新防除权断裂)**、**不复权 (`none`)**。
   - F9 季度财务关键指标：营业总收入、归母净利润、扣非净利润、EPS、BPS、ROE、毛利率、净利率、资产负债率等。
4. **股票宽基指数 & 申万行业指数**：上证/深证/创业板/沪深300/中证500/中证1000 及申万宏源研究行业指数。
5. **外盘商品 & 宏观经济指标库 (EDB)**：COMEX / NYMEX / CBOT 及中国 PPI、CPI、PMI、M2、中债 10Y 收益率。

---

## 二、快速开始

### 环境要求
- Python `>= 3.12`（推荐使用 `uv`）
- Node.js `>= 18`（用于编译 React 前端）

### 1. 安装依赖并构建前端

```bash
git clone https://github.com/jialin633naelll/wind-lite-finance-terminal.git
cd wind-lite-finance-terminal

# 安装 Python 依赖
uv sync

# 安装并构建前端静态资源
cd frontend
npm install
npm run build
cd ..
```

### 2. 启动本地可视化终端

```bash
# macOS 可直接双击 start_terminal.command，或在终端运行：
./start_terminal.command

# 或任意平台通用启动方式：
.venv/bin/uvicorn server:app --host 127.0.0.1 --port 8787
```

浏览器访问 `http://127.0.0.1:8787` 即可使用四大工作区：
- **顶部键盘精灵 (`/`)**：输入 6 位 A 股代码、股票简称、期货合约代码、申万行业代码或宏观指标名称，回车自动拉取入库。
- **F1 行情与深度资料**：`KLineChart` 专业 K 线（支持结算价、持仓量 OI / MACD / KDJ / RSI、复权切换）+ `AG Grid` 行情明细与 F9 财务摘要。
- **F2 跨市场与 EDB 对比**：双轴叠加、基期=100 归一化、价差/比价均值与 ±2σ 通道。
- **F3 实证计量与导出**：自动生成论文级《描述性统计、Jarque-Bera 正态性检验与 ADF 单位根平稳性检验表》、对数收益率与价格水平 Pearson 相关系数矩阵，一键导出三工作表 `.xlsx`（含数据溯源）或防乱码 `.csv`。
- **F4 本地数据资产与 SQL**：管理已缓存数据集、批量增量更新、数据体检、拉取日志与只读 DuckDB SQL 工作台。

### 3. 命令行与 MCP 接入

```bash
# CLI 示例：拉取并导出对比数据
.venv/bin/python cli.py fetch --id FUT_MAIN_RB0
.venv/bin/python cli.py export --ids FUT_MAIN_RB0 FUT_MAIN_HC0 --spread diff --fmt xlsx

# 运行单元测试
.venv/bin/python -m unittest discover -s tests -v
```

如需接入支持 MCP 的 AI 客户端，可参考 [plugin_bundle/mcp_config.example.json](plugin_bundle/mcp_config.example.json) 配置 `mcp_server.py` 路径。

---

## 三、项目结构

```text
├── core/
│   ├── catalog.py      # 预置品种目录与动态代码构造器
│   ├── db.py           # DuckDB 表结构、并发锁安全读写与健康检查
│   ├── fetcher.py      # 多通道数据采集、智能标识符解析与按需入库
│   ├── analytics.py    # 混频对齐、价差/比价、JB/ADF 统计检验
│   └── exporter.py     # 多工作表论文级 Excel / UTF-8-SIG CSV 导出
├── server.py           # FastAPI REST 后端与前端静态托管
├── mcp_server.py       # MCP Server（面向 AI 助手的工具层）
├── cli.py              # 命令行快捷工具
├── frontend/           # React + TypeScript + Vite 前端源码
├── plugin_bundle/      # MCP 插件配置模板与技能说明
└── tests/              # 核心模块单元测试
```

---

## 免责声明

本项目数据均通过开源工具（AKShare / yfinance）获取自公开网络接口，仅用于金融学学术研究、教学与个人量化学习，不构成任何投资建议。
