import { getSettings } from './storage.js';
import { HubClient } from './api.js';
import { EventStream } from './events.js';

(function () {
  const params = new URLSearchParams(location.search);
  const taskId = params.get('id');
  let client = null;
  let pollTimer = null;
  let toastTimer = null;
  let currentTask = null;
  let artifactsCache = [];

  // 实时推送: 按 tasks=<本任务> 订阅, 收到事件即刷新;
  // 30s 轮询只在 SSE 断开超过阈值未恢复时才启用 (回退, §4.9), UI 标"离线-轮询中"。
  let eventStream = null;
  let streamLive = false;
  let fallbackTimer = null;
  let fallbackPolling = false;
  let fallbackDue = false;
  const STREAM_FALLBACK_AFTER_MS = 30000;
  const FALLBACK_POLL_INTERVAL_MS = 30000;
  const VIEWABLE_TYPES = ['text/plain', 'application/json', 'text/markdown', 'text/csv'];

  function el(id) {
    return document.getElementById(id);
  }

  function escapeHtml(str) {
    return String(str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function unwrapList(res) {
    if (Array.isArray(res)) return res;
    if (res && Array.isArray(res.items)) return res.items;
    return [];
  }

  function extractErrorMessage(err, fallback) {
    if (!err) return fallback;
    let raw = typeof err === 'string' ? err : (err.message || err.error || '');
    if (!raw) return fallback;
    try {
      const parsed = JSON.parse(raw);
      if (parsed) {
        if (typeof parsed === 'string') return parsed;
        if (parsed.message) return parsed.message;
        if (parsed.error) return parsed.error;
        if (parsed.detail) return parsed.detail;
      }
    } catch (e) {
      // raw 不是 JSON，原样返回
    }
    return raw || fallback;
  }

  function fmtTime(ts) {
    if (!ts) return '';
    try {
      const d = new Date(ts);
      if (isNaN(d.getTime())) return String(ts);
      return d.toLocaleString('zh-CN', { hour12: false });
    } catch (e) {
      return String(ts);
    }
  }

  function statusClass(status) {
    const s = String(status || '').toLowerCase();
    if (s === 'pending') return 'chip-pending';
    if (s === 'active' || s === 'completed') return 'chip-good';
    if (s === 'suspended' || s === 'failed' || s === 'cancelled') return 'chip-bad';
    return '';
  }

  function formatSize(size) {
    if (size === undefined || size === null) return '';
    const n = Number(size);
    if (isNaN(n)) return String(size);
    if (n < 1024) return n + ' B';
    if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB';
    return (n / 1024 / 1024).toFixed(1) + ' MB';
  }

  function suffixForContentType(ct) {
    switch (ct) {
      case 'text/plain': return '.txt';
      case 'application/json': return '.json';
      case 'text/markdown': return '.md';
      case 'text/csv': return '.csv';
      default: return '';
    }
  }

  function extractBase64(res) {
    if (typeof res === 'string') return res;
    if (res && typeof res.data === 'string') return res.data;
    if (res && typeof res.content === 'string') return res.content;
    return null;
  }

  function base64ToBytes(base64) {
    const binary = atob(base64);
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i++) {
      bytes[i] = binary.charCodeAt(i);
    }
    return bytes;
  }

  function getPayloadText(payload) {
    if (payload == null) return '';
    if (typeof payload === 'string') {
      try {
        const parsed = JSON.parse(payload);
        if (parsed && typeof parsed === 'object' && 'text' in parsed) {
          return parsed.text;
        }
        return payload;
      } catch (e) {
        return payload;
      }
    }
    if (typeof payload === 'object') {
      if ('text' in payload) return payload.text;
      try {
        return JSON.stringify(payload);
      } catch (e) {
        return String(payload);
      }
    }
    return String(payload);
  }

  function showSettingsMissing() {
    el('settingsMissing').style.display = 'flex';
    el('app').style.display = 'none';
  }

  function showApp() {
    el('settingsMissing').style.display = 'none';
    el('app').style.display = 'block';
  }

  function showGlobalError(msg) {
    const bar = el('globalError');
    bar.textContent = msg || '';
    bar.style.display = msg ? 'block' : 'none';
  }

  function showToast(msg) {
    const t = el('toast');
    t.textContent = msg;
    t.style.display = 'block';
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { t.style.display = 'none'; }, 3000);
  }

  function setStale(isStale) {
    el('staleBadge').style.display = isStale ? 'inline-block' : 'none';
  }

  function openSettings() {
    if (chrome.runtime && chrome.runtime.openOptionsPage) {
      chrome.runtime.openOptionsPage();
    } else {
      chrome.tabs.create({ url: 'options.html' });
    }
  }

  function renderTaskHeader(task) {
    el('taskTitle').textContent = task.title || '(无标题)';
    el('taskAgent').textContent = task.agent_id || '';
    const statusEl = el('taskStatusChip');
    statusEl.textContent = task.status || '';
    statusEl.className = 'chip ' + statusClass(task.status);
    el('taskAttemptCount').textContent =
      task.attempt_count !== undefined && task.attempt_count !== null ? String(task.attempt_count) : '0';
    const failureEl = el('taskFailureReason');
    if (task.failure_reason) {
      failureEl.textContent = '失败原因：' + task.failure_reason;
      failureEl.style.display = 'block';
    } else {
      failureEl.style.display = 'none';
    }
    el('taskCreatedAt').textContent = fmtTime(task.created_at);
    el('retryBtn').style.display = String(task.status || '').toLowerCase() === 'failed' ? 'inline-block' : 'none';
    // 转交要求源任务已完成 (Hub 未完成会 400); 已取消/已完成的任务不可再取消。
    const statusLower = String(task.status || '').toLowerCase();
    el('relayBtn').disabled = statusLower !== 'completed';
    el('cancelBtn').disabled = statusLower === 'cancelled' || statusLower === 'completed';
  }

  function renderMessages(list) {
    const container = el('messagesList');
    if (!list || list.length === 0) {
      container.innerHTML = '<div class="empty-state">暂无消息</div>';
      return;
    }
    container.innerHTML = list
      .map((msg) => {
        const recipient = msg.recipient_agent_id ? escapeHtml(msg.recipient_agent_id) : '全部';
        const sender = escapeHtml(msg.sender_agent_id || '');
        const eventType = escapeHtml(msg.event_type || '');
        const time = escapeHtml(fmtTime(msg.created_at));
        const text = escapeHtml(getPayloadText(msg.payload));
        const receiptBadge = msg.receipt ? '<span class="receipt-badge">已回执</span>' : '';
        // 会话渲染 (§4.4): 推理过程 / 结果等 text 以外的字段按 Hub 返回原样逐项列出,
        // 不猜键名; 步骤数 / 时长 Hub 未定义, agent 消息显示"未知"。
        const p = msg.payload;
        const extras = p && typeof p === 'object' && 'text' in p
          ? Object.entries(p).filter(([k]) => k !== 'text')
          : [];
        const extrasHtml = extras
          .map(([k, v]) => '<div class="message-extra">' + escapeHtml(k) + ': '
            + escapeHtml(typeof v === 'string' ? v : JSON.stringify(v)) + '</div>')
          .join('');
        const fromUser = msg.sender_agent_id === 'console';
        const unknownHtml = !fromUser && !extras.length
          ? '<div class="message-extra">步骤数 · 时长: 未知</div>'
          : '';
        return (
          '<div class="message-item">' +
          '<div class="message-meta">' +
          '<span class="message-route">' + sender + ' → ' + recipient + '</span>' +
          '<span class="message-event">' + eventType + '</span>' +
          '<span class="message-time">' + time + '</span>' +
          receiptBadge +
          '</div>' +
          '<div class="message-body">' + text + '</div>' +
          extrasHtml +
          unknownHtml +
          '</div>'
        );
      })
      .join('');
  }

  // 派发记录: 本任务 agent 派出去的任务 (GET /tasks 按 created_by_agent_id), 以 Hub 返回为准。
  async function refreshDispatch() {
    const container = el('dispatchList');
    if (!container || !currentTask) return;
    try {
      const list = unwrapList(await client.listTasks())
        .filter((t) => t.created_by_agent_id && t.created_by_agent_id === currentTask.agent_id);
      list.sort((a, b) => new Date(b.created_at || 0) - new Date(a.created_at || 0));
      container.innerHTML = list.length
        ? list.map((t) => '<div class="message-item"><div class="message-body">'
            + escapeHtml('派发 ' + (t.agent_id || '-') + ' · ' + (t.title || '') + ' #'
              + (t.task_id || t.id || '') + ' · ' + (t.status || '未知'))
            + '</div></div>').join('')
        : '<div class="empty-state">暂无派发记录</div>';
    } catch (e) {
      container.innerHTML = '<div class="empty-state">派发记录加载失败</div>';
    }
  }

  function setPollBadge(on) {
    const badge = el('pollBadge');
    if (badge) badge.style.display = on ? 'inline-block' : 'none';
  }

  async function renderArtifacts(list) {
    const container = el('artifactsList');
    if (!list || list.length === 0) {
      container.innerHTML = '<div class="empty-state">暂无产出物</div>';
      return;
    }
    container.innerHTML = list
      .map((a) => {
        const id = a.id;
        const status = a.status || '';
        const isCompleted = String(status).toUpperCase() === 'COMPLETED';
        const viewable = isCompleted && VIEWABLE_TYPES.includes(a.content_type);
        let actions = '';
        if (isCompleted) {
          if (viewable) {
            actions +=
              '<button class="btn-secondary artifact-view-btn" data-id="' +
              escapeHtml(id) +
              '">查看</button>';
          }
          actions +=
            '<button class="btn-secondary artifact-download-btn" data-id="' +
            escapeHtml(id) +
            '">下载</button>';
        }
        return (
          '<div class="artifact-row">' +
          '<div class="artifact-info">' +
          '<div class="artifact-id">' + escapeHtml(id) + '</div>' +
          '<div class="artifact-meta">' +
          '<span>' + escapeHtml(a.content_type || '') + '</span>' +
          '<span>' + escapeHtml(formatSize(a.size)) + '</span>' +
          '<span class="artifact-sha">' + escapeHtml(a.sha256 || '') + '</span>' +
          '<span class="chip ' + statusClass(status) + '">' + escapeHtml(status) + '</span>' +
          '</div>' +
          '</div>' +
          '<div class="artifact-actions">' + actions + '</div>' +
          '</div>'
        );
      })
      .join('');
    container.querySelectorAll('.artifact-view-btn').forEach((btn) => {
      btn.addEventListener('click', () => onViewArtifact(btn.getAttribute('data-id')));
    });
    container.querySelectorAll('.artifact-download-btn').forEach((btn) => {
      btn.addEventListener('click', () => onDownloadArtifact(btn.getAttribute('data-id')));
    });
  }

  function findArtifactMeta(artifactId) {
    return artifactsCache.find((a) => String(a.id) === String(artifactId));
  }

  async function refreshArtifacts() {
    const container = el('artifactsList');
    try {
      const res = await client.listTaskArtifacts(taskId);
      const list = unwrapList(res);
      artifactsCache = list;
      await renderArtifacts(list);
    } catch (e) {
      container.innerHTML = '<div class="empty-state">产出物加载失败</div>';
    }
  }

  async function refreshMessagesOnly() {
    try {
      const res = await client.listTaskMessages(taskId);
      const list = unwrapList(res);
      list.sort((a, b) => new Date(a.created_at) - new Date(b.created_at));
      renderMessages(list);
    } catch (e) {
      // 轮询会重试，这里忽略
    }
  }

  async function refreshAll(isInitial) {
    let taskOk = false;
    let msgOk = false;
    try {
      const task = await client.getTask(taskId);
      currentTask = task;
      renderTaskHeader(task);
      taskOk = true;
    } catch (e) {
      // 保留旧数据
    }
    try {
      const res = await client.listTaskMessages(taskId);
      const list = unwrapList(res);
      list.sort((a, b) => new Date(a.created_at) - new Date(b.created_at));
      renderMessages(list);
      msgOk = true;
    } catch (e) {
      // 保留旧数据
    }
    if (isInitial) {
      await refreshArtifacts();
    }
    await refreshDispatch();
    setStale(!(taskOk && msgOk));
  }

  function startPolling() {
    // 改为事件驱动后, 定时轮询仅作回退: 只有 SSE 断开超阈值时才跑 30s 轮询。
    stopPolling();
    if (!fallbackDue) return;
    fallbackPolling = true;
    setPollBadge(true);
    pollTimer = setInterval(() => {
      refreshAll(false);
    }, FALLBACK_POLL_INTERVAL_MS);
  }

  function stopPolling() {
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
    if (fallbackTimer) {
      clearTimeout(fallbackTimer);
      fallbackTimer = null;
    }
    fallbackPolling = false;
    setPollBadge(false);
  }

  // PR #51 P2-7: 重连回放最多 500 帧, 原先每帧一次 refreshAll, 造成数百次
  // 重复 REST 读与重叠渲染。改为 300ms 尾随防抖 + 单飞: 一批事件只刷一次;
  // 刷新进行中再来事件则只记一笔, 当前刷新结束后补刷一次。resync / 产出物
  // 事件需要连产出物一起刷, 这个标记在合并期内保持。
  const EVENT_REFRESH_DEBOUNCE_MS = 300;
  let eventRefreshTimer = null;
  let eventRefreshRunning = false;
  let eventRefreshPending = false;
  let eventRefreshFull = false;

  function scheduleEventRefresh(full) {
    if (full) eventRefreshFull = true;
    if (eventRefreshRunning) {
      eventRefreshPending = true;
      return;
    }
    if (eventRefreshTimer) clearTimeout(eventRefreshTimer);
    eventRefreshTimer = setTimeout(runEventRefresh, EVENT_REFRESH_DEBOUNCE_MS);
  }

  async function runEventRefresh() {
    eventRefreshTimer = null;
    eventRefreshRunning = true;
    const full = eventRefreshFull;
    eventRefreshFull = false;
    try {
      await refreshAll(full);
    } finally {
      eventRefreshRunning = false;
      if (eventRefreshPending) {
        eventRefreshPending = false;
        scheduleEventRefresh(false);
      }
    }
  }

  function handleHubEvent(event) {
    // 本连接已按 tasks=<本任务> 过滤: 任何事件都说明本任务有新动态。
    // resync 表示游标超出保留窗口, 全量刷新一次 (含产出物)。
    const type = event && event.type ? String(event.type) : '';
    scheduleEventRefresh(type === 'resync');
  }

  function handleStreamStatus(status) {
    streamLive = status === 'connected';
    if (streamLive) {
      fallbackDue = false;
      if (fallbackTimer) {
        clearTimeout(fallbackTimer);
        fallbackTimer = null;
      }
      stopPolling();
      return;
    }
    // disconnected / error: 30s 内恢复就不打扰用户; 超时仍未恢复才启用轮询回退。
    // PR #51 P2-6: 截止时间从首次断开算起, 直到流重连 (connected 分支清掉);
    // 反复 disconnected/connecting 不重启定时器, 回退不会被退避拖到 ~60s。
    if (fallbackDue || fallbackTimer) return;
    fallbackTimer = setTimeout(() => {
      fallbackTimer = null;
      if (!streamLive) {
        fallbackDue = true;
        startPolling();
      }
    }, STREAM_FALLBACK_AFTER_MS);
  }

  function startEventStream(baseUrl, apiKey) {
    if (eventStream || !baseUrl || !apiKey) return;
    eventStream = new EventStream({
      baseUrl,
      apiKey,
      tasks: [taskId],
      onEvent: handleHubEvent,
      onStatus: handleStreamStatus,
    });
    // PR #51 P2-4: init() 里快照先于建流; since=0 从头回放本任务事件,
    // 补上快照之后、订阅生效之前的空窗 (回放由 scheduleRefresh 合并)。
    eventStream.connect(undefined, { since: 0 });
  }

  function stopEventStream() {
    if (eventStream) {
      eventStream.disconnect();
      eventStream = null;
    }
    streamLive = false;
    fallbackDue = false;
  }

  async function onSend() {
    const input = el('composeInput');
    const text = input.value.trim();
    const errorEl = el('composeError');
    errorEl.textContent = '';
    errorEl.style.display = 'none';
    if (!text) return;
    if (!currentTask) {
      errorEl.textContent = '任务信息尚未加载完成，请稍后再试';
      errorEl.style.display = 'block';
      return;
    }
    el('sendBtn').disabled = true;
    try {
      await client.sendTaskMessage(taskId, {
        sender_agent_id: 'console',
        recipient_agent_id: currentTask.agent_id,
        event_type: 'task.message',
        payload: { text: text },
      });
      input.value = '';
      await refreshMessagesOnly();
    } catch (e) {
      errorEl.textContent = extractErrorMessage(e, '发送失败');
      errorEl.style.display = 'block';
    } finally {
      el('sendBtn').disabled = false;
    }
  }

  async function onCancel() {
    if (!confirm('确定要取消该任务吗？')) return;
    showGlobalError('');
    try {
      await client.setTaskStatus(taskId, { status: 'cancelled' });
      await refreshAll(false);
    } catch (e) {
      showGlobalError(extractErrorMessage(e, '取消任务失败'));
    }
  }

  async function onRetry() {
    showGlobalError('');
    try {
      await client.setTaskStatus(taskId, { status: 'submitted' });
      await refreshAll(false);
    } catch (e) {
      showGlobalError(extractErrorMessage(e, '重试任务失败'));
    }
  }

  async function openRelayModal() {
    el('relayError').textContent = '';
    el('relayError').style.display = 'none';
    el('relayTitle').value = '';
    el('relayTaskClass').value = '';
    el('relayAgent').innerHTML = '<option value="">加载中…</option>';
    el('relayModal').style.display = 'flex';
    try {
      const res = await client.listAgents();
      const agents = unwrapList(res).filter(
        (a) => String(a.status || '').toLowerCase() === 'active'
      );
      if (!agents.length) {
        el('relayAgent').innerHTML = '<option value="">暂无可选 Agent</option>';
        return;
      }
      el('relayAgent').innerHTML = agents
        .map((a) => {
          const id = a.id || a.agent_id || '';
          const name = a.name || id;
          return '<option value="' + escapeHtml(id) + '">' + escapeHtml(name) + '</option>';
        })
        .join('');
    } catch (e) {
      el('relayAgent').innerHTML = '<option value="">加载失败</option>';
      el('relayError').textContent = extractErrorMessage(e, 'Agent 列表加载失败');
      el('relayError').style.display = 'block';
    }
  }

  function closeRelayModal() {
    el('relayModal').style.display = 'none';
  }

  async function onRelayConfirm() {
    const agentId = el('relayAgent').value;
    const title = el('relayTitle').value.trim();
    const taskClass = el('relayTaskClass').value;
    const errorEl = el('relayError');
    errorEl.textContent = '';
    errorEl.style.display = 'none';
    if (!agentId) {
      errorEl.textContent = '请选择目标 Agent';
      errorEl.style.display = 'block';
      return;
    }
    const body = { agent_id: agentId };
    if (title) body.title = title;
    if (taskClass) body.task_class = taskClass;
    el('relayConfirmBtn').disabled = true;
    try {
      await client.relayTask(taskId, body);
      closeRelayModal();
      await refreshAll(false);
      showToast('已转交');
    } catch (e) {
      errorEl.textContent = extractErrorMessage(e, '转交失败');
      errorEl.style.display = 'block';
    } finally {
      el('relayConfirmBtn').disabled = false;
    }
  }

  async function onViewArtifact(artifactId) {
    showGlobalError('');
    try {
      const res = await client.readTaskArtifact(taskId, artifactId);
      const base64 = extractBase64(res);
      if (!base64) throw new Error('产出物内容为空');
      const bytes = base64ToBytes(base64);
      const text = new TextDecoder('utf-8').decode(bytes);
      const meta = findArtifactMeta(artifactId);
      let display = text;
      if (meta && meta.content_type === 'application/json') {
        try {
          display = JSON.stringify(JSON.parse(text), null, 2);
        } catch (e) {
          display = text;
        }
      }
      el('artifactViewerContent').textContent = display;
      el('artifactViewer').style.display = 'flex';
    } catch (e) {
      showGlobalError(extractErrorMessage(e, '查看产出物失败'));
    }
  }

  function closeArtifactViewer() {
    el('artifactViewer').style.display = 'none';
  }

  async function onDownloadArtifact(artifactId) {
    showGlobalError('');
    try {
      const res = await client.readTaskArtifact(taskId, artifactId);
      const base64 = extractBase64(res);
      if (!base64) throw new Error('产出物内容为空');
      const meta = findArtifactMeta(artifactId);
      const bytes = base64ToBytes(base64);
      const blob = new Blob([bytes], { type: (meta && meta.content_type) || 'application/octet-stream' });
      const url = URL.createObjectURL(blob);
      const suffix = meta ? suffixForContentType(meta.content_type) : '';
      const filename = artifactId + suffix;
      chrome.downloads.download({ url: url, filename: filename, saveAs: false }, () => {
        setTimeout(() => URL.revokeObjectURL(url), 10000);
      });
    } catch (e) {
      showGlobalError(extractErrorMessage(e, '下载产出物失败'));
    }
  }

  async function init() {
    if (!taskId) {
      showApp();
      showGlobalError('缺少任务 ID 参数');
      return;
    }
    let settings = null;
    try {
      settings = await getSettings();
    } catch (e) {
      settings = null;
    }
    if (!settings || !settings.hubUrl || !settings.apiKey) {
      showSettingsMissing();
      el('openSettingsBtn').addEventListener('click', openSettings);
      return;
    }
    showApp();
    client = new HubClient({ baseUrl: settings.hubUrl, apiKey: settings.apiKey });
    el('sendBtn').addEventListener('click', onSend);
    el('relayBtn').addEventListener('click', openRelayModal);
    el('cancelBtn').addEventListener('click', onCancel);
    el('retryBtn').addEventListener('click', onRetry);
    el('relayConfirmBtn').addEventListener('click', onRelayConfirm);
    el('relayCancelBtn').addEventListener('click', closeRelayModal);
    el('artifactViewerClose').addEventListener('click', closeArtifactViewer);
    await refreshAll(true);
    startEventStream(settings.hubUrl, settings.apiKey);
    startPolling();
    window.addEventListener('unload', () => {
      if (eventRefreshTimer) clearTimeout(eventRefreshTimer);
      stopPolling();
      stopEventStream();
    });
  }

  document.addEventListener('DOMContentLoaded', init);
})();
