import React, { useEffect, useRef } from 'react';
import { init, dispose, registerIndicator, Chart, LineType, PolygonType } from 'klinecharts';

// 注册期货专属指标：结算价 (SETTLE) 与 持仓量 (OI)
let customIndicatorsRegistered = false;
function ensureCustomIndicators() {
  if (customIndicatorsRegistered) return;
  customIndicatorsRegistered = true;

  registerIndicator({
    name: 'OI',
    shortName: 'OI (持仓量)',
    precision: 0,
    shouldFormatBigNumber: true,
    figures: [{ key: 'oi', title: '持仓量: ', type: 'line' }],
    calc: (dataList) => dataList.map((d: any) => ({ oi: d.open_interest ?? null })),
  });

  registerIndicator({
    name: 'SETTLE_LINE',
    shortName: '结算价',
    precision: 2,
    shouldOhlc: false,
    figures: [{ key: 'settle', title: '结算价: ', type: 'line' }],
    calc: (dataList) => dataList.map((d: any) => ({ settle: d.settle ?? null })),
  });
}

export interface KlineCanvasProps {
  bars: any[];
  mainIndicator: 'MA' | 'BOLL' | 'SETTLE_LINE' | 'NONE';
  subIndicator: 'OI' | 'MACD' | 'KDJ' | 'RSI';
}

export const KlineCanvas: React.FC<KlineCanvasProps> = ({
  bars,
  mainIndicator,
  subIndicator,
}) => {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<Chart | null>(null);
  const subPaneIdRef = useRef<string | null>(null);

  useEffect(() => {
    ensureCustomIndicators();
    if (!containerRef.current) return;

    const chart = init(containerRef.current, {
      styles: {
        grid: {
          show: true,
          horizontal: { show: true, size: 1, color: '#EAEFF5', style: LineType.Solid, dashedValue: [2, 2] },
          vertical: { show: true, size: 1, color: '#EAEFF5', style: LineType.Solid, dashedValue: [2, 2] },
        },
        candle: {
          bar: {
            upColor: '#C92A2A',
            downColor: '#087F5B',
            noChangeColor: '#6B7280',
            upBorderColor: '#C92A2A',
            downBorderColor: '#087F5B',
            noChangeBorderColor: '#6B7280',
            upWickColor: '#C92A2A',
            downWickColor: '#087F5B',
            noChangeWickColor: '#6B7280',
          },
          priceMark: {
            last: {
              show: true,
              upColor: '#C92A2A',
              downColor: '#087F5B',
              noChangeColor: '#6B7280',
              line: { show: true, style: LineType.Dashed, dashedValue: [4, 4], size: 1 },
            },
          },
          tooltip: {
            text: { size: 11, color: '#1F2937', family: 'Menlo, Monaco, monospace' },
          },
        },
        indicator: {
          bars: [
            {
              style: PolygonType.Fill,
              borderStyle: LineType.Solid,
              borderSize: 1,
              borderDashedValue: [2, 2],
              upColor: 'rgba(201, 42, 42, 0.72)',
              downColor: 'rgba(8, 127, 91, 0.72)',
              noChangeColor: '#9CA3AF',
            },
          ],
          lines: [
            { style: LineType.Solid, smooth: false, size: 1.3, dashedValue: [2, 2], color: '#1B5EA8' },
            { style: LineType.Solid, smooth: false, size: 1.3, dashedValue: [2, 2], color: '#D97706' },
            { style: LineType.Solid, smooth: false, size: 1.3, dashedValue: [2, 2], color: '#7C3AED' },
            { style: LineType.Solid, smooth: false, size: 1.3, dashedValue: [2, 2], color: '#087F5B' },
          ],
        },
        xAxis: {
          axisLine: { show: true, color: '#CBD3DF', size: 1 },
          tickText: { show: true, color: '#4B5563', size: 11, family: 'Menlo, monospace' },
        },
        yAxis: {
          axisLine: { show: true, color: '#CBD3DF', size: 1 },
          tickText: { show: true, color: '#4B5563', size: 11, family: 'Menlo, monospace' },
        },
        separator: {
          size: 1,
          color: '#CBD3DF',
          fill: true,
        },
        crosshair: {
          show: true,
          horizontal: {
            show: true,
            line: { show: true, style: LineType.Dashed, dashedValue: [3, 3], size: 1, color: '#475569' },
            text: { backgroundColor: '#162B4C', color: '#FFFFFF', size: 11, borderRadius: 1 },
          },
          vertical: {
            show: true,
            line: { show: true, style: LineType.Dashed, dashedValue: [3, 3], size: 1, color: '#475569' },
            text: { backgroundColor: '#162B4C', color: '#FFFFFF', size: 11, borderRadius: 1 },
          },
        },
      } as any,
    });

    if (chart) {
      chartRef.current = chart;
      chart.createIndicator('MA', false, { id: 'candle_pane' });
      chart.createIndicator('VOL', false, { height: 76 });
      const subId = chart.createIndicator(subIndicator, false, { height: 86 });
      subPaneIdRef.current = subId ?? null;
    }

    const ro = new ResizeObserver(() => {
      chartRef.current?.resize();
    });
    ro.observe(containerRef.current);

    return () => {
      ro.disconnect();
      if (containerRef.current) {
        dispose(containerRef.current);
      }
      chartRef.current = null;
    };
  }, []);

  // 更新行情数据
  useEffect(() => {
    if (!chartRef.current) return;
    const validBars = (bars || []).filter((b) => b.timestamp && b.close != null);
    chartRef.current.applyNewData(validBars);
  }, [bars]);

  // 切换主图叠加指标
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    chart.removeIndicator('candle_pane');
    if (mainIndicator !== 'NONE') {
      chart.createIndicator(mainIndicator, false, { id: 'candle_pane' });
    }
  }, [mainIndicator]);

  // 切换第二副图指标
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    if (subPaneIdRef.current) {
      chart.removeIndicator(subPaneIdRef.current);
    }
    const newId = chart.createIndicator(subIndicator, false, { height: 86 });
    subPaneIdRef.current = newId ?? null;
  }, [subIndicator]);

  return <div ref={containerRef} style={{ width: '100%', height: '100%' }} />;
};
