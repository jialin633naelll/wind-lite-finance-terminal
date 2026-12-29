import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AgGridReact } from 'ag-grid-react';
import type { ColDef } from 'ag-grid-community';
import { KlineCanvas } from './components/KlineCanvas';
import { EChartBox } from './components/EChartBox';

type ActiveModule = 'F1' | 'F2' | 'F3' | 'F4';

interface BasketSelection {
  dataset_id: string;
  label: string;
  field: string;
  available_fields: string[];
}

const FIELD_NAMES: Record<string, string> = {
  close: '收盘价',
  settle: '结算价',
  open: '开盘价',
  high: '最高价',
  low: '最低价',
  volume: '成交量',
  open_interest: '持仓量',
  turnover: '成交额',
  turnover_rate: '换手率(%)',
  pct_chg: '涨跌幅(%)',
  value: '指标值/基差',
  spot_price: '现货价',
  futures_price: '主力期货价',
  basis_rate: '基差率(%)',
};

const COMPARE_PRESETS: Array<{
  title: string;
  items: Array<{ id: string; label: string; field: string }>;
  freq: string;
  agg: string;
  spread_mode: string;
  w1: number;
  w2: number;
  start: string;
}> = [
  {
    title: '黑色比价: 螺矿比 (RB0/I0)',
    items: [
      { id: 'FUT_MAIN_RB0', label: '螺纹钢主力', field: 'settle' },
      { id: 'FUT_MAIN_I0', label: '铁矿石主力', field: 'settle' },
    ],
    freq: 'D',
    agg: 'last',
    spread_mode: 'ratio',
    w1: 1,
    w2: 1,
    start: '2021-01-01',
  },
  {
    title: '期股联动: 碳酸锂(LC0) vs 赣锋锂业(002460)',
    items: [
      { id: 'FUT_MAIN_LC0', label: '碳酸锂主力', field: 'close' },
      { id: 'STK_HFQ_002460', label: '赣锋锂业[后复权]', field: 'close' },
    ],
    freq: 'D',
    agg: 'last',
    spread_mode: 'none',
    w1: 1,
    w2: 1,
    start: '2023-07-21',
  },
  {
    title: '期股联动: 沪金(AU0) vs 紫金矿业(601899)',
    items: [
      { id: 'FUT_MAIN_AU0', label: '沪金主力', field: 'close' },
      { id: 'STK_HFQ_601899', label: '紫金矿业[后复权]', field: 'close' },
    ],
    freq: 'D',
    agg: 'last',
    spread_mode: 'none',
    w1: 1,
    w2: 1,
    start: '2021-01-01',
  },
  {
    title: '行业联动: 螺纹钢(RB0) vs 申万钢铁(801040)',
    items: [
      { id: 'FUT_MAIN_RB0', label: '螺纹钢主力', field: 'close' },
      { id: 'SW_IDX_801040', label: '申万钢铁指数', field: 'close' },
    ],
    freq: 'D',
    agg: 'last',
    spread_mode: 'none',
    w1: 1,
    w2: 1,
    start: '2021-01-01',
  },
  {
    title: '期指基差: 沪深300期货(IF0) vs 沪深300现货',
    items: [
      { id: 'IDX_SH000300', label: '沪深300现货', field: 'close' },
      { id: 'FUT_MAIN_IF0', label: '沪深300期货', field: 'close' },
    ],
    freq: 'D',
    agg: 'last',
    spread_mode: 'diff',
    w1: 1,
    w2: 1,
    start: '2021-01-01',
  },
  {
    title: '宏观传导: 沪铜月均(CU0) vs 中国PPI同比',
    items: [
      { id: 'FUT_MAIN_CU0', label: '沪铜主力', field: 'close' },
      { id: 'MACRO_CN_PPI', label: '中国PPI同比', field: 'value' },
    ],
    freq: 'M',
    agg: 'mean',
    spread_mode: 'none',
    w1: 1,
    w2: 1,
    start: '2018-01-01',
  },
  {
    title: '贵金属比价: 国内金银比 (1000*AU0/AG0)',
    items: [
      { id: 'FUT_MAIN_AU0', label: '沪金主力', field: 'close' },
      { id: 'FUT_MAIN_AG0', label: '沪银主力', field: 'close' },
    ],
    freq: 'D',
    agg: 'last',
    spread_mode: 'ratio',
    w1: 1000,
    w2: 1,
    start: '2021-01-01',
  },
];

const SQL_TEMPLATES: Array<{ label: string; sql: string }> = [
  {
    label: '各已入库行情品种最新收盘价、结算价、换手率与涨跌幅',
    sql: `SELECT d.category, d.dataset_id, d.name, f.trade_date,
       ROUND(f.close, 2) AS close, ROUND(f.settle, 2) AS settle,
       ROUND(f.pct_chg, 2) AS pct_chg, ROUND(f.turnover_rate, 2) AS turnover_rate_pct,
       f.volume, f.open_interest
FROM ts_futures_ohlcv f
JOIN datasets d ON f.dataset_id = d.dataset_id
QUALIFY ROW_NUMBER() OVER (PARTITION BY f.dataset_id ORDER BY f.trade_date DESC) = 1
ORDER BY d.category, d.dataset_id`,
  },
  {
    label: '计算期货与股票近60个交易日年化历史波动率(%)',
    sql: `WITH ret AS (
  SELECT dataset_id, trade_date,
         LN(close / NULLIF(LAG(close) OVER (PARTITION BY dataset_id ORDER BY trade_date), 0)) AS lr
  FROM ts_futures_ohlcv WHERE close > 0
)
SELECT r.dataset_id, d.name, d.category, COUNT(*) AS days,
       ROUND(STDDEV(r.lr) * SQRT(242) * 100, 2) AS ann_vol_pct
FROM (SELECT * FROM ret QUALIFY ROW_NUMBER() OVER (PARTITION BY dataset_id ORDER BY trade_date DESC) <= 60) r
JOIN datasets d ON r.dataset_id = d.dataset_id
GROUP BY r.dataset_id, d.name, d.category
ORDER BY ann_vol_pct DESC`,
  },
  {
    label: '查看本地已缓存的A股季度F9财务核心指标(ROE与毛利率)',
    sql: `SELECT symbol, stock_name, report_date,
       MAX(CASE WHEN metric_name = '营业总收入' THEN ROUND(value / 1e8, 2) END) AS 营收_亿元,
       MAX(CASE WHEN metric_name = '归母净利润' THEN ROUND(value / 1e8, 2) END) AS 归母净利_亿元,
       MAX(CASE WHEN metric_name = '净资产收益率(ROE)' THEN ROUND(value, 2) END) AS ROE_pct,
       MAX(CASE WHEN metric_name = '毛利率' THEN ROUND(value, 2) END) AS 毛利率_pct,
       MAX(CASE WHEN metric_name = '资产负债率' THEN ROUND(value, 2) END) AS 资产负债率_pct
FROM ts_stock_financials
GROUP BY symbol, stock_name, report_date
ORDER BY symbol, report_date DESC
LIMIT 60`,
  },
];

