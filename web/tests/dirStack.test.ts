/**
 * 目录浏览器面包屑栈工具回归测试（`web/src/utils/dirStack.ts`）。
 */
import { deepEqual, equal } from 'node:assert/strict';
import { describe, it } from 'node:test';
import {
  CLOUD_ROOT_NAME,
  buildCloudTargetStack,
  buildLocalDirStack,
  cloudTargetPathOf,
} from '../src/utils/dirStack.ts';

void describe('buildLocalDirStack', () => {
  void it('根目录与空路径返回单层 /', () => {
    deepEqual(buildLocalDirStack('/'), [{ id: '/', name: '/' }]);
    deepEqual(buildLocalDirStack(''), [{ id: '/', name: '/' }]);
    deepEqual(buildLocalDirStack('///'), [{ id: '/', name: '/' }]);
  });

  void it('多级绝对路径展开为完整祖先链，支持逐级回退', () => {
    deepEqual(buildLocalDirStack('/mnt/media/downloads'), [
      { id: '/', name: '/' },
      { id: '/mnt', name: 'mnt' },
      { id: '/mnt/media', name: 'media' },
      { id: '/mnt/media/downloads', name: 'downloads' },
    ]);
  });

  void it('归一化末尾斜杠与重复斜杠', () => {
    deepEqual(buildLocalDirStack('/mnt//media/'), [
      { id: '/', name: '/' },
      { id: '/mnt', name: 'mnt' },
      { id: '/mnt/media', name: 'media' },
    ]);
  });
});

void describe('buildCloudTargetStack', () => {
  void it('目标 id 为空时仅包含网盘根目录', () => {
    deepEqual(buildCloudTargetStack('', ''), [{ id: '', name: CLOUD_ROOT_NAME }]);
    deepEqual(buildCloudTargetStack('', null), [{ id: '', name: CLOUD_ROOT_NAME }]);
  });

  void it('目标 id 非空时保留网盘根目录锚点，支持回退重选', () => {
    deepEqual(buildCloudTargetStack('12345', '电影/外语'), [
      { id: '', name: CLOUD_ROOT_NAME },
      { id: '12345', name: '电影/外语' },
    ]);
  });

  void it('目标路径为空时使用兜底文案', () => {
    deepEqual(buildCloudTargetStack('12345', ''), [
      { id: '', name: CLOUD_ROOT_NAME },
      { id: '12345', name: '目标目录' },
    ]);
  });
});

void describe('cloudTargetPathOf', () => {
  void it('跳过网盘根目录占位项并拼接子路径', () => {
    equal(cloudTargetPathOf([{ id: '', name: CLOUD_ROOT_NAME }]), '');
    equal(
      cloudTargetPathOf([
        { id: '', name: CLOUD_ROOT_NAME },
        { id: '1', name: '电影' },
        { id: '2', name: '外语' },
      ]),
      '电影/外语',
    );
  });

  void it('编辑已有任务后继续往下钻时保持路径连续', () => {
    const stack = [...buildCloudTargetStack('10', '电影/外语'), { id: '20', name: '2025' }];
    equal(cloudTargetPathOf(stack), '电影/外语/2025');
  });
});
