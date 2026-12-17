/**
 * 扫码登录轮询状态判定回归测试（`web/src/utils/qrPolling.ts`）。
 *
 * 对应 PR #58 的前端行为变更：终态（expired / error / confirmed）必须停止轮询，
 * 错误态优先展示 `error_msg`，缺失时回退到 `error_kind` 或默认失败文案。
 */
import { deepEqual, equal } from 'node:assert/strict';
import { describe, it } from 'node:test';
import type { QrStatusResult } from '../src/types.ts';
import { evaluateQrStatus } from '../src/utils/qrPolling.ts';

function status(partial: Partial<QrStatusResult>): QrStatusResult {
  return {
    kind: 'waiting',
    error_kind: null,
    error_msg: null,
    confirmed: false,
    ...partial,
  };
}

void describe('evaluateQrStatus', () => {
  void it('等待扫码 / 已扫码时继续轮询', () => {
    deepEqual(evaluateQrStatus(status({ kind: 'waiting' })), {
      action: 'continue',
      kind: 'waiting',
      error: '',
    });
    deepEqual(evaluateQrStatus(status({ kind: 'scanned' })), {
      action: 'continue',
      kind: 'scanned',
      error: '',
    });
  });

  void it('expired 终态立即停止轮询', () => {
    deepEqual(evaluateQrStatus(status({ kind: 'expired' })), {
      action: 'expired',
      kind: 'expired',
      error: '',
    });
  });

  void it('error 终态停止轮询并优先展示 error_msg', () => {
    deepEqual(
      evaluateQrStatus(
        status({ kind: 'error', error_kind: 'unknown', error_msg: 'User denied authorization' }),
      ),
      {
        action: 'error',
        kind: 'error',
        error: 'User denied authorization',
      },
    );
  });

  void it('error_msg 为空时回退到 error_kind，再回退到默认文案', () => {
    equal(
      evaluateQrStatus(status({ kind: 'error', error_kind: 'rate_limit', error_msg: null })).error,
      'rate_limit',
    );
    equal(
      evaluateQrStatus(status({ kind: 'error', error_kind: null, error_msg: '' })).error,
      '扫码登录失败',
    );
  });

  void it('非 error 状态但带 error_kind 也停止轮询（不丢真实失败原因）', () => {
    deepEqual(evaluateQrStatus(status({ kind: 'waiting', error_kind: 'captcha_required' })), {
      action: 'error',
      kind: 'waiting',
      error: 'captcha_required',
    });
  });

  void it('confirmed 终态停止轮询', () => {
    deepEqual(evaluateQrStatus(status({ kind: 'waiting', confirmed: true })), {
      action: 'confirmed',
      kind: 'confirmed',
      error: '',
    });
  });
});
