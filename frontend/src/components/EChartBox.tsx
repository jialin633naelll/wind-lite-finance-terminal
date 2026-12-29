import React, { useEffect, useRef } from 'react';
import * as echarts from 'echarts';

export interface EChartBoxProps {
  option: Record<string, any>;
  height?: string | number;
}

export const EChartBox: React.FC<EChartBoxProps> = ({ option, height = '100%' }) => {
  const domRef = useRef<HTMLDivElement | null>(null);
  const instRef = useRef<echarts.ECharts | null>(null);

  useEffect(() => {
    if (!domRef.current) return;
    const inst = echarts.init(domRef.current);
    instRef.current = inst;

    const ro = new ResizeObserver(() => {
      inst.resize();
    });
    ro.observe(domRef.current);

    return () => {
      ro.disconnect();
      inst.dispose();
      instRef.current = null;
    };
  }, []);

  useEffect(() => {
    if (!instRef.current || !option) return;
    instRef.current.setOption(option, { notMerge: true });
  }, [option]);

  return <div ref={domRef} style={{ width: '100%', height }} />;
};
