/**
 * 总览工作台的派生指标（纯函数，可在 Node 单测环境运行）。
 *
 * 抽出来的原因：这些值决定首页 KPI 与阶段状态，但都藏在 Vue `computed`
 * 里，无法在不挂载组件的情况下回归。「数据未加载」与「值为 0」的区分
 * 尤其容易改坏，所以用显式的 null/0 语义 + 单测钉住。
 */

import type { DailyTrafficSummary, HealthReport } from '../types';

/**
 * 近 7 日净上传字节（上传增量 - 下载增量）。
 *
 * 无流量数据时返回 `null`：页面据此渲染「—」。返回 0 会把「没取到数据」
 * 画成「净上传为 0」，正是总览页最容易误报的地方。
 */
export function netUploadBytes7d(summary: DailyTrafficSummary | null | undefined): number | null {
  if (!summary) return null;
  return summary.total_upload_delta - summary.total_download_delta;
}

/**
 * 免费种在途水位百分比（0–100，四舍五入并封顶）。
 *
 * `active` 为 null（后端还没观测到）或上限 `max <= 0`（未配置）时返回 0，
 * 避免除零得到 `Infinity` / `NaN` 宽度；实际在途超过上限按 100% 显示。
 */
export function watermarkPercent(active: number | null | undefined, max: number): number {
  if (active === null || active === undefined || max <= 0) return 0;
  return Math.min(100, Math.round((active / max) * 100));
}

/**
 * 媒体库健康问题总数（断链 + 文件缺失 + 孤儿 + 签名失效）。
 *
 * 报告未加载时返回 0；「未检查」由调用方用 `report === null` 区分，
 * 不要把两者混成一个状态。
 */
export function healthIssueTotal(report: HealthReport | null | undefined): number {
  if (!report) return 0;
  return (
    report.stale_count +
    report.missing_files_count +
    report.orphan_files_count +
    report.invalid_signature_count
  );
}
