/**
 * 扫码登录轮询的状态判定工具（`DriversPage.vue`）。
 *
 * 轮询回调只负责发请求与副作用；「这个状态是否终态、该不该停止轮询、
 * 错误文案怎么回退」抽成纯函数，便于用 `node:test` 锁定行为。
 */
import type { QrStatusResult } from '../types';

export type QrPollAction = 'continue' | 'confirmed' | 'expired' | 'error';

/**
 * 根据一次状态查询结果决定后续动作。
 *
 * - `expired`：终态，立即停止轮询（不再白发请求）
 * - `error` 或带 `error_kind`：终态，停止轮询并展示真实失败原因
 *   （`error_msg` → `error_kind` → 默认文案）
 * - `confirmed`：登录成功，停止轮询
 * - 其它：继续轮询
 */
export function evaluateQrStatus(res: QrStatusResult): {
  /** 下一步动作 */
  action: QrPollAction;
  /** 回写到界面上的扫码状态 */
  kind: QrStatusResult['kind'];
  /** 错误文案（仅 action === 'error' 时非空） */
  error: string;
} {
  if (res.kind === 'expired') {
    return { action: 'expired', kind: res.kind, error: '' };
  }
  if (res.kind === 'error' || res.error_kind) {
    return {
      action: 'error',
      kind: res.kind,
      error: (res.error_msg ?? '') || (res.error_kind ?? '') || '扫码登录失败',
    };
  }
  if (res.confirmed) {
    return { action: 'confirmed', kind: 'confirmed', error: '' };
  }
  return { action: 'continue', kind: res.kind, error: '' };
}
