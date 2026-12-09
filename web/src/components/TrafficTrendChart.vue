<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue';
import * as echarts from 'echarts/core';
import { BarChart, LineChart, type BarSeriesOption, type LineSeriesOption } from 'echarts/charts';
import {
  GridComponent,
  LegendComponent,
  TooltipComponent,
  type GridComponentOption,
  type LegendComponentOption,
  type TooltipComponentOption,
} from 'echarts/components';
import { CanvasRenderer } from 'echarts/renderers';
import { formatBytes } from '../utils/format';
import { escapeHtml, formatShortDate, type TrafficChartType } from '../utils/trafficStats';
import type { ChartSeriesItem } from '../types';

echarts.use([
  BarChart,
  LineChart,
  GridComponent,
  LegendComponent,
  TooltipComponent,
  CanvasRenderer,
]);

type ChartOption = echarts.ComposeOption<
  | BarSeriesOption
  | LineSeriesOption
  | GridComponentOption
  | LegendComponentOption
  | TooltipComponentOption
>;

const props = withDefaults(
  defineProps<{
    dates: readonly string[];
    series: readonly ChartSeriesItem[];
    chartType?: TrafficChartType;
    height?: number;
  }>(),
  {
    chartType: 'line',
    height: 360,
  },
);

const containerRef = ref<HTMLDivElement | null>(null);
let chartInstance: echarts.ECharts | null = null;
let resizeObserver: ResizeObserver | null = null;

function formatTooltipContent(params: unknown): string {
  const list = Array.isArray(params) ? params : [params];
  if (list.length === 0) return '';

  const first = list[0] as Record<string, unknown> | undefined;
  const rawDate = typeof first?.axisValue === 'string' ? first.axisValue : '';
  const lines: string[] = [
    `<div style="font-weight:600;margin-bottom:6px;color:#1a1815">${escapeHtml(rawDate)}</div>`,
  ];

  for (const raw of list) {
    if (typeof raw !== 'object' || raw === null) continue;
    const item = raw as Record<string, unknown>;
    const marker = typeof item.marker === 'string' ? item.marker : '';
    const name = typeof item.seriesName === 'string' ? item.seriesName : '';
    const val = item.value;
    const formatted = typeof val === 'number' && Number.isFinite(val) ? formatBytes(val) : '无数据';
    lines.push(
      `<div style="display:flex;align-items:center;justify-content:space-between;gap:16px;line-height:1.7">` +
        `<span>${marker}${escapeHtml(name)}</span>` +
        `<span style="font-family:var(--font-mono);font-weight:600">${escapeHtml(formatted)}</span>` +
        `</div>`,
    );
  }
  return lines.join('');
}

function buildOption(): ChartOption {
  const seriesOptions: (LineSeriesOption | BarSeriesOption)[] = props.series.map((s) => {
    if (props.chartType === 'bar') {
      return {
        name: s.name,
        type: 'bar',
        data: [...s.data],
        barMaxWidth: 26,
        itemStyle: {
          color: s.color,
          borderRadius: [4, 4, 0, 0],
        },
        emphasis: {
          focus: 'series',
        },
      };
    }
    return {
      name: s.name,
      type: 'line',
      smooth: 0.25,
      connectNulls: false,
      showSymbol: props.dates.length <= 14,
      symbolSize: 6,
      data: [...s.data],
      lineStyle: {
        width: 2.2,
        color: s.color,
      },
      itemStyle: {
        color: s.color,
      },
      ...(props.series.length <= 2
        ? {
            areaStyle: {
              color: s.color,
              opacity: 0.08,
            },
          }
        : {}),
      emphasis: {
        focus: 'series',
      },
    };
  });

  return {
    animationDuration: 300,
    tooltip: {
      trigger: 'axis',
      backgroundColor: '#ffffff',
      borderColor: '#e8e3da',
      borderWidth: 1,
      padding: [10, 14],
      textStyle: {
        color: '#1a1815',
        fontSize: 12,
      },
      axisPointer: {
        type: props.chartType === 'bar' ? 'shadow' : 'line',
        lineStyle: {
          color: '#d4ccbe',
          type: 'dashed',
        },
      },
      formatter: (params: unknown) => formatTooltipContent(params),
    },
    legend: {
      top: 0,
      left: 0,
      type: 'scroll',
      icon: 'roundRect',
      itemWidth: 12,
      itemHeight: 8,
      itemGap: 16,
      textStyle: {
        color: '#6b655a',
        fontSize: 12,
      },
    },
    grid: {
      top: 40,
      left: 12,
      right: 16,
      bottom: 8,
      containLabel: true,
    },
    xAxis: {
      type: 'category',
      data: [...props.dates],
      boundaryGap: props.chartType === 'bar',
      axisLine: {
        lineStyle: { color: '#e8e3da' },
      },
      axisTick: {
        show: false,
      },
      axisLabel: {
        color: '#6b655a',
        fontSize: 11,
        formatter: (value: string) => formatShortDate(value),
      },
    },
    yAxis: {
      type: 'value',
      splitNumber: 5,
      axisLine: { show: false },
      axisTick: { show: false },
      splitLine: {
        lineStyle: {
          color: '#f0ece4',
          type: 'dashed',
        },
      },
      axisLabel: {
        color: '#6b655a',
        fontSize: 11,
        formatter: (value: number) => formatBytes(value, { decimals: 1, integerBytes: true }),
      },
    },
    series: seriesOptions,
  };
}

function renderChart() {
  if (!containerRef.value) return;
  chartInstance ??= echarts.init(containerRef.value, undefined, { renderer: 'canvas' });
  chartInstance.setOption(buildOption(), { notMerge: true });
}

onMounted(() => {
  renderChart();
  if (containerRef.value && typeof ResizeObserver !== 'undefined') {
    resizeObserver = new ResizeObserver(() => {
      chartInstance?.resize();
    });
    resizeObserver.observe(containerRef.value);
  }
});

watch(
  () => [props.dates, props.series, props.chartType],
  () => {
    renderChart();
  },
  { deep: true },
);

onBeforeUnmount(() => {
  resizeObserver?.disconnect();
  resizeObserver = null;
  chartInstance?.dispose();
  chartInstance = null;
});
</script>

<template>
  <div
    ref="containerRef"
    class="traffic-chart"
    :style="{ height: `${String(height)}px` }"
    role="img"
    aria-label="站点上传与下载量趋势图"
  />
</template>

<style scoped>
.traffic-chart {
  width: 100%;
  min-width: 0;
}
</style>
