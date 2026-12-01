/**
 * 日志展示顺序工具：所有日志列表统一「最新在最上面」。
 *
 * 后端的日志缓冲（`logs: string[]` / `JobLogEntry[]`）按时间升序追加，
 * 前端渲染层通过本函数在不修改原数组的前提下反转为降序。
 */
export function newestFirst<T>(items: readonly T[] | null | undefined, limit?: number): T[] {
  if (!items || items.length === 0) return [];
  if (limit !== undefined) {
    if (limit <= 0) return [];
    return items.slice(-limit).reverse();
  }
  return [...items].reverse();
}
