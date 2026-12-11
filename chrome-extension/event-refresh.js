// 任务详情页事件刷新调度器: 尾随防抖 + 单飞合并 + 最大等待。
// task-detail.js 是 IIFE 页面脚本, 在 Node 下无法直接单测, 因此把调度
// 逻辑抽到本模块; 语义与 PR #51 P2-7 保持一致, 另加 PR #66 复审补的
// 最大等待 (见下)。
//
// 语义:
// - 一批事件只刷一次; 刷新进行中再来事件只记一笔, 当前刷新结束后补刷一次;
// - resync 事件要连产出物一起刷, full 标记在合并期内保持;
// - PR #66 复审: 纯尾随防抖在事件间隔持续小于 debounceMs 时会无限重置、
//   详情页迟迟不刷新, 而 SSE 在线时轮询回退已停, 没有别的刷新路径。
//   因此从第一笔待刷事件起最多等 maxWaitMs 即刷一次, 把页面最长
//   stale 时间封顶; 突发回放仍合并为少量刷新。
export function createEventRefreshScheduler({
  debounceMs = 300,
  maxWaitMs = 1000,
  refresh,
}) {
  let timer = null;
  let running = false;
  let pending = false;
  let full = false;
  let firstAt = null;

  async function run() {
    timer = null;
    firstAt = null;
    running = true;
    const wantFull = full;
    full = false;
    try {
      await refresh(wantFull);
    } finally {
      running = false;
      if (pending) {
        pending = false;
        schedule(false);
      }
    }
  }

  function schedule(wantFull) {
    if (wantFull) full = true;
    if (running) {
      pending = true;
      return;
    }
    const now = Date.now();
    if (firstAt === null) firstAt = now;
    if (timer) clearTimeout(timer);
    // 距第一笔待刷事件越久, 剩余等待越短: 最长 maxWaitMs 必刷。
    const wait = Math.min(
      debounceMs,
      Math.max(0, maxWaitMs - (now - firstAt)),
    );
    timer = setTimeout(run, wait);
  }

  function cancel() {
    if (timer) {
      clearTimeout(timer);
      timer = null;
    }
    firstAt = null;
    pending = false;
    full = false;
  }

  return { schedule, cancel };
}
