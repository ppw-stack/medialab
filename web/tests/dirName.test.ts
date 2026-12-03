/**
 * 新建云端目录的名字规则回归测试（`web/src/utils/dirName.ts`）。
 *
 * 规则必须与后端 `app/services/upload_tasks._normalize_dir_name` 一致——
 * 否则前端放行、后端 400（用户白填一遍）。
 */
import { deepEqual, equal } from 'node:assert/strict';
import { describe, it } from 'node:test';
import {
  MAX_DIR_NAME_LEN,
  dirNameError,
  isValidDirName,
  normalizeDirName,
} from '../src/utils/dirName.ts';

void describe('normalizeDirName', () => {
  void it('去掉首尾空白，保留内部空格', () => {
    equal(normalizeDirName('  电影  '), '电影');
    equal(normalizeDirName('my folder 2026'), 'my folder 2026');
  });

  void it('空串与纯空白都归一为空串', () => {
    equal(normalizeDirName(''), '');
    equal(normalizeDirName('   \t\n '), '');
  });
});

void describe('isValidDirName', () => {
  void it('接受普通中文 / 英文 / 数字 / 空格与方括号', () => {
    for (const name of ['电影', 'Season 01', '2026', '[把黑夜点燃]', 'a.b.c']) {
      equal(isValidDirName(name), true, name);
    }
  });

  void it('拒绝空串与纯空白', () => {
    equal(isValidDirName(''), false);
    equal(isValidDirName('   '), false);
  });

  void it('拒绝含 / 或 \\ 的名字（只允许建一层）', () => {
    equal(isValidDirName('电影/外语'), false);
    equal(isValidDirName('a\\b'), false);
  });

  void it('拒绝 . 与 ..', () => {
    equal(isValidDirName('.'), false);
    equal(isValidDirName('..'), false);
  });

  void it('长度恰好等于上限时合法，超一个字符即非法', () => {
    equal(isValidDirName('x'.repeat(MAX_DIR_NAME_LEN)), true);
    equal(isValidDirName('x'.repeat(MAX_DIR_NAME_LEN + 1)), false);
  });

  void it('先 trim 再判长度（首尾空白不算有效字符）', () => {
    equal(isValidDirName(`  ${'x'.repeat(MAX_DIR_NAME_LEN)}  `), true);
  });
});

void describe('dirNameError', () => {
  void it('合法名字返回空串', () => {
    equal(dirNameError('电影'), '');
    equal(dirNameError('  null  '), '');
  });

  void it('空名给出「不能为空」', () => {
    equal(dirNameError('   '), '目录名不能为空');
  });

  void it('非法分隔符 / 点目录 / 超长各给出对应原因', () => {
    equal(dirNameError('a/b'), '目录名不能包含 / 或 \\（一次只能建一层）');
    equal(dirNameError('..'), '目录名不能是 . 或 ..');
    equal(
      dirNameError('x'.repeat(MAX_DIR_NAME_LEN + 1)),
      `目录名太长（${String(MAX_DIR_NAME_LEN + 1)} 字符，上限 ${String(MAX_DIR_NAME_LEN)}）`,
    );
  });

  void it('错误文案随输入变化（不是固定串）', () => {
    deepEqual(
      [dirNameError(''), dirNameError('a/b'), dirNameError('ok')],
      ['目录名不能为空', '目录名不能包含 / 或 \\（一次只能建一层）', ''],
    );
  });
});
