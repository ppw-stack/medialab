/**
 * 「新建云端目录」的名字规则。
 *
 * **后端是权威校验**（`app/services/upload_tasks._normalize_dir_name` +
 * `app/domain/upload_types.MAX_DIR_NAME_LEN`）；这里只做防呆——输入框旁
 * 即时提示，别让用户点了「创建」才收到 400。
 *
 * 规则（与后端一致）：
 * - `trim` 后非空；
 * - **只允许一层**：不能含 `/` 或 `\`；
 * - 不能是 `.` / `..`；
 * - 长度 ≤ {@link MAX_DIR_NAME_LEN}。
 */

/** 目录名长度上限（镜像后端 `MAX_DIR_NAME_LEN`）。 */
export const MAX_DIR_NAME_LEN = 128;

/** 去掉首尾空白（提交给后端前统一走这里）。 */
export function normalizeDirName(raw: string): string {
  return raw.trim();
}

/**
 * 目录名是否合法（与后端同一套规则）。
 *
 * 前端只在按钮可用性 / 提交前使用——真正的拒绝由后端负责。
 */
export function isValidDirName(raw: string): boolean {
  const name = normalizeDirName(raw);
  if (!name || name.length > MAX_DIR_NAME_LEN) return false;
  if (name.includes('/') || name.includes('\\')) return false;
  return name !== '.' && name !== '..';
}

/**
 * 名字不合法的原因（合法时返回空串）。
 *
 * 用于输入框下方的即时提示——空串 = 不显示提示。
 */
export function dirNameError(raw: string): string {
  const name = normalizeDirName(raw);
  if (!name) return '目录名不能为空';
  if (name.includes('/') || name.includes('\\')) {
    return '目录名不能包含 / 或 \\（一次只能建一层）';
  }
  if (name === '.' || name === '..') return '目录名不能是 . 或 ..';
  if (name.length > MAX_DIR_NAME_LEN) {
    return `目录名太长（${String(name.length)} 字符，上限 ${String(MAX_DIR_NAME_LEN)}）`;
  }
  return '';
}