function fmtNum(val: any, digits = 2): string {
  if (val === null || val === undefined || val === '') return '--';
  const n = Number(val);
  if (Number.isNaN(n)) return String(val);
  return n.toLocaleString('en-US', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

function fmtCompact(val: any): string {
  if (val === null || val === undefined) return '--';
  const n = Number(val);
  if (Number.isNaN(n)) return '--';
  if (Math.abs(n) >= 1e8) return (n / 1e8).toFixed(2) + '亿';
  if (Math.abs(n) >= 1e4) return (n / 1e4).toFixed(1) + '万';
  return n.toFixed(0);
}

export const App: React.FC = () => {
  const [activeTab, setActiveTab] = useState<ActiveModule>('F1');
  const [statusInfo, setStatusInfo] = useState<any>(null);
  const [toast, setToast] = useState<{ msg: string; isErr?: boolean } | null>(null);

  // 左侧导航状态
  const [navMode, setNavMode] = useState<'stored' | 'catalog'>('stored');
  const [storedList, setStoredList] = useState<any[]>([]);
  const [catalogList, setCatalogList] = useState<any[]>([]);
  const [navCategory, setNavCategory] = useState<string>('全部');
  const [navFilter, setNavFilter] = useState<string>('');

  // 顶部键盘精灵搜索
  const [spriteQuery, setSpriteQuery] = useState<string>('');
  const [spriteResults, setSpriteResults] = useState<any[]>([]);
  const [spriteOpen, setSpriteOpen] = useState<boolean>(false);
  const spriteInputRef = useRef<HTMLInputElement | null>(null);

  // F1 单品种行情与 F9 状态
  const [activeId, setActiveId] = useState<string>('FUT_MAIN_RB0');
  const [period, setPeriod] = useState<'D' | 'W' | 'M'>('D');
  const [stockAdjust, setStockAdjust] = useState<'hfq' | 'qfq' | 'none'>('hfq');
  const [mainInd, setMainInd] = useState<'MA' | 'BOLL' | 'SETTLE_LINE' | 'NONE'>('MA');
  const [subInd, setSubInd] = useState<'OI' | 'MACD' | 'KDJ' | 'RSI'>('OI');
  const [quoteData, setQuoteData] = useState<any>(null);
  const [quoteLoading, setQuoteLoading] = useState<boolean>(false);
  const [f1BottomTab, setF1BottomTab] = useState<'bars' | 'f9' | 'meta'>('bars');
  const [financialData, setFinancialData] = useState<{ columns: string[]; rows: any[] }>({ columns: [], rows: [] });

  // F2 & F3 跨市场对比与实证统计状态
  const [basket, setBasket] = useState<BasketSelection[]>([
    { dataset_id: 'FUT_MAIN_RB0', label: '螺纹钢主力', field: 'settle', available_fields: ['close', 'settle', 'open_interest', 'volume'] },
    { dataset_id: 'FUT_MAIN_I0', label: '铁矿石主力', field: 'settle', available_fields: ['close', 'settle', 'open_interest', 'volume'] },
  ]);
  const [cmpStart, setCmpStart] = useState<string>('2021-01-01');
  const [cmpEnd, setCmpEnd] = useState<string>('');
  const [cmpFreq, setCmpFreq] = useState<string>('D');
  const [cmpAgg, setCmpAgg] = useState<string>('last');
  const [cmpJoin, setCmpJoin] = useState<string>('inner');
  const [cmpChartMode, setCmpChartMode] = useState<'dual' | 'base100'>('dual');
  const [spreadMode, setSpreadMode] = useState<string>('ratio');
  const [weightA, setWeightA] = useState<number>(1);
  const [weightB, setWeightB] = useState<number>(1);
  const [incLogRet, setIncLogRet] = useState<boolean>(true);
  const [cmpResult, setCmpResult] = useState<any>(null);
  const [cmpLoading, setCmpLoading] = useState<boolean>(false);

  // F4 数据资产管理与 SQL
  const [f4SubTab, setF4SubTab] = useState<'assets' | 'sql' | 'logs'>('assets');
  const [healthReport, setHealthReport] = useState<any>(null);
  const [fetchLogs, setFetchLogs] = useState<any[]>([]);
  const [sqlText, setSqlText] = useState<string>(SQL_TEMPLATES[0].sql);
  const [sqlResult, setSqlResult] = useState<{ columns: string[]; rows: any[]; row_count: number } | null>(null);

  const showNotice = useCallback((msg: string, isErr = false) => {
    setToast({ msg, isErr });
    setTimeout(() => {
      setToast((prev) => (prev?.msg === msg ? null : prev));
    }, 5000);
  }, []);

  const refreshSidebarAndStatus = useCallback(async () => {
    try {
      const [stRes, dsRes, catRes] = await Promise.all([
        fetch('/api/status').then((r) => r.json()),
        fetch('/api/datasets').then((r) => r.json()),
        fetch('/api/catalog').then((r) => r.json()),
      ]);
      setStatusInfo(stRes);
      setStoredList(dsRes.datasets || []);
      setCatalogList(catRes.catalog || []);
    } catch (e: any) {
      showNotice(`连接本地服务失败: ${e.message}`, true);
    }
  }, [showNotice]);

  useEffect(() => {
    refreshSidebarAndStatus();
  }, [refreshSidebarAndStatus]);

  // 全局键盘快捷键: '/' 聚焦键盘精灵, F1~F4 或 Alt+1~4 切换模块
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName;
      const inInput = tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT';
      if (e.key === '/' && !inInput) {
        e.preventDefault();
        spriteInputRef.current?.focus();
      } else if (e.key === 'Escape') {
        setSpriteOpen(false);
      }
    };
    window.addEventListener('keydown', handler);
    return () => window.removeEventListener('keydown', handler);
  }, []);

  // 键盘精灵实时检索
  useEffect(() => {
    if (!spriteOpen && !spriteQuery.trim()) return;
    const timer = setTimeout(async () => {
      try {
        const res = await fetch(`/api/directory/search?q=${encodeURIComponent(spriteQuery)}&limit=35`);
        const data = await res.json();
        setSpriteResults(data.results || []);
      } catch {
        // ignore
      }
    }, 120);
    return () => clearTimeout(timer);
  }, [spriteQuery, spriteOpen]);

  // 加载 F1 行情（支持本地未入库时自动拉取落盘）
  const loadQuote = useCallback(
    async (identifier: string, per: 'D' | 'W' | 'M', adj: 'hfq' | 'qfq' | 'none') => {
      setQuoteLoading(true);
      try {
        const url = `/api/quote/${encodeURIComponent(identifier)}?period=${per}&adjust=${adj}&auto_fetch=true`;
        const res = await fetch(url);
        const data = await res.json();
        if (!res.ok) {
          throw new Error(data.detail || '行情加载失败');
        }
        setQuoteData(data);
        setActiveId(data.meta.dataset_id);

        if (data.auto_fetched) {
          showNotice(`已自动从开源权威接口拉取 [${data.meta.name}] 并永久存入本地 DuckDB (${data.meta.row_count} 条)`);
          refreshSidebarAndStatus();
        }

        // 若不是期货品种而当前副图是 OI，自动切为 MACD；若是期货则可用 OI
        if (data.meta.fetcher_type === 'a_stock' || data.meta.fetcher_type === 'cn_index' || data.meta.fetcher_type === 'sw_index') {
          setSubInd((prev) => (prev === 'OI' ? 'MACD' : prev));
        }

        // 若是 A 股个股，自动加载其 F9 季度财务关键指标
        if (data.meta.fetcher_type === 'a_stock') {
          const code6 = String(data.meta.symbol).split(':')[0];
          fetch(`/api/stock/${code6}/financials`)
            .then((r) => r.json())
            .then((fData) => setFinancialData({ columns: fData.columns || [], rows: fData.rows || [] }))
            .catch(() => setFinancialData({ columns: [], rows: [] }));
        } else {
          setFinancialData({ columns: [], rows: [] });
          setF1BottomTab((prev) => (prev === 'f9' ? 'bars' : prev));
        }
      } catch (err: any) {
        showNotice(err.message || '加载失败', true);
      } finally {
        setQuoteLoading(false);
      }
    },
    [refreshSidebarAndStatus, showNotice]
  );

  useEffect(() => {
    loadQuote(activeId, period, stockAdjust);
  }, [activeId, period, stockAdjust, loadQuote]);

  // 执行跨市场对比与实证统计 (F2 / F3 共用引擎)
  const runComparison = useCallback(
    async (overrideParams?: Partial<{
      basket: BasketSelection[];
      start: string;
      freq: string;
      agg: string;
      join: string;
      spread: string;
      w1: number;
      w2: number;
      incRet: boolean;
    }>) => {
      const curBasket = overrideParams?.basket ?? basket;
      if (curBasket.length === 0) {
        showNotice('请至少在对比篮中添加 1 个品种或指标', true);
        return;
      }
      setCmpLoading(true);
      try {
        const curJoin = overrideParams?.join ?? cmpJoin;
        const payload = {
          selections: curBasket.map((b) => ({ dataset_id: b.dataset_id, field: b.field })),
          start_date: overrideParams?.start ?? cmpStart,
          end_date: cmpEnd || null,
          freq: overrideParams?.freq ?? cmpFreq,
          agg: overrideParams?.agg ?? cmpAgg,
          join_mode: curJoin === 'inner' ? 'inner' : 'outer',
          ffill: curJoin !== 'inner',
          spread_mode: overrideParams?.spread ?? spreadMode,
          weight_a: overrideParams?.w1 ?? weightA,
          weight_b: overrideParams?.w2 ?? weightB,
          include_log_returns: overrideParams?.incRet ?? incLogRet,
          auto_fetch: true,
        };
        const res = await fetch('/api/compare', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || '对比计算失败');
        setCmpResult(data);
        refreshSidebarAndStatus();
      } catch (err: any) {
        showNotice(err.message, true);
      } finally {
        setCmpLoading(false);
      }
    },
    [basket, cmpStart, cmpEnd, cmpFreq, cmpAgg, cmpJoin, spreadMode, weightA, weightB, incLogRet, refreshSidebarAndStatus, showNotice]
  );

  // 切换到 F2 或 F3 时若尚未计算则自动运行一次
  useEffect(() => {
    if ((activeTab === 'F2' || activeTab === 'F3') && !cmpResult && basket.length > 0) {
      runComparison();
    }
  }, [activeTab]);

  const addToBasket = (item: { dataset_id: string; name: string; default_field?: string; available_fields?: string[] }) => {
    setBasket((prev) => {
      if (prev.some((x) => x.dataset_id === item.dataset_id && x.field === (item.default_field || 'close'))) {
        showNotice(`${item.name} 已在对比篮中`);
        return prev;
      }
      const fields = item.available_fields || ['close', 'settle', 'open_interest', 'volume', 'value', 'spot_price', 'basis_rate'];
      const defFld = item.default_field || fields[0];
      showNotice(`已将 [${item.name}] 加入 F2/F3 对比篮`);
      return [
        ...prev,
        {
          dataset_id: item.dataset_id,
          label: item.name.split(' (')[0],
          field: defFld,
          available_fields: fields,
        },
      ];
    });
  };

  const triggerExport = async (fmt: 'xlsx' | 'csv', utf8Bom = true) => {
    try {
      const payload = {
        selections: basket.map((b) => ({ dataset_id: b.dataset_id, field: b.field })),
        start_date: cmpStart,
        end_date: cmpEnd || null,
        freq: cmpFreq,
        agg: cmpAgg,
        join_mode: cmpJoin === 'inner' ? 'inner' : 'outer',
        ffill: cmpJoin !== 'inner',
        spread_mode: spreadMode,
        weight_a: weightA,
        weight_b: weightB,
        include_log_returns: incLogRet,
        auto_fetch: true,
        fmt,
        utf8_bom: utf8Bom,
      };
      const res = await fetch('/api/export', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      if (!res.ok) {
        const err = await res.json();
        throw new Error(err.detail || '导出失败');
      }
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      const tag = new Date().toISOString().slice(0, 10).replace(/-/g, '');
      a.download = `wind_lite_research_${tag}.${fmt}`;
      a.click();
      URL.revokeObjectURL(url);
      showNotice(`已成功导出 ${fmt.toUpperCase()} 文件`);
    } catch (e: any) {
      showNotice(e.message, true);
    }
  };

  // 左侧品种列表过滤
  const categories = useMemo(() => {
    const src = navMode === 'stored' ? storedList : catalogList;
    const set = new Set<string>(src.map((x) => x.category));
    return ['全部', ...Array.from(set).sort()];
  }, [navMode, storedList, catalogList]);

  const filteredWatchList = useMemo(() => {
    const src = navMode === 'stored' ? storedList : catalogList;
    const kw = navFilter.trim().toLowerCase();
    return src.filter((item) => {
      if (navCategory !== '全部' && item.category !== navCategory) return false;
      if (kw) {
        const text = `${item.dataset_id} ${item.name} ${item.symbol} ${item.exchange}`.toLowerCase();
        if (!text.includes(kw)) return false;
      }
      return true;
    });
  }, [navMode, storedList, catalogList, navCategory, navFilter]);

  // F1 非 OHLCV 品种（期现基差、宏观 EDB、仓单库存）的 ECharts 配置
  const f1SeriesChartOption = useMemo(() => {
    if (!quoteData || quoteData.meta?.table_type !== 'series') return {};
    const bars = quoteData.bars || [];
    const dates = bars.map((b: any) => b.trade_date);
    const isBasis = quoteData.meta.fetcher_type === 'spot_basis';

    if (isBasis) {
      return {
        backgroundColor: '#FFFFFF',
        tooltip: { trigger: 'axis', axisPointer: { type: 'cross' } },
        legend: { top: 6, textStyle: { fontSize: 11.5 } },
        grid: [
          { left: 58, right: 30, top: 36, height: '54%' },
          { left: 58, right: 30, top: '70%', height: '20%' },
        ],
        xAxis: [
          { type: 'category', data: dates, gridIndex: 0, axisLabel: { show: false } },
          { type: 'category', data: dates, gridIndex: 1, axisLabel: { fontSize: 11 } },
        ],
        yAxis: [
          { type: 'value', scale: true, gridIndex: 0, splitLine: { lineStyle: { color: '#EAEFF5' } } },
          { type: 'value', scale: true, gridIndex: 1, name: '基差', splitLine: { lineStyle: { color: '#EAEFF5' } } },
        ],
        dataZoom: [
          { type: 'inside', xAxisIndex: [0, 1], start: Math.max(0, 100 - (500 / Math.max(dates.length, 1)) * 100), end: 100 },
          { type: 'slider', xAxisIndex: [0, 1], height: 16, bottom: 4 },
        ],
        series: [
          { name: '现货价格', type: 'line', xAxisIndex: 0, yAxisIndex: 0, showSymbol: false, lineStyle: { width: 1.6, color: '#1B5EA8' }, data: bars.map((b: any) => b.spot_price) },
          { name: '主力期货价', type: 'line', xAxisIndex: 0, yAxisIndex: 0, showSymbol: false, lineStyle: { width: 1.6, color: '#D97706' }, data: bars.map((b: any) => b.futures_price) },
          {
            name: '期现基差(现货-期货)',
            type: 'bar',
            xAxisIndex: 1,
            yAxisIndex: 1,
            itemStyle: {
              color: (p: any) => (p.value >= 0 ? 'rgba(201,42,42,0.72)' : 'rgba(8,127,91,0.72)'),
            },
            data: bars.map((b: any) => b.value),
          },
        ],
      };
    }

    return {
      backgroundColor: '#FFFFFF',
      tooltip: { trigger: 'axis' },
      grid: { left: 58, right: 28, top: 28, bottom: 48 },
      xAxis: { type: 'category', data: dates, axisLabel: { fontSize: 11 } },
      yAxis: { type: 'value', scale: true, name: quoteData.meta.unit || '', splitLine: { lineStyle: { color: '#EAEFF5' } } },
      dataZoom: [
        { type: 'inside', start: 0, end: 100 },
        { type: 'slider', height: 16, bottom: 8 },
      ],
      series: [
        {
          name: quoteData.meta.name,
          type: 'line',
          showSymbol: dates.length < 150,
          lineStyle: { width: 1.8, color: '#1B5EA8' },
          areaStyle: { color: 'rgba(27, 94, 168, 0.08)' },
          data: bars.map((b: any) => b.value),
        },
      ],
    };
  }, [quoteData]);

  // F1 底部历史行情明细 AG Grid 列定义
  const f1BarColDefs = useMemo<ColDef[]>(() => {
    if (!quoteData) return [];
    const ft = quoteData.meta?.fetcher_type;
    if (quoteData.meta?.table_type === 'series') {
      if (ft === 'spot_basis') {
        return [
          { field: 'trade_date', headerName: '交易日期', width: 115, pinned: 'left' },
          { field: 'spot_price', headerName: '现货价格', width: 115, cellClass: 'ag-cell-num', valueFormatter: (p) => fmtNum(p.value, 2) },
          { field: 'futures_price', headerName: '期货价格', width: 115, cellClass: 'ag-cell-num', valueFormatter: (p) => fmtNum(p.value, 2) },
          {
            field: 'value',
            headerName: '基差(现货-期货)',
            width: 130,
            cellClass: (p) => `ag-cell-num ${p.value > 0 ? 'up-color' : p.value < 0 ? 'down-color' : ''}`,
            valueFormatter: (p) => fmtNum(p.value, 2),
          },
          { field: 'basis_rate', headerName: '基差率(%)', width: 110, cellClass: 'ag-cell-num', valueFormatter: (p) => fmtNum(p.value, 2) },
          { field: 'extra_info', headerName: '备注/合约', flex: 1 },
        ];
      }
      return [
        { field: 'trade_date', headerName: '日期', width: 120, pinned: 'left' },
        { field: 'value', headerName: `指标数值 (${quoteData.meta.unit || ''})`, width: 160, cellClass: 'ag-cell-num', valueFormatter: (p) => fmtNum(p.value, 4) },
        { field: 'extra_info', headerName: '指标标识', flex: 1 },
      ];
    }

    const cols: ColDef[] = [
      { field: 'trade_date', headerName: '交易日期', width: 112, pinned: 'left' },
      { field: 'open', headerName: '开盘价', width: 98, cellClass: 'ag-cell-num', valueFormatter: (p) => fmtNum(p.value, 2) },
      { field: 'high', headerName: '最高价', width: 98, cellClass: 'ag-cell-num', valueFormatter: (p) => fmtNum(p.value, 2) },
      { field: 'low', headerName: '最低价', width: 98, cellClass: 'ag-cell-num', valueFormatter: (p) => fmtNum(p.value, 2) },
      { field: 'close', headerName: '收盘价', width: 102, cellClass: 'ag-cell-num', valueFormatter: (p) => fmtNum(p.value, 2) },
      {
        field: 'pct_chg',
        headerName: '涨跌幅(%)',
        width: 96,
        cellClass: (p) => `ag-cell-num ${p.value > 0 ? 'up-color' : p.value < 0 ? 'down-color' : ''}`,
        valueFormatter: (p) => (p.value != null ? `${p.value > 0 ? '+' : ''}${Number(p.value).toFixed(2)}%` : '--'),
      },
    ];

    if (ft === 'futures_main' || ft === 'futures_contract' || ft === 'foreign_futures') {
      cols.push(
        { field: 'settle', headerName: '结算价(Settle)', width: 114, cellClass: 'ag-cell-num', valueFormatter: (p) => fmtNum(p.value, 2) },
        { field: 'volume', headerName: '成交量(手)', width: 115, cellClass: 'ag-cell-num', valueFormatter: (p) => fmtNum(p.value, 0) },
        { field: 'open_interest', headerName: '持仓量(手)', width: 118, cellClass: 'ag-cell-num', valueFormatter: (p) => fmtNum(p.value, 0) }
      );
    } else if (ft === 'a_stock') {
      cols.push(
        { field: 'turnover_rate', headerName: '换手率(%)', width: 102, cellClass: 'ag-cell-num', valueFormatter: (p) => fmtNum(p.value, 2) },
        { field: 'volume', headerName: '成交量(手)', width: 120, cellClass: 'ag-cell-num', valueFormatter: (p) => fmtNum(p.value, 0) },
        { field: 'turnover', headerName: '成交额', width: 118, cellClass: 'ag-cell-num', valueFormatter: (p) => fmtCompact(p.value) }
      );
    } else {
      cols.push(
        { field: 'volume', headerName: '成交量', width: 125, cellClass: 'ag-cell-num', valueFormatter: (p) => fmtCompact(p.value) },
        { field: 'turnover', headerName: '成交额', width: 125, cellClass: 'ag-cell-num', valueFormatter: (p) => fmtCompact(p.value) }
      );
    }
    return cols;
  }, [quoteData]);

  // F9 股票季度财务指标 AG Grid 列定义
  const f9ColDefs = useMemo<ColDef[]>(() => {
    return (financialData.columns || []).map((col) => {
      if (col === 'report_date') {
        return { field: col, headerName: '报告期', width: 112, pinned: 'left' };
      }
      const isBigMoney = col.includes('收入') || col.includes('利润');
      return {
        field: col,
        headerName: isBigMoney ? `${col}` : col,
        width: 132,
        cellClass: 'ag-cell-num',
        valueFormatter: (p) => (isBigMoney ? fmtCompact(p.value) : fmtNum(p.value, 2)),
      };
    });
  }, [financialData.columns]);

  // F2 跨市场主对比图 ECharts 配置
  const f2MainChartOption = useMemo(() => {
    if (!cmpResult) return {};
    const seriesSrc = cmpChartMode === 'base100' ? cmpResult.norm_series : cmpResult.raw_series;
    const useDualAxis = cmpChartMode === 'dual' && seriesSrc.length === 2;
    const palette = ['#1B5EA8', '#C92A2A', '#D97706', '#087F5B', '#6D28D9', '#0E7490'];

    return {
      backgroundColor: '#FFFFFF',
      tooltip: { trigger: 'axis', axisPointer: { type: 'cross' } },
      legend: { top: 6, textStyle: { fontSize: 11.5, color: '#1F2937' } },
      grid: { left: 62, right: useDualAxis ? 62 : 28, top: 38, bottom: 44 },
      xAxis: { type: 'category', data: cmpResult.dates, axisLabel: { fontSize: 11 } },
      yAxis: useDualAxis
        ? [
            { type: 'value', scale: true, name: seriesSrc[0]?.name, splitLine: { lineStyle: { color: '#EAEFF5' } } },
            { type: 'value', scale: true, name: seriesSrc[1]?.name, splitLine: { show: false } },
          ]
        : {
            type: 'value',
            scale: true,
            name: cmpChartMode === 'base100' ? '基期归一化 (起点=100)' : '',
            splitLine: { lineStyle: { color: '#EAEFF5' } },
          },
      dataZoom: [
        { type: 'inside', start: 0, end: 100 },
        { type: 'slider', height: 15, bottom: 6 },
      ],
      series: seriesSrc.map((s: any, idx: number) => ({
        name: s.name,
        type: 'line',
        yAxisIndex: useDualAxis && idx === 1 ? 1 : 0,
        showSymbol: cmpResult.dates.length < 100,
        lineStyle: { width: 1.7, color: palette[idx % palette.length] },
        itemStyle: { color: palette[idx % palette.length] },
        data: s.data,
      })),
    };
  }, [cmpResult, cmpChartMode]);

  // F2 价差/比价均值回归通道图 ECharts 配置
  const f2SpreadChartOption = useMemo(() => {
    if (!cmpResult?.spread) return null;
    const sp = cmpResult.spread;
    return {
      backgroundColor: '#FFFFFF',
      tooltip: { trigger: 'axis' },
      grid: { left: 62, right: 54, top: 26, bottom: 26 },
      xAxis: { type: 'category', data: sp.dates, axisLabel: { fontSize: 11 } },
      yAxis: { type: 'value', scale: true, splitLine: { lineStyle: { color: '#EAEFF5' } } },
      series: [
        {
          name: sp.name,
          type: 'line',
          showSymbol: false,
          lineStyle: { width: 1.6, color: '#162B4C' },
          areaStyle: { color: 'rgba(27, 94, 168, 0.06)' },
          data: sp.values,
          markLine: {
            symbol: 'none',
            label: { fontSize: 10.5, formatter: '{b}: {c}' },
            data: [
              { name: '均值', yAxis: sp.mean, lineStyle: { color: '#D97706', type: 'dashed', width: 1.3 } },
              { name: '+2SD', yAxis: sp.upper_2sd, lineStyle: { color: '#C92A2A', type: 'dotted', width: 1.1 } },
              { name: '-2SD', yAxis: sp.lower_2sd, lineStyle: { color: '#087F5B', type: 'dotted', width: 1.1 } },
            ],
          },
        },
      ],
    };
  }, [cmpResult]);

  // F3 对齐后宽表 AG Grid 列定义
  const f3AlignedCols = useMemo<ColDef[]>(() => {
    if (!cmpResult?.columns) return [];
    return cmpResult.columns.map((c: string) =>
      c === 'trade_date'
        ? { field: c, headerName: '日期', width: 115, pinned: 'left' }
        : {
            field: c,
            headerName: c,
            minWidth: 145,
            flex: 1,
            cellClass: 'ag-cell-num',
            valueFormatter: (p: any) => fmtNum(p.value, 4),
          }
    );
  }, [cmpResult]);

  // F4 本地已入库数据资产表列定义
  const f4AssetCols = useMemo<ColDef[]>(
    () => [
      { field: 'dataset_id', headerName: '数据集ID', width: 155, pinned: 'left' },
      { field: 'name', headerName: '品种/指标名称', width: 210 },
      { field: 'category', headerName: '所属板块', width: 145 },
      { field: 'exchange', headerName: '交易所/机构', width: 120 },
      { field: 'freq', headerName: '频率', width: 64 },
      { field: 'unit', headerName: '单位', width: 84 },
      { field: 'start_date', headerName: '起始日期', width: 105, cellClass: 'ag-cell-num' },
      { field: 'end_date', headerName: '最新日期', width: 105, cellClass: 'ag-cell-num' },
      { field: 'row_count', headerName: '记录条数', width: 95, cellClass: 'ag-cell-num', valueFormatter: (p) => fmtNum(p.value, 0) },
      {
        headerName: '操作',
        width: 170,
        cellRenderer: (params: any) => {
          const id = params.data?.dataset_id;
          return (
            <div style={{ display: 'flex', gap: 4, alignItems: 'center', height: '100%' }}>
              <button
                className="mini-add-btn"
                onClick={() => {
                  setActiveId(id);
                  setActiveTab('F1');
                }}
              >
                查看
              </button>
              <button
                className="mini-add-btn"
                onClick={async () => {
                  const r = await fetch(`/api/health/${encodeURIComponent(id)}`).then((x) => x.json());
                  setHealthReport(r);
                }}
              >
                体检
              </button>
              <button
                className="mini-add-btn"
                onClick={async () => {
                  await fetch(`/api/datasets/${encodeURIComponent(id)}`, { method: 'DELETE' });
                  showNotice(`已删除本地数据集 ${id}`);
                  refreshSidebarAndStatus();
                }}
              >
                删除
              </button>
            </div>
          );
        },
      },
      { field: 'source', headerName: '上游开源数据接口来源', minWidth: 280, flex: 1 },
    ],
    [refreshSidebarAndStatus, showNotice]
  );

  const meta = quoteData?.meta;
  const latest = quoteData?.latest || {};
  const reversedBars = useMemo(() => [...(quoteData?.bars || [])].reverse(), [quoteData]);

  return (
    <div className="wind-shell" onClick={() => setSpriteOpen(false)}>
      {/* ==================== 顶部万得深蓝命令栏 ==================== */}
      <header className="wind-topbar">
        <div className="wind-brand">
          <span>WIND-LITE TERMINAL</span>
          <span className="wind-brand-sub">大宗商品 / A股 / 行业指数 / EDB 本地数据库</span>
        </div>

        {/* 键盘精灵搜索框 */}
        <div className="sprite-wrap" onClick={(e) => e.stopPropagation()}>
          <input
            ref={spriteInputRef}
            className="sprite-input"
            value={spriteQuery}
            onFocus={() => setSpriteOpen(true)}
            onChange={(e) => {
              setSpriteQuery(e.target.value);
              setSpriteOpen(true);
            }}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && spriteQuery.trim()) {
                const target = spriteResults.length > 0 ? spriteResults[0].default_dataset_id : spriteQuery.trim();
                setSpriteOpen(false);
                setActiveTab('F1');
                loadQuote(target, period, stockAdjust);
              }
            }}
            placeholder="按 / 搜索代码或简称: 601899 / 002460 / RB0 / RB2510 / 801050 / PPI (回车按需拉取)"
          />
          {spriteOpen && (
            <div className="sprite-dropdown">
              <div
                style={{
                  padding: '4px 8px',
                  fontSize: 11,
                  background: '#EEF2F7',
                  borderBottom: '1px solid #CBD3DF',
                  display: 'flex',
                  justifyContent: 'space-between',
                }}
              >
                <span>键盘精灵检索（点击查看并自动入库，或加入对比篮）</span>
                {spriteQuery.trim() && (
                  <span
                    style={{ color: '#1B5EA8', cursor: 'pointer', fontWeight: 600 }}
                    onClick={() => {
                      setSpriteOpen(false);
                      setActiveTab('F1');
                      loadQuote(spriteQuery.trim(), period, stockAdjust);
                    }}
                  >
                    直接拉取 "{spriteQuery.trim()}"
                  </span>
                )}
              </div>
              {spriteResults.map((item) => (
                <div
                  key={`${item.sec_type}_${item.code}_${item.default_dataset_id}`}
                  className="sprite-row"
                  onClick={() => {
                    setSpriteOpen(false);
                    setActiveTab('F1');
                    loadQuote(item.default_dataset_id, period, stockAdjust);
                  }}
                >
                  <span className="num-mono" style={{ fontWeight: 600, color: '#162B4C' }}>
                    {item.code}
                  </span>
                  <span className="truncate-line">{item.name}</span>
                  <span className="badge-tag">{item.sec_type}</span>
                  <span className={`badge-tag ${item.is_stored ? 'badge-stored' : ''}`}>
                    {item.is_stored ? '本地已存' : '按需拉取'}
                  </span>
                  <button
                    className="mini-add-btn"
                    onClick={(e) => {
                      e.stopPropagation();
                      addToBasket({
                        dataset_id: item.default_dataset_id,
                        name: item.name,
                      });
                    }}
                  >
                    +对比篮
                  </button>
                </div>
              ))}
              {spriteResults.length === 0 && (
                <div style={{ padding: '10px 8px', fontSize: 12, color: '#6B7280' }}>
                  未在当前索引中找到匹配项。若输入的是有效 6 位 A 股代码或期货合约代码（如 RB2510），直接按回车即可自动联网拉取入库。
                </div>
              )}
            </div>
          )}
        </div>

        {/* F1 - F4 模块切换 */}
        <nav className="wind-nav-tabs">
          <button className={`wind-nav-btn ${activeTab === 'F1' ? 'active' : ''}`} onClick={() => setActiveTab('F1')}>
            F1 行情与深度资料
          </button>
          <button className={`wind-nav-btn ${activeTab === 'F2' ? 'active' : ''}`} onClick={() => setActiveTab('F2')}>
            F2 跨市场与EDB对比 ({basket.length})
          </button>
          <button className={`wind-nav-btn ${activeTab === 'F3' ? 'active' : ''}`} onClick={() => setActiveTab('F3')}>
            F3 实证计量与导出
          </button>
          <button
            className={`wind-nav-btn ${activeTab === 'F4' ? 'active' : ''}`}
            onClick={() => {
              setActiveTab('F4');
              fetch('/api/logs').then((r) => r.json()).then((d) => setFetchLogs(d.logs || []));
            }}
          >
            F4 本地数据资产与SQL
          </button>
        </nav>

        <div className="wind-db-stat num-mono">
          {statusInfo
            ? `DuckDB: ${statusInfo.stored_datasets_count} 集 | ${Number(statusInfo.total_rows).toLocaleString()} 行 | ${statusInfo.db_size_mb} MB`
            : '连接中...'}
        </div>
      </header>

      {toast && <div className={`status-toast ${toast.isErr ? 'err' : ''}`}>{toast.msg}</div>}

      {/* ==================== 主体左右分栏 ==================== */}
      <div className="wind-body">
        {/* 左侧市场报价与目录导航栏 */}
        <aside className="wind-sidebar">
          <div className="sidebar-controls">
            <div className="seg-row">
              <button
                className={`btn-wind ${navMode === 'stored' ? 'active' : ''}`}
                style={{ flex: 1 }}
                onClick={() => {
                  setNavMode('stored');
                  setNavCategory('全部');
                }}
              >
                本地已存 ({storedList.length})
              </button>
              <button
                className={`btn-wind ${navMode === 'catalog' ? 'active' : ''}`}
                style={{ flex: 1 }}
                onClick={() => {
                  setNavMode('catalog');
                  setNavCategory('全部');
                }}
              >
                预置目录 ({catalogList.length})
              </button>
            </div>
            <select className="select-wind" value={navCategory} onChange={(e) => setNavCategory(e.target.value)}>
              {categories.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
            <input
              className="input-wind"
              placeholder="过滤当前列表 (代码/名称)..."
              value={navFilter}
              onChange={(e) => setNavFilter(e.target.value)}
            />
          </div>

          <div className="watch-header">
            <span>名称 / 代码</span>
            <span style={{ textAlign: 'right' }}>最新值</span>
            <span style={{ textAlign: 'right' }}>涨跌%</span>
            <span style={{ textAlign: 'right' }}>对比</span>
          </div>

          <div className="watch-list">
            {filteredWatchList.map((item) => {
              const pct = item.latest_pct_chg;
              const cls = pct > 0 ? 'up-color' : pct < 0 ? 'down-color' : '';
              return (
                <div
                  key={item.dataset_id}
                  className={`watch-item ${activeId === item.dataset_id ? 'selected' : ''}`}
                  onClick={() => {
                    setActiveTab('F1');
                    loadQuote(item.dataset_id, period, stockAdjust);
                  }}
                >
                  <div className="truncate-line">
                    <div className="watch-name truncate-line">{item.name.split(' (')[0]}</div>
                    <div className="watch-code num-mono">
                      {item.symbol} {navMode === 'catalog' && !item.is_stored ? '[未下载]' : ''}
                    </div>
                  </div>
                  <div className={`num-mono ${cls}`} style={{ textAlign: 'right', fontSize: 12 }}>
                    {item.latest_value != null ? fmtNum(item.latest_value, 2) : '--'}
                  </div>
                  <div className={`num-mono ${cls}`} style={{ textAlign: 'right', fontSize: 11.5 }}>
                    {pct != null ? `${pct > 0 ? '+' : ''}${Number(pct).toFixed(2)}%` : item.freq}
                  </div>
                  <div style={{ textAlign: 'right' }}>
                    <button
                      className="mini-add-btn"
                      title="加入 F2/F3 对比篮"
                      onClick={(e) => {
                        e.stopPropagation();
                        addToBasket(item);
                      }}
                    >
                      +
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        </aside>

        {/* 右侧主工作区 */}
        <main className="wind-main">
          {/* ==================== F1: 行情与深度资料 ==================== */}
          {activeTab === 'F1' && (
            <>
              {/* 顶部证券报价横幅 */}
              <div className="quote-banner">
                <div>
                  <span className="quote-title-name">{meta?.name || activeId}</span>
                  <span className="quote-title-code num-mono">
                    [{meta?.dataset_id}] {meta?.exchange} | 单位: {meta?.unit || '--'}
                  </span>
                </div>

                {meta?.table_type === 'ohlcv' ? (
                  <>
                    <div
                      className={`quote-price-big num-mono ${
                        (latest.pct_chg ?? 0) > 0 ? 'up-color' : (latest.pct_chg ?? 0) < 0 ? 'down-color' : ''
                      }`}
                    >
                      {fmtNum(latest.close, 2)}
                      <span style={{ fontSize: 12.5, marginLeft: 8 }}>
                        {latest.change != null ? `${latest.change > 0 ? '+' : ''}${fmtNum(latest.change, 2)}` : ''}{' '}
                        {latest.pct_chg != null ? `(${latest.pct_chg > 0 ? '+' : ''}${fmtNum(latest.pct_chg, 2)}%)` : ''}
                      </span>
                    </div>
                    <div className="quote-kv-group num-mono">
                      <div className="quote-kv">
                        <span className="quote-k">日期</span>
                        <span>{latest.date || '--'}</span>
                      </div>
                      <div className="quote-kv">
                        <span className="quote-k">开盘</span>
                        <span>{fmtNum(latest.open, 2)}</span>
                      </div>
                      <div className="quote-kv">
                        <span className="quote-k">最高</span>
                        <span>{fmtNum(latest.high, 2)}</span>
                      </div>
                      <div className="quote-kv">
                        <span className="quote-k">最低</span>
                        <span>{fmtNum(latest.low, 2)}</span>
                      </div>
                      {latest.settle != null && (
                        <div className="quote-kv">
                          <span className="quote-k">结算价</span>
                          <span style={{ fontWeight: 600 }}>{fmtNum(latest.settle, 2)}</span>
                        </div>
                      )}
                      {latest.turnover_rate != null && (
                        <div className="quote-kv">
                          <span className="quote-k">换手率</span>
                          <span>{fmtNum(latest.turnover_rate, 2)}%</span>
                        </div>
                      )}
                      <div className="quote-kv">
                        <span className="quote-k">成交量</span>
                        <span>{fmtCompact(latest.volume)}</span>
                      </div>
                      {latest.open_interest != null && (
                        <div className="quote-kv">
                          <span className="quote-k">持仓量</span>
                          <span>{fmtCompact(latest.open_interest)}</span>
                        </div>
                      )}
                    </div>
                  </>
                ) : (
                  <div className="quote-kv-group num-mono">
                    <div className="quote-kv">
                      <span className="quote-k">最新日期</span>
                      <span>{latest.date || '--'}</span>
                    </div>
                    <div className="quote-kv">
                      <span className="quote-k">最新数值</span>
                      <span style={{ fontWeight: 700, color: '#1B5EA8' }}>{fmtNum(latest.value, 2)}</span>
                    </div>
                    {latest.spot_price != null && (
                      <>
                        <div className="quote-kv">
                          <span className="quote-k">现货价</span>
                          <span>{fmtNum(latest.spot_price, 2)}</span>
                        </div>
                        <div className="quote-kv">
                          <span className="quote-k">主力期货价</span>
                          <span>{fmtNum(latest.futures_price, 2)}</span>
                        </div>
                        <div className="quote-kv">
                          <span className="quote-k">基差率</span>
                          <span>{fmtNum(latest.basis_rate, 2)}%</span>
                        </div>
                      </>
                    )}
                  </div>
                )}
              </div>

              {/* K线周期、股票复权口径与指标控制栏 */}
              <div className="panel-toolbar">
                {meta?.table_type === 'ohlcv' && (
                  <>
                    <div className="toolbar-group">
                      <span className="toolbar-label">周期:</span>
                      {(['D', 'W', 'M'] as const).map((p) => (
                        <button
                          key={p}
                          className={`btn-wind ${period === p ? 'active' : ''}`}
                          onClick={() => setPeriod(p)}
                        >
                          {p === 'D' ? '日线' : p === 'W' ? '周线' : '月线'}
                        </button>
                      ))}
                    </div>

                    {meta?.fetcher_type === 'a_stock' && (
                      <>
                        <div className="toolbar-divider" />
                        <div className="toolbar-group">
                          <span className="toolbar-label">股票复权:</span>
                          <button
                            className={`btn-wind ${stockAdjust === 'hfq' ? 'active' : ''}`}
                            onClick={() => setStockAdjust('hfq')}
                            title="金融学实证论文计算长期股票真实收益率标准口径"
                          >
                            后复权(论文标准)
                          </button>
                          <button
                            className={`btn-wind ${stockAdjust === 'qfq' ? 'active' : ''}`}
                            onClick={() => setStockAdjust('qfq')}
                          >
                            前复权(看盘)
                          </button>
                          <button
                            className={`btn-wind ${stockAdjust === 'none' ? 'active' : ''}`}
                            onClick={() => setStockAdjust('none')}
                          >
                            不复权
                          </button>
                        </div>
                      </>
                    )}

                    <div className="toolbar-divider" />
                    <div className="toolbar-group">
                      <span className="toolbar-label">主图叠加:</span>
                      {(['MA', 'BOLL', 'SETTLE_LINE', 'NONE'] as const).map((ind) => (
                        <button
                          key={ind}
                          className={`btn-wind ${mainInd === ind ? 'active' : ''}`}
                          onClick={() => setMainInd(ind)}
                        >
                          {ind === 'SETTLE_LINE' ? '结算价线' : ind === 'NONE' ? '无' : ind}
                        </button>
                      ))}
                    </div>

                    <div className="toolbar-divider" />
                    <div className="toolbar-group">
                      <span className="toolbar-label">副图指标:</span>
                      {(['OI', 'MACD', 'KDJ', 'RSI'] as const).map((ind) => (
                        <button
                          key={ind}
                          className={`btn-wind ${subInd === ind ? 'active' : ''}`}
                          onClick={() => setSubInd(ind)}
                        >
                          {ind === 'OI' ? '持仓量(OI)' : ind}
                        </button>
                      ))}
                    </div>
                  </>
                )}

                <div style={{ marginLeft: 'auto', display: 'flex', gap: 6 }}>
                  {quoteLoading && <span style={{ fontSize: 12, color: '#1B5EA8', alignSelf: 'center' }}>数据同步中...</span>}
                  {meta && (
                    <>
                      <button
                        className="btn-wind"
                        onClick={async () => {
                          showNotice(`正在增量更新 ${meta.name} 至最新交易日...`);
                          const r = await fetch('/api/fetch', {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({ identifier: meta.dataset_id, mode: 'incremental', adjust: stockAdjust }),
                          }).then((x) => x.json());
                          showNotice(`更新完成: 库内共 ${r.total_rows} 条 (至 ${r.end_date})`);
                          loadQuote(meta.dataset_id, period, stockAdjust);
                          refreshSidebarAndStatus();
                        }}
                      >
                        增量更新
                      </button>
                      <button className="btn-wind primary" onClick={() => addToBasket(meta)}>
                        + 加入对比篮
                      </button>
                    </>
                  )}
                </div>
              </div>

              {/* 上图下表固定工作台 */}
              <div className="split-v">
                <div className="pane-top">
                  {meta?.table_type === 'ohlcv' ? (
                    <KlineCanvas bars={quoteData?.bars || []} mainIndicator={mainInd} subIndicator={subInd} />
                  ) : (
                    <EChartBox option={f1SeriesChartOption} />
                  )}
                </div>

                <div className="pane-bottom">
                  <div className="sub-tabs">
                    <button
                      className={`sub-tab-btn ${f1BottomTab === 'bars' ? 'active' : ''}`}
                      onClick={() => setF1BottomTab('bars')}
                    >
                      历史行情明细 ({reversedBars.length} 条)
                    </button>
                    {meta?.fetcher_type === 'a_stock' && (
                      <button
                        className={`sub-tab-btn ${f1BottomTab === 'f9' ? 'active' : ''}`}
                        onClick={() => setF1BottomTab('f9')}
                      >
                        F9 季度财务关键指标 ({financialData.rows.length} 期)
                      </button>
                    )}
                    <button
                      className={`sub-tab-btn ${f1BottomTab === 'meta' ? 'active' : ''}`}
                      onClick={() => setF1BottomTab('meta')}
                    >
                      口径与数据血缘说明
                    </button>
                  </div>

                  <div style={{ flex: 1, minHeight: 0 }}>
                    {f1BottomTab === 'bars' && (
                      <div className="ag-theme-balham" style={{ width: '100%', height: '100%' }}>
                        <AgGridReact
                          rowData={reversedBars}
                          columnDefs={f1BarColDefs}
                          defaultColDef={{ sortable: true, resizable: true, filter: true }}
                          animateRows={false}
                        />
                      </div>
                    )}

                    {f1BottomTab === 'f9' && (
                      <div className="ag-theme-balham" style={{ width: '100%', height: '100%' }}>
                        <AgGridReact
                          rowData={financialData.rows}
                          columnDefs={f9ColDefs}
                          defaultColDef={{ sortable: true, resizable: true }}
                          animateRows={false}
                        />
                      </div>
                    )}

                    {f1BottomTab === 'meta' && meta && (
                      <div style={{ padding: '12px 16px', overflowY: 'auto', height: '100%', lineHeight: 1.75 }}>
                        <table className="wind-table" style={{ maxWidth: 860 }}>
                          <tbody>
                            <tr>
                              <th style={{ width: 140 }}>本地数据集 ID</th>
                              <td className="num-mono">{meta.dataset_id}</td>
                            </tr>
                            <tr>
                              <th>证券 / 指标全称</th>
                              <td>{meta.name}</td>
                            </tr>
                            <tr>
                              <th>交易所 / 发布机构</th>
                              <td>{meta.exchange}</td>
                            </tr>
                            <tr>
                              <th>样本区间与条数</th>
                              <td className="num-mono">
                                {meta.start_date} 至 {meta.end_date} (共 {meta.row_count} 条，原始频率 {meta.freq})
                              </td>
                            </tr>
                            <tr>
                              <th>上游数据抓取来源</th>
                              <td>{meta.source}</td>
                            </tr>
                            <tr>
                              <th>最后入库更新时间</th>
                              <td className="num-mono">{meta.updated_at}</td>
                            </tr>
                            <tr>
                              <th>学术论文口径说明</th>
                              <td style={{ whiteSpace: 'normal' }}>{meta.notes}</td>
                            </tr>
                          </tbody>
                        </table>
                      </div>
                    )}
                  </div>
                </div>
              </div>
            </>
          )}

          {/* ==================== F2: 跨市场与 EDB 对比 ==================== */}
          {activeTab === 'F2' && (
            <div style={{ display: 'flex', flexDirection: 'column', height: '100%', minHeight: 0 }}>
              {/* 快捷研究主题模板栏 */}
              <div className="panel-toolbar" style={{ background: '#EEF2F7' }}>
                <span className="toolbar-label" style={{ fontWeight: 600 }}>
                  经典跨市场对比模板(未入库品种自动按需下载):
                </span>
                {COMPARE_PRESETS.map((tpl) => (
                  <button
                    key={tpl.title}
                    className="btn-wind"
                    onClick={() => {
                      const nextBasket: BasketSelection[] = tpl.items.map((it) => ({
                        dataset_id: it.id,
                        label: it.label,
                        field: it.field,
                        available_fields: ['close', 'settle', 'open_interest', 'volume', 'turnover_rate', 'value', 'spot_price', 'basis_rate'],
                      }));
                      setBasket(nextBasket);
                      setCmpStart(tpl.start);
                      setCmpFreq(tpl.freq);
                      setCmpAgg(tpl.agg);
                      setSpreadMode(tpl.spread_mode);
                      setWeightA(tpl.w1);
                      setWeightB(tpl.w2);
                      runComparison({
                        basket: nextBasket,
                        start: tpl.start,
                        freq: tpl.freq,
                        agg: tpl.agg,
                        spread: tpl.spread_mode,
                        w1: tpl.w1,
                        w2: tpl.w2,
                      });
                    }}
                  >
                    {tpl.title}
                  </button>
                ))}
              </div>

              {/* 对比篮与提取字段切换栏 */}
              <div className="basket-bar">
                <span className="toolbar-label" style={{ fontWeight: 600 }}>
                  当前对比序列:
                </span>
                {basket.map((b, idx) => (
                  <div key={`${b.dataset_id}_${idx}`} className="basket-chip">
                    <span style={{ fontWeight: 600, color: '#162B4C' }}>{b.label}</span>
                    <span className="num-mono" style={{ color: '#6B7280', fontSize: 11 }}>
                      [{b.dataset_id}]
                    </span>
                    <select
                      className="select-wind"
                      style={{ height: 20, fontSize: 11, padding: '0 4px' }}
                      value={b.field}
                      onChange={(e) => {
                        const next = [...basket];
                        next[idx] = { ...b, field: e.target.value };
                        setBasket(next);
                      }}
                    >
                      {b.available_fields.map((f) => (
                        <option key={f} value={f}>
                          {FIELD_NAMES[f] || f}
                        </option>
                      ))}
                    </select>
                    <button
                      className="chip-remove"
                      onClick={() => setBasket(basket.filter((_, i) => i !== idx))}
                    >
                      x
                    </button>
                  </div>
                ))}
                {basket.length > 0 && (
                  <button className="btn-wind" style={{ height: 22, fontSize: 11 }} onClick={() => setBasket([])}>
                    清空
                  </button>
                )}
              </div>

              {/* 频率对齐与价差公式工具栏 */}
              <div className="panel-toolbar">
                <div className="toolbar-group">
                  <span className="toolbar-label">起始:</span>
                  <input className="input-wind num-mono" type="date" value={cmpStart} onChange={(e) => setCmpStart(e.target.value)} />
                  <span className="toolbar-label">截止:</span>
                  <input className="input-wind num-mono" type="date" value={cmpEnd} onChange={(e) => setCmpEnd(e.target.value)} />
                </div>

                <div className="toolbar-group">
                  <span className="toolbar-label">频率:</span>
                  <select className="select-wind" value={cmpFreq} onChange={(e) => setCmpFreq(e.target.value)}>
                    <option value="D">日度 (D)</option>
                    <option value="W">周度 (W)</option>
                    <option value="M">月度 (M-宏观对齐)</option>
                  </select>
                  <select className="select-wind" value={cmpAgg} onChange={(e) => setCmpAgg(e.target.value)}>
                    <option value="last">期末值</option>
                    <option value="mean">期均值</option>
                  </select>
                  <select className="select-wind" value={cmpJoin} onChange={(e) => setCmpJoin(e.target.value)}>
                    <option value="inner">共同交易日(回归推荐)</option>
                    <option value="outer_ffill">并集+前值填充</option>
                  </select>
                </div>

                <div className="toolbar-divider" />
                <div className="toolbar-group">
                  <span className="toolbar-label">视图:</span>
                  <button className={`btn-wind ${cmpChartMode === 'dual' ? 'active' : ''}`} onClick={() => setCmpChartMode('dual')}>
                    双轴/原值叠加
                  </button>
                  <button className={`btn-wind ${cmpChartMode === 'base100' ? 'active' : ''}`} onClick={() => setCmpChartMode('base100')}>
                    基期=100涨跌幅
                  </button>
                </div>

                <div className="toolbar-divider" />
                <div className="toolbar-group">
                  <span className="toolbar-label">衍生公式(前2项):</span>
                  <select className="select-wind" value={spreadMode} onChange={(e) => setSpreadMode(e.target.value)}>
                    <option value="none">不计算衍生列</option>
                    <option value="diff">价差 (w1*A - w2*B)</option>
                    <option value="ratio">比价 (w1*A / w2*B)</option>
                    <option value="basis_pct">相对价差率% ((A-B)/A)</option>
                  </select>
                  {spreadMode !== 'none' && (
                    <>
                      <span className="toolbar-label">w1:</span>
                      <input
                        className="input-wind num-mono"
                        style={{ width: 54 }}
                        type="number"
                        value={weightA}
                        onChange={(e) => setWeightA(Number(e.target.value))}
                      />
                      <span className="toolbar-label">w2:</span>
                      <input
                        className="input-wind num-mono"
                        style={{ width: 54 }}
                        type="number"
                        value={weightB}
                        onChange={(e) => setWeightB(Number(e.target.value))}
                      />
                    </>
                  )}
                </div>

                <div style={{ marginLeft: 'auto', display: 'flex', gap: 5 }}>
                  <button className="btn-wind primary" disabled={cmpLoading} onClick={() => runComparison()}>
                    {cmpLoading ? '计算与同步中...' : '运行对齐与检验'}
                  </button>
                  <button className="btn-wind" onClick={() => setActiveTab('F3')}>
                    转至 F3 实证统计表
                  </button>
                  <button className="btn-wind" onClick={() => triggerExport('xlsx')}>
                    导出 XLSX
                  </button>
                </div>
              </div>

              {/* 双图工作区 */}
              <div style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column' }}>
                <div
                  style={{
                    flex: f2SpreadChartOption ? '0 0 58%' : '1 1 100%',
                    minHeight: 0,
                    background: '#FFFFFF',
                    borderBottom: '1px solid var(--wind-border)',
                  }}
                >
                  {cmpResult ? (
                    <EChartBox option={f2MainChartOption} />
                  ) : (
                    <div style={{ padding: 24, color: '#6B7280' }}>请点击上方【运行对齐与检验】或任一经典模板生成跨市场走势图。</div>
                  )}
                </div>

                {f2SpreadChartOption && cmpResult?.spread && (
                  <div style={{ flex: 1, minHeight: 0, background: '#FFFFFF', display: 'flex', flexDirection: 'column' }}>
                    <div
                      className="num-mono"
                      style={{
                        padding: '4px 12px',
                        background: '#F4F6F9',
                        borderBottom: '1px solid #CBD3DF',
                        fontSize: 12,
                        display: 'flex',
                        gap: 18,
                      }}
                    >
                      <span style={{ fontWeight: 700, color: '#162B4C' }}>{cmpResult.spread.name}</span>
                      <span>最新值: {fmtNum(cmpResult.spread.latest, 4)}</span>
                      <span>样本均值: {fmtNum(cmpResult.spread.mean, 4)}</span>
                      <span>标准差: {fmtNum(cmpResult.spread.std, 4)}</span>
                      <span>[-2SD, +2SD]: [{fmtNum(cmpResult.spread.lower_2sd, 4)}, {fmtNum(cmpResult.spread.upper_2sd, 4)}]</span>
                      <span style={{ color: '#1B5EA8', fontWeight: 600 }}>
                        当前历史分位数: {fmtNum(cmpResult.spread.percentile, 1)}%
                      </span>
                    </div>
                    <div style={{ flex: 1, minHeight: 0 }}>
                      <EChartBox option={f2SpreadChartOption} />
                    </div>
                  </div>
                )}
              </div>
            </div>
          )}

          {/* ==================== F3: 实证计量与论文数据导出 ==================== */}
          {activeTab === 'F3' && (
            <div style={{ display: 'flex', flexDirection: 'column', height: '100%', minHeight: 0 }}>
              <div className="panel-toolbar">
                <span style={{ fontWeight: 600, color: '#162B4C' }}>
                  样本区间: {cmpResult ? `${cmpResult.start_date} 至 ${cmpResult.end_date} (N = ${cmpResult.sample_count}, 频率 ${cmpResult.freq})` : '尚未计算'}
                </span>
                <label style={{ display: 'flex', alignItems: 'center', gap: 4, fontSize: 12, marginLeft: 12, cursor: 'pointer' }}>
                  <input
                    type="checkbox"
                    checked={incLogRet}
                    onChange={(e) => {
                      setIncLogRet(e.target.checked);
                      runComparison({ incRet: e.target.checked });
                    }}
                  />
                  同时生成对数收益率序列 ln(Pt/Pt-1)*100% 纳入统计与导出
                </label>

                <div style={{ marginLeft: 'auto', display: 'flex', gap: 6 }}>
                  <button className="btn-wind" onClick={() => runComparison()}>
                    刷新统计表
                  </button>
                  <button className="btn-wind primary" onClick={() => triggerExport('xlsx')}>
                    导出论文级 Excel (.xlsx 含数据+统计+溯源3张表)
                  </button>
                  <button className="btn-wind" onClick={() => triggerExport('csv', true)}>
                    导出 CSV (Excel防乱码 BOM)
                  </button>
                  <button className="btn-wind" onClick={() => triggerExport('csv', false)}>
                    导出纯 UTF-8 CSV (Stata/R/Python)
                  </button>
                </div>
              </div>

              <div style={{ flex: 1, minHeight: 0, overflowY: 'auto', padding: 10, display: 'flex', flexDirection: 'column', gap: 10 }}>
                {/* 表 1: 论文描述性统计与 ADF 单位根检验 */}
                <div>
                  <div style={{ fontWeight: 600, marginBottom: 5, color: '#162B4C' }}>
                    表 1: 变量描述性统计与 ADF 单位根平稳性检验 (AIC 自动滞后阶数)
                  </div>
                  <div
                    tabIndex={0}
                    role="region"
                    aria-label="变量描述性统计与ADF单位根平稳性检验表"
                    className="stat-table-region"
                  >
                    <table className="wind-table">
                      <thead>
                        <tr>
                          <th>变量名称</th>
                          <th style={{ textAlign: 'right' }}>样本量(N)</th>
                          <th style={{ textAlign: 'right' }}>均值(Mean)</th>
                          <th style={{ textAlign: 'right' }}>标准差(Std)</th>
                          <th style={{ textAlign: 'right' }}>最小值(Min)</th>
                          <th style={{ textAlign: 'right' }}>中位数(Median)</th>
                          <th style={{ textAlign: 'right' }}>最大值(Max)</th>
                          <th style={{ textAlign: 'right' }}>偏度(Skew)</th>
                          <th style={{ textAlign: 'right' }}>峰度(Kurt)</th>
                          <th style={{ textAlign: 'right' }}>JB统计量</th>
                          <th style={{ textAlign: 'right' }}>JB p值</th>
                          <th style={{ textAlign: 'right' }}>ADF统计量</th>
                          <th style={{ textAlign: 'right' }}>ADF p值</th>
                          <th>平稳性检验结论</th>
                        </tr>
                      </thead>
                      <tbody>
                        {(cmpResult?.summary_stats || []).map((row: any) => (
                          <tr key={row['变量名称']}>
                            <th>{row['变量名称']}</th>
                            <td className="ag-cell-num">{row['样本量(N)']}</td>
                            <td className="ag-cell-num">{fmtNum(row['均值(Mean)'], 4)}</td>
                            <td className="ag-cell-num">{fmtNum(row['标准差(Std)'], 4)}</td>
                            <td className="ag-cell-num">{fmtNum(row['最小值(Min)'], 4)}</td>
                            <td className="ag-cell-num">{fmtNum(row['中位数(Median)'], 4)}</td>
                            <td className="ag-cell-num">{fmtNum(row['最大值(Max)'], 4)}</td>
                            <td className="ag-cell-num">{fmtNum(row['偏度(Skew)'], 4)}</td>
                            <td className="ag-cell-num">{fmtNum(row['峰度(Kurt)'], 4)}</td>
                            <td className="ag-cell-num">{fmtNum(row['JB统计量'], 2)}</td>
                            <td className="ag-cell-num">{fmtNum(row['JB_p值'], 4)}</td>
                            <td className="ag-cell-num">{fmtNum(row['ADF统计量'], 4)}</td>
                            <td className="ag-cell-num">{fmtNum(row['ADF_p值'], 4)}</td>
                            <td style={{ fontWeight: String(row['ADF平稳性结论']).startsWith('平稳') ? 600 : 400 }}>
                              {row['ADF平稳性结论']}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>

                {/* 表 2A: 收益率 Pearson 相关系数矩阵 */}
                {cmpResult?.return_correlation?.length > 0 && (
                  <div>
                    <div style={{ fontWeight: 600, marginBottom: 5, color: '#162B4C' }}>
                      表 2A: 对数收益率 Pearson 相关系数矩阵（推荐用于论文，避免价格非平稳伪相关）
                    </div>
                    <div tabIndex={0} role="region" aria-label="收益率相关系数矩阵表" className="stat-table-region">
                      <table className="wind-table">
                        <thead>
                          <tr>
                            {Object.keys(cmpResult.return_correlation[0]).map((k) => (
                              <th key={k} style={{ textAlign: k === '变量' ? 'left' : 'right' }}>
                                {k}
                              </th>
                            ))}
                          </tr>
                        </thead>
                        <tbody>
                          {cmpResult.return_correlation.map((r: any, idx: number) => (
                            <tr key={idx}>
                              {Object.keys(r).map((k) =>
                                k === '变量' ? (
                                  <th key={k}>{r[k]}</th>
                                ) : (
                                  <td key={k} className="ag-cell-num">
                                    {fmtNum(r[k], 4)}
                                  </td>
                                )
                              )}
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                )}

                {/* 表 2B: 价格水平 Pearson 相关系数矩阵 */}
                {cmpResult?.correlation?.length > 0 && (
                  <div>
                    <div style={{ fontWeight: 600, marginBottom: 5, color: '#162B4C' }}>表 2B: 价格水平 Pearson 相关系数矩阵</div>
                    <div tabIndex={0} role="region" aria-label="相关系数矩阵表" className="stat-table-region">
                      <table className="wind-table">
                        <thead>
                          <tr>
                            {Object.keys(cmpResult.correlation[0]).map((k) => (
                              <th key={k} style={{ textAlign: k === '变量' ? 'left' : 'right' }}>
                                {k}
                              </th>
                            ))}
                          </tr>
                        </thead>
                        <tbody>
                          {cmpResult.correlation.map((r: any, idx: number) => (
                            <tr key={idx}>
                              {Object.keys(r).map((k) =>
                                k === '变量' ? (
                                  <th key={k}>{r[k]}</th>
                                ) : (
                                  <td key={k} className="ag-cell-num">
                                    {fmtNum(r[k], 4)}
                                  </td>
                                )
                              )}
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                )}

                {/* 表 3: 对齐后面板数据预览 AG Grid */}
                <div style={{ flex: 1, minHeight: 260, display: 'flex', flexDirection: 'column' }}>
                  <div style={{ fontWeight: 600, marginBottom: 5, color: '#162B4C' }}>
                    对齐后标准时间序列数据预览 (按日期倒序展示，可直接导出)
                  </div>
                  <div className="ag-theme-balham" style={{ flex: 1, minHeight: 240, border: '1px solid var(--wind-border)' }}>
                    <AgGridReact
                      rowData={cmpResult?.rows || []}
                      columnDefs={f3AlignedCols}
                      defaultColDef={{ sortable: true, resizable: true, filter: true }}
                      animateRows={false}
                    />
                  </div>
                </div>
              </div>
            </div>
          )}

          {/* ==================== F4: 本地数据资产与 SQL 工作台 ==================== */}
          {activeTab === 'F4' && (
            <div style={{ display: 'flex', flexDirection: 'column', height: '100%', minHeight: 0 }}>
              <div className="panel-toolbar">
                <div className="toolbar-group">
                  <button className={`btn-wind ${f4SubTab === 'assets' ? 'active' : ''}`} onClick={() => setF4SubTab('assets')}>
                    本地已入库数据资产 ({storedList.length})
                  </button>
                  <button className={`btn-wind ${f4SubTab === 'sql' ? 'active' : ''}`} onClick={() => setF4SubTab('sql')}>
                    DuckDB SQL 分析工作台
                  </button>
                  <button className={`btn-wind ${f4SubTab === 'logs' ? 'active' : ''}`} onClick={() => setF4SubTab('logs')}>
                    数据拉取审计日志
                  </button>
                </div>

                <div style={{ marginLeft: 'auto', display: 'flex', gap: 6 }}>
                  <button
                    className="btn-wind"
                    onClick={async () => {
                      showNotice('正在从交易所列表同步沪深京全市场 5500+ 只 A 股代码索引...');
                      const r = await fetch('/api/directory/sync', { method: 'POST' }).then((x) => x.json());
                      showNotice(`证券字典同步完成: 共索引 ${r.directory_rows} 个品种 (含 ${r.a_shares_synced} 只 A 股)`);
                      refreshSidebarAndStatus();
                    }}
                  >
                    同步全市场A股代码字典 ({statusInfo?.a_share_directory_count || 0})
                  </button>
                  <button
                    className="btn-wind primary"
                    onClick={async () => {
                      showNotice('正在批量增量更新本地所有已存数据集至最新交易日...');
                      const r = await fetch('/api/update-all', { method: 'POST' }).then((x) => x.json());
                      showNotice(`全库增量更新完成，共同步 ${r.updated_count} 个数据集`);
                      refreshSidebarAndStatus();
                    }}
                  >
                    一键增量更新全部已存数据
                  </button>
                </div>
              </div>

              {f4SubTab === 'assets' && (
                <div style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column' }}>
                  {healthReport && (
                    <div
                      className="num-mono"
                      style={{
                        padding: '8px 12px',
                        background: '#F8FAFC',
                        borderBottom: '1px solid #CBD3DF',
                        fontSize: 12,
                        display: 'flex',
                        justifyContent: 'space-between',
                        alignItems: 'center',
                      }}
                    >
                      <span>
                        [数据体检报告] {healthReport.dataset_id} ({healthReport.name}) | 行数: {healthReport.row_count} | 区间:{' '}
                        {healthReport.start_date}~{healthReport.end_date} | 重复日期: {healthReport.duplicate_dates} | 收盘缺失:{' '}
                        {healthReport.close_missing_count ?? healthReport.value_missing_count ?? 0} | 结算缺失:{' '}
                        {healthReport.settle_missing_count ?? '--'} | 单日超9.5%跳空天数:{' '}
                        {healthReport.large_jump_days_gt_9_5pct ?? '--'}
                      </span>
                      <button className="mini-add-btn" onClick={() => setHealthReport(null)}>
                        关闭报告
                      </button>
                    </div>
                  )}
                  <div className="ag-theme-balham" style={{ flex: 1, minHeight: 0 }}>
                    <AgGridReact
                      rowData={storedList}
                      columnDefs={f4AssetCols}
                      defaultColDef={{ sortable: true, resizable: true, filter: true }}
                      animateRows={false}
                    />
                  </div>
                </div>
              )}

              {f4SubTab === 'sql' && (
                <div style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column', padding: 10, gap: 8 }}>
                  <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
                    <span className="toolbar-label" style={{ fontWeight: 600 }}>
                      预置分析 SQL 模板:
                    </span>
                    {SQL_TEMPLATES.map((t) => (
                      <button key={t.label} className="btn-wind" onClick={() => setSqlText(t.sql)}>
                        {t.label}
                      </button>
                    ))}
                    <button
                      className="btn-wind primary"
                      style={{ marginLeft: 'auto' }}
                      onClick={async () => {
                        try {
                          const res = await fetch('/api/sql', {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({ sql: sqlText, limit: 1000 }),
                          });
                          const d = await res.json();
                          if (!res.ok) throw new Error(d.detail || 'SQL 执行失败');
                          setSqlResult(d);
                        } catch (e: any) {
                          showNotice(e.message, true);
                        }
                      }}
                    >
                      执行只读 SQL 查询
                    </button>
                  </div>

                  <textarea
                    className="num-mono"
                    value={sqlText}
                    onChange={(e) => setSqlText(e.target.value)}
                    style={{
                      width: '100%',
                      height: 125,
                      padding: 8,
                      fontSize: 12,
                      border: '1px solid var(--wind-border)',
                      background: '#FFFFFF',
                      outline: 'none',
                      resize: 'vertical',
                    }}
                  />

                  <div className="ag-theme-balham" style={{ flex: 1, minHeight: 0, border: '1px solid var(--wind-border)' }}>
                    <AgGridReact
                      rowData={sqlResult?.rows || []}
                      columnDefs={(sqlResult?.columns || []).map((c) => ({
                        field: c,
                        headerName: c,
                        minWidth: 120,
                        flex: 1,
                      }))}
                      defaultColDef={{ sortable: true, resizable: true, filter: true }}
                      animateRows={false}
                    />
                  </div>
                </div>
              )}

              {f4SubTab === 'logs' && (
                <div className="ag-theme-balham" style={{ flex: 1, minHeight: 0 }}>
                  <AgGridReact
                    rowData={fetchLogs}
                    columnDefs={[
                      { field: 'log_id', headerName: 'ID', width: 70 },
                      { field: 'dataset_id', headerName: '数据集ID', width: 160 },
                      { field: 'fetched_at', headerName: '拉取时间', width: 170 },
                      { field: 'mode', headerName: '模式', width: 100 },
                      { field: 'rows_upserted', headerName: '写入条数', width: 100, cellClass: 'ag-cell-num' },
                      { field: 'date_min', headerName: '起始日', width: 110 },
                      { field: 'date_max', headerName: '截止日', width: 110 },
                      { field: 'status', headerName: '状态', width: 90 },
                      { field: 'message', headerName: '详细记录', flex: 1 },
                    ]}
                    defaultColDef={{ sortable: true, resizable: true }}
                    animateRows={false}
                  />
                </div>
              )}
            </div>
          )}
        </main>
      </div>
    </div>
  );
};
