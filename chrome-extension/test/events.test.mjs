// Node 下跑: node --test chrome-extension/test/events.test.mjs
// 覆盖 events.js 的 SSE 解析与重连逻辑, 不依赖 chrome.* API。
import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

import { SseParser, EventStream } from '../events.js';

const enc = new TextEncoder();

function sseResponse(chunks, { status = 200 } = {}) {
  let i = 0;
  const stream = new ReadableStream({
    type: 'bytes',
    pull(controller) {
      if (i < chunks.length) {
        controller.enqueue(chunks[i]);
        i += 1;
      } else {
        controller.close();
      }
    },
  });
  return new Response(stream, {
    status,
    headers: { 'Content-Type': 'text/event-stream' },
  });
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

describe('SseParser', () => {
  it('单帧: id/event/data 一次解析', () => {
    const parser = new SseParser();
    const events = parser.feed(
      'id: 42\nevent: task.message\n' +
        'data: {"task_id":"t1","sender_agent_id":"a","event_type":"note"}\n\n',
    );
    assert.equal(events.length, 1);
    assert.equal(events[0].type, 'task.message');
    assert.equal(events[0].seq, 42);
    assert.equal(events[0].data.task_id, 't1');
    assert.equal(events[0].data.event_type, 'note');
  });

  it('帧被拆成多段仍能拼出', () => {
    const parser = new SseParser();
    assert.deepEqual(parser.feed('id: 7\nevent: task.status'), []);
    assert.deepEqual(parser.feed('.changed\ndata: {"task_id":"t2","from":"working"'), []);
    const events = parser.feed(',"to":"completed"}\n\n');
    assert.equal(events.length, 1);
    assert.equal(events[0].type, 'task.status.changed');
    assert.equal(events[0].seq, 7);
    assert.equal(events[0].data.to, 'completed');
  });

  it('心跳注释行被忽略, 不产生事件', () => {
    const parser = new SseParser();
    assert.deepEqual(parser.feed(': ping\n\n'), []);
    const events = parser.feed(
      ': ping\n\nid: 9\nevent: resync\n' +
        'data: {"reason":"replay_overflow","latest_seq":9}\n\n',
    );
    assert.equal(events.length, 1);
    assert.equal(events[0].type, 'resync');
  });

  it('resync 帧没有 id, seq 为 null, data 带 latest_seq', () => {
    const parser = new SseParser();
    const events = parser.feed(
      'event: resync\ndata: {"reason":"replay_overflow","latest_seq":128}\n\n',
    );
    assert.equal(events[0].type, 'resync');
    assert.equal(events[0].seq, null);
    assert.equal(events[0].data.latest_seq, 128);
  });

  it('data 不是合法 JSON 时事件仍派发, data 置空', () => {
    const parser = new SseParser();
    const events = parser.feed('id: 3\nevent: task.message\ndata: not-json\n\n');
    assert.equal(events.length, 1);
    assert.equal(events[0].seq, 3);
    assert.deepEqual(events[0].data, {});
  });

  it('CRLF 行尾也能解析', () => {
    const parser = new SseParser();
    const events = parser.feed(
      'id: 5\r\nevent: artifact.completed\r\n' + 'data: {"task_id":"t9"}\r\n\r\n',
    );
    assert.equal(events[0].type, 'artifact.completed');
    assert.equal(events[0].seq, 5);
  });
});

describe('EventStream', () => {
  it('收到事件并更新 lastSeq; 断开后用 since 重连', async () => {
    const urls = [];
    let calls = 0;
    const fetchFn = async (url) => {
      urls.push(url);
      calls += 1;
      if (calls === 1) {
        return sseResponse([
          enc.encode('id: 10\nevent: task.message\ndata: {"task_id":"t1"}\n\n'),
        ]);
      }
      // 第二次连接: 只发心跳后保持打开, 让测试能断言 since 参数。
      return sseResponse([enc.encode(': ping\n\n')]);
    };

    const stream = new EventStream({
      baseUrl: 'http://127.0.0.1:8000',
      apiKey: 'tenant-key-for-test',
      tasks: ['t1'],
      fetchFn,
      reconnectBaseMs: 10,
      reconnectMaxMs: 20,
    });
    const received = [];
    const statuses = [];
    stream.onEvent = (event) => received.push(event);
    stream.onStatus = (status) => statuses.push(status);
    stream.connect();
    await sleep(300);
    stream.disconnect();

    assert.equal(received.length, 1);
    assert.equal(received[0].type, 'task.message');
    assert.equal(received[0].seq, 10);
    assert.equal(stream.lastSeq, 10);
    assert.ok(calls >= 2);
    const first = new URL(urls[0]);
    assert.equal(first.pathname, '/events/stream');
    assert.equal(first.searchParams.get('tasks'), 't1');
    assert.equal(first.searchParams.get('since'), null);
    // 重连带上 since=10 补齐。
    const last = new URL(urls[urls.length - 1]);
    assert.equal(last.searchParams.get('since'), '10');
    assert.ok(statuses.includes('connected'));
  });

  it('401 致命错误: 停连, 不反复重连', async () => {
    let calls = 0;
    const fetchFn = async () => {
      calls += 1;
      return new Response('tenant credential required', { status: 401 });
    };
    const stream = new EventStream({
      baseUrl: 'http://127.0.0.1:8000',
      apiKey: 'bad-key',
      fetchFn,
      reconnectBaseMs: 10,
    });
    const statuses = [];
    stream.onStatus = (status) => statuses.push(status);
    stream.connect();
    await sleep(200);
    stream.disconnect();

    assert.equal(calls, 1);
    assert.match(stream.lastError, /401/);
    assert.ok(statuses.includes('error'));
  });

  it('resync 事件更新 lastSeq 到 latest_seq', async () => {
    const fetchFn = async () =>
      sseResponse([
        enc.encode(
          'event: resync\ndata: {"reason":"replay_overflow","latest_seq":99}\n\n',
        ),
      ]);
    const stream = new EventStream({
      baseUrl: 'http://127.0.0.1:8000',
      apiKey: 'tenant-key-for-test',
      fetchFn,
      reconnectBaseMs: 10,
    });
    const received = [];
    stream.onEvent = (event) => received.push(event);
    stream.connect();
    await sleep(200);
    stream.disconnect();

    assert.equal(received[0].type, 'resync');
    assert.equal(stream.lastSeq, 99);
  });

  it('UTF-8 多字节字符被拆到两个 chunk 也能还原', async () => {
    const full = enc.encode(
      'id: 11\nevent: task.message\ndata: {"task_id":"t1","text":"你好"}\n\n',
    );
    // 在“你”的 UTF-8 字节中间切一刀。
    const cut = full.indexOf(0xbd);
    let calls = 0;
    const fetchFn = async () => {
      calls += 1;
      if (calls > 1) {
        // 重连后保持空闲打开, 不再重放同一事件。
        return new Response(
          new ReadableStream({ type: 'bytes', pull() {} }),
          { status: 200, headers: { 'Content-Type': 'text/event-stream' } },
        );
      }
      return sseResponse([full.slice(0, cut), full.slice(cut)]);
    };
    const stream = new EventStream({
      baseUrl: 'http://127.0.0.1:8000',
      apiKey: 'tenant-key-for-test',
      fetchFn,
      reconnectBaseMs: 10,
    });
    const received = [];
    stream.onEvent = (event) => received.push(event);
    stream.connect();
    await sleep(200);
    stream.disconnect();

    assert.equal(received.length, 1);
    assert.equal(received[0].data.text, '你好');
  });
});
