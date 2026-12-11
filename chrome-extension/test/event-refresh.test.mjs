// Node 下跑: node --test chrome-extension/test/event-refresh.test.mjs
// 覆盖 event-refresh.js 的调度逻辑, 不依赖 chrome.* API。
import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

import { createEventRefreshScheduler } from '../event-refresh.js';

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

describe('createEventRefreshScheduler', () => {
  it('突发事件合并为一次刷新', async () => {
    const calls = [];
    const scheduler = createEventRefreshScheduler({
      debounceMs: 50,
      maxWaitMs: 200,
      refresh: async (full) => {
        calls.push(full);
      },
    });
    for (let i = 0; i < 20; i++) scheduler.schedule(false);
    await sleep(150);
    assert.equal(calls.length, 1);
    assert.equal(calls[0], false);
  });

  it('PR #66 复审: 持续高频事件最多等 maxWaitMs 即刷, 不会无限推迟', async () => {
    const calls = [];
    const firstAt = [];
    const startedAt = Date.now();
    const scheduler = createEventRefreshScheduler({
      debounceMs: 50,
      maxWaitMs: 100,
      refresh: async () => {
        firstAt.push(Date.now() - startedAt);
        calls.push(1);
      },
    });
    // 每 20ms 来一个事件、持续 500ms: 纯尾随防抖下 500ms 内一次都不会刷。
    const timer = setInterval(() => scheduler.schedule(false), 20);
    await sleep(500);
    clearInterval(timer);
    assert.ok(calls.length >= 1, `calls=${calls.length}`);
    assert.ok(firstAt[0] <= 250, `首次刷新在 ${firstAt[0]}ms, 应 <= 250ms`);
    // 仍保持合并: 500ms 内刷新次数远少于事件数 (~25 个事件)。
    assert.ok(calls.length <= 8, `calls=${calls.length}`);
  });

  it('刷新进行中再来事件只补刷一次', async () => {
    let resolveRefresh;
    let runs = 0;
    const scheduler = createEventRefreshScheduler({
      debounceMs: 20,
      maxWaitMs: 200,
      refresh: () => {
        runs += 1;
        return new Promise((resolve) => {
          resolveRefresh = resolve;
        });
      },
    });
    scheduler.schedule(false);
    await sleep(60);
    assert.equal(runs, 1);
    // 刷新进行中连来三个事件: 只记一笔。
    scheduler.schedule(false);
    scheduler.schedule(false);
    scheduler.schedule(false);
    await sleep(30);
    assert.equal(runs, 1);
    resolveRefresh();
    await sleep(80);
    assert.equal(runs, 2);
  });

  it('full 标记在合并期内保持, 刷完清掉', async () => {
    const calls = [];
    const scheduler = createEventRefreshScheduler({
      debounceMs: 30,
      maxWaitMs: 200,
      refresh: async (full) => {
        calls.push(full);
      },
    });
    scheduler.schedule(true);
    scheduler.schedule(false);
    await sleep(100);
    assert.deepEqual(calls, [true]);
    scheduler.schedule(false);
    await sleep(100);
    assert.deepEqual(calls, [true, false]);
  });

  it('cancel 丢弃待刷', async () => {
    const calls = [];
    const scheduler = createEventRefreshScheduler({
      debounceMs: 30,
      maxWaitMs: 200,
      refresh: async () => {
        calls.push(1);
      },
    });
    scheduler.schedule(false);
    scheduler.cancel();
    await sleep(100);
    assert.equal(calls.length, 0);
  });
});
