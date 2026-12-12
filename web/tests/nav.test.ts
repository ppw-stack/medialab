import assert from 'node:assert/strict';
import { describe, it } from 'node:test';
import { NAV_BREADCRUMB_MAP, resolveBreadcrumb, resolveHubTab } from '../src/utils/nav.ts';

void describe('resolveBreadcrumb', () => {
  void it('返回总览工作台与各收敛分组的准确面包屑', () => {
    assert.deepEqual(resolveBreadcrumb('/'), { group: null, label: '总览工作台' });
    assert.deepEqual(resolveBreadcrumb('/sites'), { group: 'PT 养号', label: '站点与趋势' });
    assert.deepEqual(resolveBreadcrumb('/downloads'), { group: 'PT 养号', label: '免费种与下载' });
    assert.deepEqual(resolveBreadcrumb('/uploads'), { group: '入库流水线', label: '上云同步' });
    assert.deepEqual(resolveBreadcrumb('/library'), {
      group: '媒体库与基建',
      label: '媒体库与健康',
    });
    assert.deepEqual(resolveBreadcrumb('/infra'), { group: '媒体库与基建', label: '存储与访问' });
    assert.deepEqual(resolveBreadcrumb('/scheduler'), { group: '系统', label: '定时任务' });
  });

  void it('未知路径安全回退到 MediaLab', () => {
    assert.deepEqual(resolveBreadcrumb('/unknown'), { group: null, label: 'MediaLab' });
  });

  void it('导航路由绝不占用后端 WebDAV 挂载点 /dav', () => {
    const paths = Object.keys(NAV_BREADCRUMB_MAP);
    assert.equal(
      paths.some((p) => p === '/dav' || p.startsWith('/dav/')),
      false,
    );
  });
});

void describe('resolveHubTab', () => {
  const INFRA_TABS = ['drivers', 'dav', 'signing'] as const;

  void it('命中白名单时返回对应 Tab key', () => {
    assert.equal(resolveHubTab('dav', INFRA_TABS, 'drivers'), 'dav');
    assert.equal(resolveHubTab('signing', INFRA_TABS, 'drivers'), 'signing');
  });

  void it('数组形态的 query 取首项校验，非法或缺失值回退默认 Tab', () => {
    assert.equal(resolveHubTab(['signing', 'dav'], INFRA_TABS, 'drivers'), 'signing');
    assert.equal(resolveHubTab(['invalid'], INFRA_TABS, 'drivers'), 'drivers');
    assert.equal(resolveHubTab(undefined, INFRA_TABS, 'drivers'), 'drivers');
    assert.equal(resolveHubTab(null, INFRA_TABS, 'drivers'), 'drivers');
    assert.equal(resolveHubTab('unknown', INFRA_TABS, 'drivers'), 'drivers');
  });
});
