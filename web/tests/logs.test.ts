import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import { newestFirst } from '../src/utils/logs.ts';

void describe('newestFirst', () => {
  void it('reverses items without mutating the input array', () => {
    const input = ['[10:00:01] first', '[10:00:02] second', '[10:00:03] third'];
    const result = newestFirst(input);
    assert.deepEqual(result, ['[10:00:03] third', '[10:00:02] second', '[10:00:01] first']);
    assert.deepEqual(input, ['[10:00:01] first', '[10:00:02] second', '[10:00:03] third']);
  });

  void it('handles empty, null, and undefined inputs', () => {
    assert.deepEqual(newestFirst([]), []);
    assert.deepEqual(newestFirst(null), []);
    assert.deepEqual(newestFirst(undefined), []);
  });

  void it('takes the newest N items in newest-first order when limit is provided', () => {
    const input = ['1', '2', '3', '4', '5', '6'];
    assert.deepEqual(newestFirst(input, 4), ['6', '5', '4', '3']);
    assert.deepEqual(newestFirst(input, 10), ['6', '5', '4', '3', '2', '1']);
    assert.deepEqual(newestFirst(input, 0), []);
    assert.deepEqual(newestFirst(input, -2), []);
  });
});
