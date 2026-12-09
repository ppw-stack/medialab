import type {
  ChartSeriesItem,
  DailyDetailRow,
  DailyTrafficStatsResponse,
  SiteDailyTrafficSeries,
} from '../types';

export type TrafficMode = 'delta' | 'total';
export type TrafficMetric = 'upload' | 'download';
export type TrafficScope = 'aggregate' | 'by_site';
export type TrafficChartType = 'line' | 'bar';

/** 与 tokens.css 协调的图表色板（暖色调编辑风，便于多站区分）。 */
export const TRAFFIC_PALETTE: readonly string[] = [
  '#16a34a', // status-green
  '#3b82f6', // icon-blue
  '#f25c54', // accent-red
  '#7c5cff', // icon-violet
  '#d97706', // status-amber
  '#06b6d4', // icon-cyan
  '#ec4899', // icon-pink
  '#d4a017', // icon-gold
];

export const UPLOAD_COLOR = '#16a34a';
export const DOWNLOAD_COLOR = '#3b82f6';

const HTML_ESCAPES: Record<string, string> = {
  '&': '&amp;',
  '<': '&lt;',
  '>': '&gt;',
  '"': '&quot;',
  "'": '&#39;',
};

/**
 * HTML 转义：ECharts 的 HTML tooltip 会以 innerHTML 渲染，站点名等用户可
 * 编辑文本必须转义后再拼接，避免存储型 XSS。
 */
export function escapeHtml(value: string): string {
  return value.replace(/[&<>"']/g, (ch) => HTML_ESCAPES[ch] ?? ch);
}

/**
 * 构建图表序列：
 * - `aggregate`（汇总模式）：展示「上传量」与「下载量」两条对比序列（支持全站或单站）
 * - `by_site`（分站对比模式）：按所选指标（上传或下载）为每个站点生成一条序列
 *
 * 累计模式（`total`）下，某日只要有站点缺行，汇总序列该日即为 `null`
 * （断开折线），避免用部分站点的累计值伪造出「累计量下跌」。
 */
export function buildTrafficChartSeries(
  stats: DailyTrafficStatsResponse,
  opts: {
    mode: TrafficMode;
    scope: TrafficScope;
    metric: TrafficMetric;
  },
): ChartSeriesItem[] {
  const { dates, sites } = stats;
  if (dates.length === 0 || sites.length === 0) {
    return [];
  }

  if (opts.scope === 'aggregate') {
    const uploadData: (number | null)[] = [];
    const downloadData: (number | null)[] = [];

    for (let i = 0; i < dates.length; i += 1) {
      let uSum = 0;
      let dSum = 0;
      let anyData = false;
      let anyMissing = false;
      for (const site of sites) {
        const pt = site.points[i];
        if (!pt?.has_data) {
          anyMissing = true;
          continue;
        }
        anyData = true;
        if (opts.mode === 'delta') {
          uSum += pt.upload_delta;
          dSum += pt.download_delta;
        } else {
          uSum += pt.upload_total ?? 0;
          dSum += pt.download_total ?? 0;
        }
      }
      // 累计模式：任何一站缺行都会让汇总累计量凭空下跌再跳回。该日整体
      // 输出 null 断开折线，而不是把缺行站点静默跳过。
      if (opts.mode === 'total' && (anyMissing || !anyData)) {
        uploadData.push(null);
        downloadData.push(null);
      } else {
        uploadData.push(uSum);
        downloadData.push(dSum);
      }
    }

    return [
      {
        name: opts.mode === 'delta' ? '上传增量' : '累计上传',
        color: UPLOAD_COLOR,
        data: uploadData,
      },
      {
        name: opts.mode === 'delta' ? '下载增量' : '累计下载',
        color: DOWNLOAD_COLOR,
        data: downloadData,
      },
    ];
  }

  return sites.map((site: SiteDailyTrafficSeries, idx: number) => {
    const color = TRAFFIC_PALETTE[idx % TRAFFIC_PALETTE.length] ?? UPLOAD_COLOR;
    const data = site.points.map((pt) => {
      if (opts.mode === 'delta') {
        if (!pt.has_data) return 0;
        return opts.metric === 'upload' ? pt.upload_delta : pt.download_delta;
      }
      if (!pt.has_data) return null;
      return opts.metric === 'upload' ? pt.upload_total : pt.download_total;
    });
    return {
      name: site.site_name,
      color,
      data,
    };
  });
}

/** 将各站每日数据点扁平化为明细表行（仅保留有采集记录的日期，最新日期在最上方）。 */
export function buildDailyDetailRows(stats: DailyTrafficStatsResponse): DailyDetailRow[] {
  const rows: DailyDetailRow[] = [];
  for (const site of stats.sites) {
    for (const pt of site.points) {
      if (!pt.has_data) continue;
      rows.push({
        key: `${pt.date}:${String(site.site_id)}`,
        date: pt.date,
        siteId: site.site_id,
        siteName: site.site_name,
        uploadDelta: pt.upload_delta,
        downloadDelta: pt.download_delta,
        netDelta: pt.upload_delta - pt.download_delta,
        uploadTotal: pt.upload_total,
        downloadTotal: pt.download_total,
        seedingCount: pt.seeding_count,
      });
    }
  }
  rows.sort((a, b) => {
    const dateCmp = b.date.localeCompare(a.date);
    if (dateCmp !== 0) return dateCmp;
    return a.siteId - b.siteId;
  });
  return rows;
}

/** 格式化 X 轴短日期（YYYY-MM-DD -> MM-DD）。 */
export function formatShortDate(dateStr: string): string {
  return dateStr.length >= 10 ? dateStr.slice(5, 10) : dateStr;
}
