// Hub 实时推送 (SSE) 客户端, #yrqyzz part 2。
//
// 服务端: GET /events/stream (text/event-stream, 只认租户密钥 X-API-Key)。
// 帧格式: `id: <tenant_seq>` + `event: <outbox 类型>` + `data: <envelope JSON>`,
// 空闲每 25s 一条 `: ping` 注释心跳; 断线续传用 `?since=<seq>`,
// 游标超出 7 天保留窗口时服务端发 `resync` 事件, 客户端应全量刷新。
// 慢消费者会被服务端断开 (队列上限 100), 客户端用 since 重连补齐。
//
// 不用 EventSource: 它不能自定义 X-API-Key 请求头; 直接用 fetch 流式读。
// 本文件不依赖 chrome.* API, 解析与重连逻辑可在 Node 下单测。

// 纯 SSE 帧解析器, 不碰网络, 可直接单测。
// 按 SSE 语义: 空行派发一帧; `: ` 开头是注释 (心跳) 直接忽略;
// 多个 `data:` 行用换行拼接; 无 event 行的帧按 `message` 计。
class SseParser {
  constructor() {
    this.buffer = '';
    this.id = null;
    this.event = null;
    this.dataLines = [];
  }

  // 喂入一段文本 (已按 UTF-8 解码), 返回本段内解析完成的事件。
  // 事件形如 { type, data, seq }: type 是 outbox 类型
  // (task.message / task.status.changed / artifact.completed / resync),
  // data 是 envelope JSON (含 task_id), seq 是 tenant_seq (resync 帧无 id, 为 null)。
  feed(chunk) {
    const out = [];
    this.buffer += chunk;
    let idx;
    while ((idx = this.buffer.indexOf('\n')) !== -1) {
      let line = this.buffer.slice(0, idx);
      this.buffer = this.buffer.slice(idx + 1);
      if (line.endsWith('\r')) line = line.slice(0, -1);
      if (line === '') {
        if (this.event !== null || this.dataLines.length > 0) {
          const type = this.event || 'message';
          let data = {};
          const raw = this.dataLines.join('\n');
          if (raw) {
            try {
              const decoded = JSON.parse(raw);
              if (decoded && typeof decoded === 'object') data = decoded;
            } catch (e) {
              // data 不是合法 JSON: 丢弃该帧数据, 事件本身仍派发,
              // 页面收到后按 REST 全量刷新, 不会因此丢更新。
              data = {};
            }
          }
          const seq = this.id === null ? null : Number.parseInt(this.id, 10);
          out.push({ type, data, seq: Number.isNaN(seq) ? null : seq });
        }
        this.id = null;
        this.event = null;
        this.dataLines = [];
        continue;
      }
      if (line.startsWith(':')) continue; // 注释行: 心跳, 忽略。
      const colon = line.indexOf(':');
      const field = colon === -1 ? line : line.slice(0, colon);
      let value = colon === -1 ? '' : line.slice(colon + 1);
      if (value.startsWith(' ')) value = value.slice(1);
      if (field === 'id') this.id = value;
      else if (field === 'event') this.event = value;
      else if (field === 'data') this.dataLines.push(value);
    }
    return out;
  }
}

// 一条常驻 SSE 连接: 自动重连 (since 断线续传), 4xx 视为致命错误停连。
// onEvent(event): 收到事件 (含 resync); onStatus(status, error?): 连接状态变化,
// status 为 connecting | connected | disconnected | error。
// 页面用法: connect() 后在 onEvent 里按事件类型刷新页面, 在 onStatus 里
// 于断开超过阈值时启用轮询回退、恢复后停掉回退。不要用轮询代替本类。
class EventStream {
  constructor({
    baseUrl,
    apiKey,
    tasks = null,
    onEvent = () => {},
    onStatus = () => {},
    fetchFn = fetch,
    reconnectBaseMs = 1000,
    reconnectMaxMs = 30000,
  } = {}) {
    this.baseUrl = (baseUrl || '').trim().replace(/\/+$/, '');
    this.apiKey = apiKey || '';
    this.tasks = tasks;
    this.onEvent = onEvent;
    this.onStatus = onStatus;
    this.fetchFn = fetchFn;
    this.reconnectBaseMs = reconnectBaseMs;
    this.reconnectMaxMs = reconnectMaxMs;
    this.lastSeq = null;
    this.lastError = null;
    this.status = 'disconnected';
    this._abort = null;
    this._disposed = false;
    this._generation = 0;
    this._backoffTimer = null;
    this._backoffResolve = null;
  }

  connect(tasks) {
    if (tasks !== undefined) this.tasks = tasks;
    this.lastError = null;
    this._generation++;
    this._runLoop(this._generation);
  }

