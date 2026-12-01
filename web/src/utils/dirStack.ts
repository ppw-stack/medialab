/**
 * 目录浏览器的面包屑栈构造工具。
 *
 * 用于「数据同步」等页面的目录选择与编辑回填：
 * - 本地路径（POSIX 绝对路径）拆成逐层面包屑，确保编辑已有任务时能逐级回退到父目录或 `/`。
 * - 云端目标目录（id 驱动，部分网盘无法按 id 反查父链）以「网盘根目录」为起点，
 *   编辑已有任务时保留根目录锚点，既能继续往下钻，也能一键回退到根目录重选。
 */
import type { DirEntry } from '../types';

export const CLOUD_ROOT_NAME = '网盘根目录';

/**
 * 将本地绝对路径拆为逐层面包屑栈。
 *
 * 例：`'/mnt/media/downloads'` →
 * `[ { id: '/', name: '/' }, { id: '/mnt', name: 'mnt' }, { id: '/mnt/media', name: 'media' }, { id: '/mnt/media/downloads', name: 'downloads' } ]`。
 */
export function buildLocalDirStack(path: string): DirEntry[] {
  const stack: DirEntry[] = [{ id: '/', name: '/' }];
  const segments = path.split('/').filter(Boolean);
  let acc = '';
  for (const seg of segments) {
    acc = `${acc}/${seg}`;
    stack.push({ id: acc, name: seg });
  }
  return stack;
}

/**
 * 构造云端目标目录浏览器的初始面包屑栈。
 *
 * - `targetFileId` 为空时，停在「网盘根目录」。
 * - `targetFileId` 非空时，保留「网盘根目录」作为第 0 项，当前目标目录作为第 1 项，
 *   允许用户继续往下钻，也能随时点面包屑或「返回上一级」回到根目录重选。
 */
export function buildCloudTargetStack(
  targetFileId: string,
  targetPath?: string | null,
): DirEntry[] {
  const root: DirEntry = { id: '', name: CLOUD_ROOT_NAME };
  if (!targetFileId) {
    return [root];
  }
  return [root, { id: targetFileId, name: (targetPath ?? '') || '目标目录' }];
}

/**
 * 由面包屑栈拼出云端目标路径（展示与提交用）。
 *
 * 根节点（`id === ''` 的「网盘根目录」占位项）不参与拼接。
 */
export function cloudTargetPathOf(stack: readonly DirEntry[]): string {
  return stack
    .filter((c) => c.id !== '' && c.name !== CLOUD_ROOT_NAME)
    .map((c) => c.name)
    .join('/');
}
