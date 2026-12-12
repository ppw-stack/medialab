/**
 * 收敛导航与合并视图 Tab 辅助函数（纯函数，可在 Node 单测环境运行）。
 *
 * 约定：
 * - 所有主导航路径绝不使用 `/dav`（后端 WebDAV 服务端挂载点）。
 * - 合并 Hub 页的 `?tab=` 查询参数统一经 `resolveHubTab` 归一，非法值安全回退默认 Tab。
 */

export const NAV_BREADCRUMB_MAP: Record<string, { group: string | null; label: string }> = {
  '/': { group: null, label: '总览工作台' },
  '/sites': { group: 'PT 养号', label: '站点与趋势' },
  '/downloads': { group: 'PT 养号', label: '免费种与下载' },
  '/cross-seed': { group: 'PT 养号', label: '辅种与空间' },
  '/scrape': { group: '入库流水线', label: '整理与刮削' },
  '/uploads': { group: '入库流水线', label: '上云同步' },
  '/aggregate': { group: '入库流水线', label: '网盘聚合' },
  '/library': { group: '媒体库与基建', label: '媒体库与健康' },
  '/infra': { group: '媒体库与基建', label: '存储与访问' },
  '/scheduler': { group: '系统', label: '定时任务' },
  '/settings': { group: '系统', label: '系统设置' },
};

/**
 * 解析顶栏面包屑（一级业务分组 + 当前页名称）。
 */
export function resolveBreadcrumb(path: string): { group: string | null; label: string } {
  return NAV_BREADCRUMB_MAP[path] ?? { group: null, label: 'MediaLab' };
}

/**
 * 将路由 query 中的 `tab` 参数安全归一为允许集合中的合法 Tab key。
 *
 * vue-router 的 `route.query.tab` 类型可能是 `string | null | (string | null)[] | undefined`：
 * 数组取首项，非白名单一律回退 `fallback`。
 */
export function resolveHubTab<T extends string>(
  raw: unknown,
  allowed: readonly T[],
  fallback: T,
): T {
  const candidate = Array.isArray(raw) ? raw[0] : raw;
  if (typeof candidate === 'string') {
    const found = allowed.find((item) => item === candidate);
    if (found !== undefined) return found;
  }
  return fallback;
}
