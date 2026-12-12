/**
 * 总览工作台的派生指标与请求结果归一（纯函数，可在 Node 单测环境运行）。
 *
 * 抽出来的原因：这些值决定首页 KPI、阶段状态与失败提示，但都藏在 Vue
 * 组件里，无法在不挂载组件的情况下回归。「数据未加载」与「值为 0」的
 * 区分、`allSettled` 下标与接口名的对齐尤其容易改坏，所以用显式的
 * null/0 语义 + 单测钉住。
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

/** 触发 STRM 扫描所需的存储源字段（结构化子集，便于单测构造）。 */
export interface ScanTargetLike {
  name: string;
  enabled: boolean;
  media_cid: string | null;
  output_dir: string | null;
}

/**
 * 可扫描的存储源：启用，且媒体库目录与本地目录都已配置。
 *
 * 缺任一项的源触发扫描只会拿到后端报错，所以在发起前就过滤掉。
 */
export function selectScanTargets<T extends ScanTargetLike>(drivers: readonly T[]): T[] {
  return drivers.filter((d) => d.enabled && Boolean(d.media_cid) && Boolean(d.output_dir));
}

/**
 * 把 `Promise.allSettled` 的 rejected 下标翻译成接口名。
 *
 * 下标映射一旦错位，横幅会指名错误的接口，比不报还糟；标签缺失时
 * 退回「接口 N」（1 基）而不是 `undefined`。
 */
export function failedRequestLabels(
  results: readonly PromiseSettledResult<unknown>[],
  labels: readonly string[],
): string[] {
  return results.flatMap((r, i) =>
    r.status === 'rejected' ? [labels[i] ?? `接口 ${String(i + 1)}`] : [],
  );
}

/**
 * 是否为「该存储源已有扫描在跑」（HTTP 409）。
 *
 * 按状态码鸭子判定而不是 `instanceof ApiError`：utils 保持与 `api.ts`
 * 解耦，才能在 Node 单测里直接跑；`ApiError` 一定带数字 `status`。
 */
export function isAlreadyScanning(reason: unknown): boolean {
  if (typeof reason !== 'object' || reason === null || !('status' in reason)) return false;
  return (reason as { status?: unknown }).status === 409;
}

/** 一个存储源的扫描触发失败：展示名 + 原始错误（由调用方交给 `errMsg` 翻译）。 */
export interface ScanFailure {
  name: string;
  reason: unknown;
}

/**
 * 逐个存储源的扫描触发失败。
 *
 * 409 表示该源已有扫描在跑，视为已在工作，不计入失败；其余失败按
 * 存储源名收集，便于一次性提示用户「哪个源没触发起来」。
 */
export function collectScanFailures(
  targets: readonly { name: string }[],
  results: readonly PromiseSettledResult<unknown>[],
): ScanFailure[] {
  const failures: ScanFailure[] = [];
  results.forEach((r, i) => {
    if (r.status === 'fulfilled') return;
    if (isAlreadyScanning(r.reason)) return;
    failures.push({
      name: targets[i]?.name ?? `存储源 #${String(i + 1)}`,
      reason: r.reason,
    });
  });
  return failures;
}
