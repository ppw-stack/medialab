import assert from 'node:assert/strict';
import { describe, it } from 'node:test';
import { ApiError } from '../src/api.ts';
import type { DailyTrafficSummary, HealthReport } from '../src/types.ts';
import {
  collectScanFailures,
  failedRequestLabels,
  healthIssueTotal,
  netUploadBytes7d,
  selectScanTargets,
  watermarkPercent,
} from '../src/utils/overview.ts';

function summary(upload: number, download: number): DailyTrafficSummary {
  return {
    total_upload_delta: upload,
    total_download_delta: download,
    today_upload_delta: 0,
    today_download_delta: 0,
    total_upload: upload,
    total_download: download,
    site_count: 1,
  };
}

function report(partial: Partial<HealthReport>): HealthReport {
  return {
    checked_at: 0,
    healthy: false,
    stale_count: 0,
    missing_files_count: 0,
    orphan_files_count: 0,
    invalid_signature_count: 0,
    stale: [],
    missing_files: [],
    orphan_files: [],
    invalid_signature: [],
    configuration_error: null,
    ...partial,
  };
}

void describe('netUploadBytes7d', () => {
  void it('用上传增量减下载增量，可为负值', () => {
    assert.equal(netUploadBytes7d(summary(500, 200)), 300);
    assert.equal(netUploadBytes7d(summary(200, 500)), -300);
    assert.equal(netUploadBytes7d(summary(0, 0)), 0);
  });

  void it('未加载流量数据时返回 null 而不是 0', () => {
    assert.equal(netUploadBytes7d(null), null);
    assert.equal(netUploadBytes7d(undefined), null);
  });
});

void describe('watermarkPercent', () => {
  void it('按在途 / 上限四舍五入', () => {
    assert.equal(watermarkPercent(3, 10), 30);
    assert.equal(watermarkPercent(1, 3), 33);
    assert.equal(watermarkPercent(2, 3), 67);
  });

  void it('上限未配置或未观测到在途时返回 0，不产生 NaN/Infinity', () => {
    assert.equal(watermarkPercent(5, 0), 0);
    assert.equal(watermarkPercent(5, -1), 0);
    assert.equal(watermarkPercent(null, 10), 0);
    assert.equal(watermarkPercent(undefined, 10), 0);
  });

  void it('在途超过上限时封顶 100', () => {
    assert.equal(watermarkPercent(12, 10), 100);
    assert.equal(watermarkPercent(1000, 1), 100);
  });
});

void describe('healthIssueTotal', () => {
  void it('汇总断链、缺失、孤儿与签名失效四类问题', () => {
    const r = report({
      stale_count: 2,
      missing_files_count: 3,
      orphan_files_count: 4,
      invalid_signature_count: 5,
    });
    assert.equal(healthIssueTotal(r), 14);
  });

  void it('报告未加载时返回 0（「未检查」由调用方用 null 区分）', () => {
    assert.equal(healthIssueTotal(null), 0);
    assert.equal(healthIssueTotal(undefined), 0);
    assert.equal(healthIssueTotal(report({})), 0);
  });
});

void describe('selectScanTargets', () => {
  const driver = (
    name: string,
    enabled: boolean,
    mediaCid: string | null,
    output: string | null,
  ) => ({
    name,
    enabled,
    media_cid: mediaCid,
    output_dir: output,
  });

  void it('只保留已启用且两个目录都已配置的存储源', () => {
    const targets = selectScanTargets([
      driver('ok', true, 'cid-1', '/media'),
      driver('disabled', false, 'cid-1', '/media'),
      driver('no-cid', true, null, '/media'),
      driver('no-output', true, 'cid-1', null),
      driver('empty-cid', true, '', '/media'),
      driver('empty-output', true, 'cid-1', ''),
    ]);
    assert.deepEqual(
      targets.map((t) => t.name),
      ['ok'],
    );
  });

  void it('输入不被修改', () => {
    const drivers = [driver('a', true, 'c', '/o'), driver('b', false, 'c', '/o')];
    selectScanTargets(drivers);
    assert.equal(drivers.length, 2);
  });
});

void describe('failedRequestLabels', () => {
  void it('只把 rejected 的下标翻译成接口名，保持顺序', () => {
    const results: PromiseSettledResult<unknown>[] = [
      { status: 'fulfilled', value: 1 },
      { status: 'rejected', reason: new Error('boom') },
      { status: 'fulfilled', value: 3 },
      { status: 'rejected', reason: new Error('boom') },
    ];
    assert.deepEqual(failedRequestLabels(results, ['站点', '下载器', '流量', '免费种']), [
      '下载器',
      '免费种',
    ]);
  });

  void it('标签缺失时退回 1 基的「接口 N」，不输出 undefined', () => {
    const results: PromiseSettledResult<unknown>[] = [{ status: 'rejected', reason: 'x' }];
    assert.deepEqual(failedRequestLabels(results, []), ['接口 1']);
  });
});

void describe('collectScanFailures', () => {
  void it('409 视为已有扫描在跑，不计入失败', () => {
    const results: PromiseSettledResult<unknown>[] = [
      { status: 'fulfilled', value: { job_id: 'job-1' } },
      { status: 'rejected', reason: new ApiError(409, '已有扫描任务在运行') },
      { status: 'rejected', reason: { status: 409 } },
    ];
    assert.deepEqual(
      collectScanFailures([{ name: '光鸭' }, { name: '115' }, { name: '阿里' }], results),
      [],
    );
  });

  void it('其余失败按存储源名逐条收集，并原样保留错误', () => {
    const serverError = new ApiError(500, '扫描任务创建失败');
    const networkError = new Error('网络错误');
    const results: PromiseSettledResult<unknown>[] = [
      { status: 'fulfilled', value: {} },
      { status: 'rejected', reason: serverError },
      { status: 'rejected', reason: networkError },
    ];
    assert.deepEqual(
      collectScanFailures([{ name: '光鸭' }, { name: '115' }, { name: '阿里' }], results),
      [
        { name: '115', reason: serverError },
        { name: '阿里', reason: networkError },
      ],
    );
  });

  void it('存储源名缺失时退回 1 基编号', () => {
    const reason = new Error('x');
    const results: PromiseSettledResult<unknown>[] = [{ status: 'rejected', reason }];
    assert.deepEqual(collectScanFailures([], results), [{ name: '存储源 #1', reason }]);
  });
});
