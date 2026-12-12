import assert from 'node:assert/strict';
import { describe, it } from 'node:test';
import type { DailyTrafficSummary, HealthReport } from '../src/types.ts';
import { healthIssueTotal, netUploadBytes7d, watermarkPercent } from '../src/utils/overview.ts';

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