  disconnect() {
    this._disposed = true;
    this._generation++;
    if (this._abort) this._abort.abort();
    if (this._backoffTimer) clearTimeout(this._backoffTimer);
    this._backoffTimer = null;
    // 正在退避等待时直接放行, 让 _runLoop 醒来看到已 dispose 后退出,
    // 不悬着一个永远不 resolve 的 Promise。
    if (this._backoffResolve) {
      const resolve = this._backoffResolve;
      this._backoffResolve = null;
      resolve();
    }
    this._setStatus('disconnected');
  }

  _setStatus(status, error) {
    if (this._disposed && status !== 'disconnected') return;
    this.status = status;
    if (error !== undefined) this.lastError = error;
    try {
      this.onStatus(status, error);
    } catch (e) {
      // 回调报错不影响连接本身。
    }
  }

  _buildUrl() {
    const url = new URL(this.baseUrl + '/events/stream');
    if (this.lastSeq !== null && this.lastSeq !== undefined) {
      url.searchParams.set('since', String(this.lastSeq));
    }
    if (this.tasks && this.tasks.length > 0) {
      url.searchParams.set('tasks', this.tasks.join(','));
    }
    return url.toString();
  }

  async _runLoop(generation) {
    let backoffMs = this.reconnectBaseMs;
    this._setStatus('connecting');
    while (!this._disposed && generation === this._generation) {
      if (!this.apiKey) {
        this._setStatus('error', '缺少租户密钥');
        return;
      }
      const abort = new AbortController();
      this._abort = abort;
      let res;
      try {
        res = await this.fetchFn(this._buildUrl(), {
          headers: {
            'X-API-Key': this.apiKey,
            Accept: 'text/event-stream',
            'Cache-Control': 'no-cache',
          },
          signal: abort.signal,
        });
      } catch (err) {
        if (this._disposed || generation !== this._generation) return;
        // 网络中断 / 主动 abort 外的中断: 退避后重连。
        if (err && err.name === 'AbortError') return;
        this._setStatus('disconnected', err && err.message ? err.message : String(err));
        await this._sleep(backoffMs, generation);
        backoffMs = Math.min(backoffMs * 2, this.reconnectMaxMs);
        if (!this._disposed && generation === this._generation) {
          this._setStatus('connecting');
        }
        continue;
      }
      if (this._disposed || generation !== this._generation) return;
      if (!res.ok) {
        // 400/401/403: 密钥不对或任务过滤非法, 重连也没用, 停连;
        // 页面靠轮询回退继续工作, 不在这里死循环刷 Hub。
        const msg = `Hub 拒绝 SSE 连接 (${res.status})`;
        this._setStatus('error', msg);
        return;
      }
      backoffMs = this.reconnectBaseMs;
      this.lastError = null;
      this._setStatus('connected');
      const parser = new SseParser();
      const decoder = new TextDecoder('utf-8');
      try {
        const reader = res.body.getReader();
        for (;;) {
          const { done, value } = await reader.read();
          if (done) break;
          const text = decoder.decode(value, { stream: true });
          for (const event of parser.feed(text)) {
            this._handleEvent(event);
          }
          if (this._disposed || generation !== this._generation) break;
        }
        // 尾部残留: 解码器 flush 后如还有未派发的帧, 不补发
        // (半帧无空行结尾, 按 SSE 语义不派发, 重连 since 会补齐)。
        decoder.decode();
      } catch (err) {
        if (this._disposed || generation !== this._generation) return;
        if (err && err.name === 'AbortError') return;
        this._setStatus('disconnected', err && err.message ? err.message : String(err));
      }
      if (this._disposed || generation !== this._generation) return;
      // 流正常结束 (服务端断开慢消费者、网络中断): 退避后重连,
      // since 已记到 lastSeq, 重连自动补齐。
      this._setStatus('disconnected');
      await this._sleep(backoffMs, generation);
      backoffMs = Math.min(backoffMs * 2, this.reconnectMaxMs);
      if (!this._disposed && generation === this._generation) {
        this._setStatus('connecting');
      }
    }
  }

  _handleEvent(event) {
    if (event.seq !== null && event.seq !== undefined) {
      this.lastSeq = event.seq;
    } else if (event.type === 'resync') {
      // resync 帧没有 id: data.latest_seq 即全量刷新后的游标。
      const latest = event.data && event.data.latest_seq;
      if (typeof latest === 'number') this.lastSeq = latest;
    }
    try {
      this.onEvent(event);
    } catch (e) {
      // 回调报错不影响连接本身。
    }
  }

  _sleep(ms, generation) {
    void generation;
    return new Promise((resolve) => {
      this._backoffResolve = resolve;
      this._backoffTimer = setTimeout(() => {
        this._backoffTimer = null;
        this._backoffResolve = null;
        resolve();
      }, ms);
    });
  }
}

export { SseParser, EventStream };
