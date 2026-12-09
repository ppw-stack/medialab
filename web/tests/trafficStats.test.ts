/**
 * 流量趋势数据转换与格式化单元测试（`web/src/utils/trafficStats.ts` & `format.ts`）。
 */
import { deepEqual, equal } from 'node:assert/strict';
import { describe, it } from 'node:test';
import type { DailyTrafficStatsResponse } from '../src/types.ts';
import { formatSignedBytes } from '../src/utils/format.ts';
import {
  buildDailyDetailRows,
  buildTrafficChartSeries,
  escapeHtml,
  formatShortDate,
} from '../src/utils/trafficStats.ts';

const SAMPLE_STATS: DailyTrafficStatsResponse = {
  days: 3,
  start_date: '2026-12-07',
  end_date: '2026-12-09',
  dates: ['2026-12-07', '2026-12-08', '2026-12-09'],
  summary: {
    total_upload_delta: 600,
    total_download_delta: 150,
    today_upload_delta: 300,
    today_download_delta: 50,
    total_upload: 3000,
    total_download: 700,
    site_count: 2,
  },
  sites: [
    {
      site_id: 1,
      site_name: 'hdwing',
      period_upload_delta: 400,
      period_download_delta: 100,
      latest_upload: 2000,
      latest_download: 500,
      latest_seeding_count: 20,
      points: [
        {
          date: '2026-12-07',
          upload_delta: 0,
          download_delta: 0,
          upload_total: null,
          download_total: null,
          seeding_count: null,
          has_data: false,
        },
        {
          date: '2026-12-08',
          upload_delta: 200,
          download_delta: 60,
          upload_total: 1800,
          download_total: 460,
          seeding_count: 19,
          has_data: true,
        },
        {
          date: '2026-12-09',
          upload_delta: 200,
          download_delta: 40,
          upload_total: 2000,
          download_total: 500,
          seeding_count: 20,
          has_data: true,
        },
      ],
    },
    {
      site_id: 2,
      site_name: 'mteam',
      period_upload_delta: 200,
      period_download_delta: 50,
      latest_upload: 1000,
      latest_download: 200,
      latest_seeding_count: 10,
      points: [
        {
          date: '2026-12-07',
          upload_delta: 0,
          download_delta: 0,
          upload_total: null,
          download_total: null,
          seeding_count: null,
          has_data: false,
        },
        {
          date: '2026-12-08',
          upload_delta: 100,
          download_delta: 40,
          upload_total: 900,
          download_total: 190,
          seeding_count: 9,
          has_data: true,
        },
        {
          date: '2026-12-09',
          upload_delta: 100,
          download_delta: 10,
          upload_total: 1000,
          download_total: 200,
          seeding_count: 10,
          has_data: true,
        },
      ],
    },
  ],
};

void describe('buildTrafficChartSeries', () => {
  void it('汇总 + 增量模式按日累加所有站点的上传与下载增量', () => {
    const series = buildTrafficChartSeries(SAMPLE_STATS, {
      mode: 'delta',
      scope: 'aggregate',
      metric: 'upload',
    });
    equal(series.length, 2);
    const [first, second] = series;
    if (!first || !second) throw new Error('expected 2 series');
    equal(first.name, '上传增量');
    deepEqual(first.data, [0, 300, 300]);
    equal(second.name, '下载增量');
    deepEqual(second.data, [0, 100, 50]);
  });

  void it('汇总 + 累计模式在全站无数据日输出 null 以断开折线', () => {
    const series = buildTrafficChartSeries(SAMPLE_STATS, {
      mode: 'total',
      scope: 'aggregate',
      metric: 'upload',
    });
    const [first, second] = series;
    if (!first || !second) throw new Error('expected 2 series');
    equal(first.name, '累计上传');
    deepEqual(first.data, [null, 2700, 3000]);
    equal(second.name, '累计下载');
    deepEqual(second.data, [null, 650, 700]);
  });

  void it('汇总 + 累计模式在某站缺行日输出 null，避免伪造累计下跌', () => {
    const hdwing = SAMPLE_STATS.sites[0];
    const mteam = SAMPLE_STATS.sites[1];
    if (!hdwing || !mteam) throw new Error('expected 2 sites');
    const stats: DailyTrafficStatsResponse = {
      ...SAMPLE_STATS,
      days: 2,
      dates: ['2026-12-08', '2026-12-09'],
      sites: [
        { ...hdwing, points: hdwing.points.slice(1) },
        {
          ...mteam,
          points: [
            {
              date: '2026-12-08',
              upload_delta: 0,
              download_delta: 0,
              upload_total: null,
              download_total: null,
              seeding_count: null,
              has_data: false,
            },
            ...mteam.points.slice(2),
          ],
        },
      ],
    };
    const series = buildTrafficChartSeries(stats, {
      mode: 'total',
      scope: 'aggregate',
      metric: 'upload',
    });
    const [first] = series;
    if (!first) throw new Error('expected series');
    // 12-08 只有 hdwing 有数，mteam 缺行 → 汇总累计断开；12-09 两站齐全。
    deepEqual(first.data, [null, 3000]);
  });

  void it('分站对比模式按所选指标拆分站点序列', () => {
    const series = buildTrafficChartSeries(SAMPLE_STATS, {
      mode: 'delta',
      scope: 'by_site',
      metric: 'download',
    });
    equal(series.length, 2);
    const [first, second] = series;
    if (!first || !second) throw new Error('expected 2 series');
    equal(first.name, 'hdwing');
    deepEqual(first.data, [0, 60, 40]);
    equal(second.name, 'mteam');
    deepEqual(second.data, [0, 40, 10]);
  });
});

void describe('buildDailyDetailRows', () => {
  void it('过滤无数据日并按日期倒序、站点 ID 升序排列', () => {
    const rows = buildDailyDetailRows(SAMPLE_STATS);
    equal(rows.length, 4);
    deepEqual(
      rows.map((r) => `${r.date}:${r.siteName}`),
      ['2026-12-09:hdwing', '2026-12-09:mteam', '2026-12-08:hdwing', '2026-12-08:mteam'],
    );
    const [firstRow] = rows;
    if (!firstRow) throw new Error('expected first row');
    equal(firstRow.netDelta, 160);
  });
});

void describe('formatting helpers', () => {
  void it('formatSignedBytes 正确处理正数、负数与零', () => {
    equal(formatSignedBytes(0), '0 B');
    equal(formatSignedBytes(1024), '+1.00 KB');
    equal(formatSignedBytes(-2048), '-2.00 KB');
  });

  void it('escapeHtml 转义 HTML 敏感字符，防止 tooltip XSS', () => {
    equal(escapeHtml('<img src=x onerror=alert(1)>'), '&lt;img src=x onerror=alert(1)&gt;');
    equal(escapeHtml(`a&b"c'd`), 'a&amp;b&quot;c&#39;d');
  });

  void it('formatShortDate 截取月日部分', () => {
    equal(formatShortDate('2026-12-09'), '12-09');
    equal(formatShortDate('12-09'), '12-09');
  });
});
