import { getSettings, getPrefs, savePrefs, resetPrefs } from './storage.js';
import { HubClient } from './api.js';
import { EventStream } from './events.js';

const unconfiguredEl = document.getElementById('unconfigured');
const mainEl = document.getElementById('main');
const openSettingsBtn = document.getElementById('openSettingsBtn');
const tabButtons = document.querySelectorAll('.tab-btn');
const tabPanels = document.querySelectorAll('.tab-panel');
const agentsListEl = document.querySelector('[data-list="agents"]');
const connectorsListEl = document.querySelector('[data-list="connectors"]');
const tasksListEl = document.querySelector('[data-list="tasks"]');
const connectorModal = document.getElementById('connectorModal');
const connectorForm = document.getElementById('connectorForm');
const newConnectorBtn = document.getElementById('newConnectorBtn');
const taskModal = document.getElementById('taskModal');
const taskForm = document.getElementById('taskForm');
const newTaskBtn = document.getElementById('newTaskBtn');
const taskAgentSelect = taskForm.querySelector('select[name="agent_id"]');
const approvalsListEl = document.querySelector('[data-list="approvals"]');
const approvalFilterChipsEl = document.querySelector('[data-filter-chips="approvals"]');
const budgetEventsListEl = document.querySelector('[data-list="budgetEvents"]');
const budgetLimitInput = document.getElementById('budgetLimitInput');
const saveBudgetLimitBtn = document.getElementById('saveBudgetLimitBtn');

// 定样 v3 新增的界面元素。
const mainSlotEl = document.getElementById('mainSlot');
const agentSummaryEl = document.getElementById('agentSummary');
const agentSearchEl = document.getElementById('agentSearch');
const ctxMenuEl = document.getElementById('ctxMenu');
const hubAddressEl = document.getElementById('hubAddress');
const sseBtn = document.getElementById('sseBtn');
const pollBadgeEl = document.getElementById('pollBadge');
const paletteBtn = document.getElementById('paletteBtn');
const refreshBtn = document.getElementById('refreshBtn');
const settingsBtn = document.getElementById('settingsBtn');
const userBtn = document.getElementById('userBtn');
const convViewEl = document.getElementById('convView');
const convHeaderEl = document.getElementById('convHeader');
const convTaskEl = document.getElementById('convTask');
const convMessagesEl = document.getElementById('convMessages');
const convDispatchEl = document.getElementById('convDispatch');
const convDispatchCountEl = document.getElementById('convDispatchCount');
const convDispatchListEl = document.getElementById('convDispatchList');
const convInputEl = document.getElementById('convInput');
const convSendBtn = document.getElementById('convSendBtn');
const convStopBtn = document.getElementById('convStopBtn');
const convFileBtn = document.getElementById('convFileBtn');
const convFileInput = document.getElementById('convFileInput');
const settingsViewEl = document.getElementById('settingsView');
const settingsBodyEl = document.getElementById('settingsBody');
const settingsDoneBtn = document.getElementById('settingsDoneBtn');
const settingsResetBtn = document.getElementById('settingsResetBtn');
const updateModalEl = document.getElementById('updateModal');
const updateTitleEl = document.getElementById('updateTitle');
const updateNotesEl = document.getElementById('updateNotes');
const updateStatusEl = document.getElementById('updateStatus');
const updateDownloadBtn = document.getElementById('updateDownloadBtn');
const updateLaterBtn = document.getElementById('updateLaterBtn');
const paletteModalEl = document.getElementById('paletteModal');
const paletteInputEl = document.getElementById('paletteInput');
const paletteListEl = document.getElementById('paletteList');

// §4.9: 短间隔轮询全部删除; 只在 SSE 断开超 30s 后以 30s 间隔降级轮询, UI 标"离线-轮询中"。
const FALLBACK_POLL_INTERVAL_MS = 30000;
const TAB_NAMES = ['agents', 'connectors', 'tasks', 'approvals', 'budgets'];

let hubUrl = '';
let prefs = null;
let agentQuery = '';
const subscriptionVendor = new Map();
const subscriptionLookedUp = new Set();
const subscriptionDetail = { id: null, html: '' };
const refreshDebounce = {};
// 真实 SSE 状态 (来自 events.js 的 onStatus)。
let streamStatus = 'connecting';

let hub = null;
let tenantId = null;
let activeTab = 'agents';
let pollTimer = null;
let approvalFilter = 'all';

// 实时推送: 一条 SSE 常驻连接推全租户事件, 各 tab 按事件类型刷新;
// 定时轮询只在 SSE 断开超过阈值未恢复时才启用 (回退)。
let eventStream = null;
let streamLive = false;
let fallbackTimer = null;
let fallbackPolling = false;
let fallbackDue = false;
const STREAM_FALLBACK_AFTER_MS = 30000;

const dataCache = {
  agents: [],
  connectors: [],
  tasks: [],
  approvals: [],
  budgetSummary: null,
  budgetEvents: [],
};

const expandedApproval = { id: null };
const pendingBudgetLimit = { cents: null, approvalId: null, status: null, visible: true };

function toArray(res) {
  if (Array.isArray(res)) return res;
  if (res && Array.isArray(res.items)) return res.items;
  return [];
}

function escapeHtml(str) {
  return String(str ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function errMsg(e) {
  return e && e.message ? e.message : String(e);
}

function errStatus(e) {
  if (!e) return null;
  if (typeof e.status === 'number') return e.status;
  if (typeof e.statusCode === 'number') return e.statusCode;
  return null;
}

function showError(panelName, message) {
  const el = document.querySelector(`[data-error="${panelName}"]`);
  if (!el) return;
  el.textContent = message;
  el.classList.remove('hidden');
}

function clearError(panelName) {
  const el = document.querySelector(`[data-error="${panelName}"]`);
  if (!el) return;
  el.textContent = '';
  el.classList.add('hidden');
}

function showSuccess(panelName, message) {
  const el = document.querySelector(`[data-success="${panelName}"]`);
  if (!el) return;
  el.textContent = message;
  el.classList.remove('hidden');
}

function clearSuccess(panelName) {
  const el = document.querySelector(`[data-success="${panelName}"]`);
  if (!el) return;
  el.textContent = '';
  el.classList.add('hidden');
}

function statusChipHtml(status) {
  const raw = (status ?? '').toString();
  const lower = raw.toLowerCase();
  let cls = 'chip-default';
  if (lower === 'pending') cls = 'chip-pending';
  else if (lower === 'active' || lower === 'granted') cls = 'chip-active';
  else if (lower === 'suspended' || lower === 'failed' || lower === 'denied') cls = 'chip-danger';
  return `<span class="chip ${cls}">${escapeHtml(raw || '-')}</span>`;
}

function isConnectorEnabled(conn) {
  if (typeof conn.enabled === 'boolean') return conn.enabled;
  if (typeof conn.is_enabled === 'boolean') return conn.is_enabled;
  const status = (conn.status ?? '').toString().toLowerCase();
  return status === 'enabled' || status === 'active';
}

function centsToDollarsStr(cents) {
  const num = Number(cents ?? 0) / 100;
  return `$${num.toFixed(2)}`;
}

function nullableCentsToDollarsStr(cents) {
  if (cents === null || cents === undefined) return '未设置';
  const num = Number(cents) / 100;
  return `$${num.toFixed(2)}`;
}

function approvalStatusLabel(status) {
  const lower = (status ?? '').toString().toLowerCase();
  if (lower === 'pending') return '待处理';
  if (lower === 'granted') return '已批准';
  if (lower === 'denied') return '已拒绝';
  return (status ?? '-').toString();
}

/* ---------------- Agents: 大圆主聊 + 联系人列表 (§4.2 / §4.3) ---------------- */

// vendor 值 -> 本地官方 logo (§4.14); 大圆 / 列表 / 会话头全走这张表。
const VENDOR_LOGOS = {
  muse: 'icons/vendor/logo-muse.png',
  claude: 'icons/vendor/logo-claude.png',
  gemini: 'icons/vendor/logo-gemini.png',
  chatgpt: 'icons/vendor/logo-chatgpt.png',
  grok: 'icons/vendor/logo-grok.png',
  cue: 'icons/vendor/logo-cue.png',
};
const DEFAULT_MAIN_SLOT = 'muse';
const DEFAULT_MAIN_SLOT_ROLE = '总协调 · 主脑';
const AGENT_LOAD_LIMIT = 5;
const STATE_LABELS = { running: '运行中', idle: '空闲', waiting: '等批准', offline: '离线' };
const ICON_BACK = '<svg viewBox="0 0 24 24"><path d="M15 18l-6-6 6-6"/></svg>';

function agentIdOf(agent) {
  return (agent && (agent.agent_id ?? agent.id)) || '';
}

function taskIdOf(task) {
  return (task && (task.task_id ?? task.id)) || '';
}

function isPendingApproval(a) {
  return String((a && a.status) ?? '').toLowerCase() === 'pending';
}

function mainSlotId() {
  return (prefs && prefs.mainSlotAgentId) || DEFAULT_MAIN_SLOT;
}

// 本地厂商映射优先, 没有时用订阅记录的 vendor 补位 (Hub 的 agent 记录无 vendor 字段)。
function vendorFor(id) {
  const local = prefs && prefs.vendorMap ? prefs.vendorMap[id] : null;
  const v = local || subscriptionVendor.get(id);
  return v ? String(v).toLowerCase() : null;
}

// Hub 无 role 字段; 插件没有注册入口, 取不到角色时显示"角色未知"。
function roleFor(id) {
  if (id === DEFAULT_MAIN_SLOT) return DEFAULT_MAIN_SLOT_ROLE;
  return '角色未知';
}

function workingTasksOf(id) {
  return dataCache.tasks.filter((t) => t.agent_id === id && String(t.status ?? '').toLowerCase() === 'working');
}

// 四种状态派生 (§4.3), 只用 GET /agents、/tasks、/approvals。
function deriveAgentState(agent) {
  const id = agentIdOf(agent);
  const status = String(agent.status ?? '').toLowerCase();
  if (status === 'suspended') return 'offline';
  const waiting = dataCache.approvals.some((a) => isPendingApproval(a) && a.target === id);
  if (status === 'pending' || waiting) return 'waiting';
  if (status !== 'active') return 'offline';
  return workingTasksOf(id).length ? 'running' : 'idle';
}

function agentStatusLine(agent, state) {
  const id = agentIdOf(agent);
  if (state === 'running') {
    const t = workingTasksOf(id)[0];
    return `正在做: ${t.title || taskIdOf(t)}`;
  }
  if (state === 'waiting') {
    const a = dataCache.approvals.find((x) => isPendingApproval(x) && x.target === id);
    return a ? `等批准: ${a.operation ?? '-'}` : '等批准: 成员准入';
  }
  if (state === 'offline') {
    return String(agent.status ?? '').toLowerCase() === 'suspended' ? '已暂停' : '离线';
  }
  return '空闲';
}

function stateBadgeHtml(state) {
  return `<span class="state-badge state-${state}"><span class="dot"></span>${STATE_LABELS[state]}</span>`;
}

function initialsFor(name) {
  const t = String(name ?? '').trim();
  if (!t) return '?';
  const latin = t.replace(/[^A-Za-z0-9]/g, '');
  return latin ? latin.slice(0, 2).toUpperCase() : Array.from(t)[0];
}

// 头像单一渲染路径: 字母圆垫底, logo 盖在上面; 失败先重试一次, 再失败才隐藏 logo 露字母, 不删图。
function avatarHtml(vendor, name, size) {
  const src = vendor ? VENDOR_LOGOS[vendor] : null;
  const img = src
    ? `<img class="avatar-img" src="${escapeHtml(src)}" data-src="${escapeHtml(src)}" data-retry="0" alt="" />`
    : '';
  return `<span class="avatar avatar-${size}"><span class="avatar-letters">${escapeHtml(initialsFor(name))}</span>${img}</span>`;
}

function handleAvatarError(e) {
  const img = e.target;
  if (!(img instanceof HTMLImageElement) || !img.classList.contains('avatar-img')) return;
  if (img.dataset.retry === '0') {
    img.dataset.retry = '1';
    setTimeout(() => { img.src = `${img.dataset.src}?retry=1`; }, 300);
  } else {
    img.classList.add('avatar-failed');
  }
}

function renderMainSlot() {
  if (!mainSlotEl) return;
  const id = mainSlotId();
  const agent = dataCache.agents.find((a) => agentIdOf(a) === id) || null;
  const name = agent ? (agent.name || id) : id;
  mainSlotEl.disabled = !agent;
  mainSlotEl.dataset.id = id;
  mainSlotEl.title = agent ? `打开与 ${name} 的会话` : `主聊成员 ${id} 尚未在 Hub 注册`;
  mainSlotEl.innerHTML = `
${avatarHtml(vendorFor(id), name, 'xl')}
<span class="main-slot-name" title="${escapeHtml(name)}">${escapeHtml(name)}</span>
<span class="main-slot-role">${escapeHtml(agent ? roleFor(id) : '未注册')}</span>
${agent ? stateBadgeHtml(deriveAgentState(agent)) : ''}
`;
}

function renderAgentSummary() {
  if (!agentSummaryEl) return;
  const counts = { running: 0, idle: 0, waiting: 0, offline: 0 };
  dataCache.agents.forEach((a) => { counts[deriveAgentState(a)] += 1; });
  const text = `${counts.running} 运行中 · ${counts.idle} 空闲 · ${counts.waiting} 等批准 · ${counts.offline} 离线`;
  agentSummaryEl.textContent = text;
  agentSummaryEl.title = text;
}

function memberRowHtml(agent) {
  const id = agentIdOf(agent);
  const name = agent.name || id;
  const state = deriveAgentState(agent);
  const role = roleFor(id);
  const line = agentStatusLine(agent, state);
  const load = workingTasksOf(id).length;
  const pct = Math.min(100, Math.round((load / AGENT_LOAD_LIMIT) * 100));
  return `
<div class="member-row" data-action="open-conv" data-id="${escapeHtml(id)}" tabindex="0">
${avatarHtml(vendorFor(id), name, 'md')}
<div class="member-main">
<div class="member-top"><span class="member-name" title="${escapeHtml(name)}">${escapeHtml(name)}</span>${stateBadgeHtml(state)}</div>
<div class="member-sub" title="${escapeHtml(role)}">${escapeHtml(role)}</div>
<div class="member-sub" title="${escapeHtml(line)}">${escapeHtml(line)}</div>
<div class="load-bar" title="当前负载 ${load} / ${AGENT_LOAD_LIMIT}"><span style="width:${pct}%"></span></div>
</div>
</div>
`;
}

function renderAgents() {
  if (!agentsListEl) return;
  renderMainSlot();
  renderAgentSummary();
  const slot = mainSlotId();
  const q = agentQuery.trim().toLowerCase();
  const list = dataCache.agents
    .filter((a) => agentIdOf(a) !== slot)
    .filter((a) => {
      if (!q) return true;
      const id = agentIdOf(a);
      return [a.name, id, roleFor(id)].some((s) => String(s ?? '').toLowerCase().includes(q));
    });
  if (!list.length) {
    agentsListEl.innerHTML = `<p class="placeholder">${q ? '没有匹配的成员' : '暂无其他成员'}</p>`;
    return;
  }
  agentsListEl.innerHTML = list.map(memberRowHtml).join('');
}

// 订阅记录补位 vendor: 无记录时 200 + subscription null, 不当 404。
async function fillSubscriptionVendors() {
  for (const agent of dataCache.agents) {
    const id = agentIdOf(agent);
    if (!id || (prefs && prefs.vendorMap && prefs.vendorMap[id]) || subscriptionLookedUp.has(id)) continue;
    subscriptionLookedUp.add(id);
    try {
      const res = await hub.getAgentSubscription(id);
      const vendor = res && res.subscription ? res.subscription.vendor : null;
      if (vendor) {
        subscriptionVendor.set(id, vendor);
        renderAgents();
      }
    } catch (e) {
      // 取不到订阅就保持字母圆。
    }
  }
}

// 成员列表的四种状态依赖任务与审批: 三个接口一起取。
async function refreshAgents() {
  try {
    const [agents, tasks, approvals] = await Promise.all([
      hub.listAgents(),
      hub.listTasks(),
      hub.listApprovals(),
    ]);
    dataCache.agents = toArray(agents);
    dataCache.tasks = toArray(tasks);
    dataCache.approvals = toArray(approvals);
    clearError('agents');
    renderAgents();
    updateApprovalsTabLabel();
    fillSubscriptionVendors();
    if (conv.agentId) refreshConversation();
  } catch (e) {
    showError('agents', `加载成员列表失败: ${errMsg(e)}`);
  }
}

async function setMainSlot(id) {
  if (!id) return;
  prefs = await savePrefs({ mainSlotAgentId: id });
  renderAgents();
}

function showMemberMenu(id, x, y) {
  ctxMenuEl.dataset.id = id;
  ctxMenuEl.classList.remove('hidden');
  const rect = ctxMenuEl.getBoundingClientRect();
  ctxMenuEl.style.left = `${Math.max(4, Math.min(x, window.innerWidth - rect.width - 4))}px`;
  ctxMenuEl.style.top = `${Math.max(4, Math.min(y, window.innerHeight - rect.height - 4))}px`;
}

function hideMemberMenu() {
  ctxMenuEl.classList.add('hidden');
}

/* ---------------- 会话 (§4.4, 420px 排布) ---------------- */

const conv = { agentId: null, taskId: null, sending: false, uploading: false };

function currentTaskFor(id) {
  const list = dataCache.tasks.filter((t) => t.agent_id === id
    && ['working', 'submitted'].includes(String(t.status ?? '').toLowerCase()));
  list.sort((a, b) => new Date(b.created_at || 0) - new Date(a.created_at || 0));
  return list[0] || null;
}

function taskStatusLabel(status) {
  const s = String(status ?? '').toLowerCase();
  if (s === 'submitted') return '待处理';
  if (s === 'working') return '进行中';
  if (s === 'completed') return '已完成';
  if (s === 'failed') return '失败';
  if (s === 'cancelled') return '已取消';
  return s || '未知';
}

// 正文取 payload.text; 推理过程 / 结果等其余字段按 Hub 返回原样列出, 不猜键名;
// 步骤数 / 时长 Hub 未定义, 显示"未知"。
function convMessageHtml(msg) {
  const fromUser = msg.sender_agent_id === 'console';
  const payload = msg.payload;
  const isObj = payload && typeof payload === 'object';
  const text = isObj ? payload.text : payload;
  const extras = isObj ? Object.entries(payload).filter(([k]) => k !== 'text') : [];
  const extrasHtml = extras.map(([k, v]) =>
    `<div class="bubble-extra">${escapeHtml(k)}: ${escapeHtml(typeof v === 'string' ? v : JSON.stringify(v))}</div>`).join('');
  const meta = `${fromUser ? '我' : (msg.sender_agent_id ?? '-')} · ${msg.event_type ?? '-'}`;
  return `
<div class="bubble ${fromUser ? 'bubble-user' : 'bubble-agent'}">
<div class="bubble-meta" title="${escapeHtml(`${meta} · ${msg.created_at ?? ''}`)}">${escapeHtml(meta)}</div>
${text !== undefined && text !== null && text !== '' ? `<div class="bubble-text">${escapeHtml(text)}</div>` : ''}
${extrasHtml}
${!fromUser && !extras.length ? '<div class="bubble-extra">步骤数 · 时长: 未知</div>' : ''}
</div>
`;
}

// 派发记录: 该 agent 派出去的任务 (GET /tasks 按 created_by_agent_id); 420px 下默认折叠。
function renderDispatchRecords(id) {
  const list = dataCache.tasks.filter((t) => t.created_by_agent_id === id);
  list.sort((a, b) => new Date(b.created_at || 0) - new Date(a.created_at || 0));
  convDispatchEl.classList.toggle('hidden', !list.length);
  convDispatchCountEl.textContent = `派发记录 (${list.length})`;
  convDispatchListEl.innerHTML = list.map((t) => {
    const line = `派发 ${t.agent_id ?? '-'} · ${t.title ?? ''} #${taskIdOf(t)} · ${taskStatusLabel(t.status)}`;
    return `<div class="dispatch-line" title="${escapeHtml(line)}">${escapeHtml(line)}</div>`;
  }).join('');
}

async function openConversation(id) {
  if (!id) return;
  conv.agentId = id;
  convViewEl.classList.remove('hidden');
  if (prefs && prefs.restoreLastSession) {
    prefs = await savePrefs({ lastConvAgentId: id });
  }
  await refreshConversation();
}

function closeConversation() {
  conv.agentId = null;
  conv.taskId = null;
  convViewEl.classList.add('hidden');
}

async function refreshConversation() {
  const id = conv.agentId;
  if (!id) return;
  const agent = dataCache.agents.find((a) => agentIdOf(a) === id);
  const name = agent ? (agent.name || id) : id;
  convHeaderEl.innerHTML = `
<button type="button" class="icon-btn" data-action="close-conv" title="返回">${ICON_BACK}</button>
${avatarHtml(vendorFor(id), name, 'md')}
<div class="conv-head-main">
<div class="member-name" title="${escapeHtml(name)}">${escapeHtml(name)}</div>
<div class="member-sub">${escapeHtml(roleFor(id))}</div>
</div>
${agent ? stateBadgeHtml(deriveAgentState(agent)) : ''}
`;
  const task = currentTaskFor(id);
  conv.taskId = task ? taskIdOf(task) : null;
  convTaskEl.textContent = task ? `当前任务: ${task.title || conv.taskId} · ${taskStatusLabel(task.status)}` : '';
  convTaskEl.title = task ? `${task.title ?? ''} #${conv.taskId}` : '';
  convInputEl.placeholder = `给 ${name} 发消息`;
  convStopBtn.disabled = !task;
  renderDispatchRecords(id);
  if (!task) {
    convMessagesEl.innerHTML = '<p class="placeholder">暂无进行中任务</p>';
    return;
  }
  try {
    const list = toArray(await hub.listTaskMessages(conv.taskId));
    if (conv.agentId !== id) return;
    list.sort((a, b) => new Date(a.created_at) - new Date(b.created_at));
    convMessagesEl.innerHTML = list.length ? list.map(convMessageHtml).join('') : '<p class="placeholder">暂无消息</p>';
    convMessagesEl.scrollTop = convMessagesEl.scrollHeight;
    clearError('conv');
  } catch (e) {
    showError('conv', `加载消息失败: ${errMsg(e)}`);
  }
}

// 没有当前任务: #k0v13z 一次调用派发 (body + 派发键, 超时/断网同键单次重试确认)。
// title 默认取 text 前 20 字符; 发文件时传入文件名作 title。返回 task 供上传使用。
async function dispatchFromConversation(text, titleSource) {
  const request = {
    agent_id: conv.agentId,
    title: Array.from(titleSource ?? text).slice(0, 20).join(''),
    task_class: 'REQUIRED',
    body: text,
    client_idempotency_key: crypto.randomUUID(),
  };
  let lastErr = null;
  for (let attempt = 0; attempt < 2; attempt++) {
    try {
      const task = await hub.createTask(request);
      return { ok: true, task };
    } catch (e) {
      lastErr = e;
      if (!(e && e.status === 0)) break;
    }
  }
  if (lastErr && lastErr.status === 0) {
    return { ok: false, message: '派发结果未知 (同一派发键可安全重试), 请稍后在任务列表确认' };
  }
  return { ok: false, message: `派发失败: ${errMsg(lastErr)}` };
}

// 新任务 / 新消息由 SSE 推来, 发完不手动刷新。
async function handleConvSend() {
  const text = convInputEl.value.trim();
  if (!text || conv.sending || conv.uploading || !conv.agentId) return;
  conv.sending = true;
  convSendBtn.disabled = true;
  clearError('conv');
  try {
    if (!conv.taskId) {
      const result = await dispatchFromConversation(text);
      if (!result.ok) {
        showError('conv', result.message);
        return;
      }
    } else {
      await hub.sendTaskMessage(conv.taskId, {
        sender_agent_id: 'console',
        recipient_agent_id: conv.agentId,
        event_type: 'task.body',
        payload: { text },
      });
    }
    convInputEl.value = '';
  } catch (e) {
    showError('conv', `发送失败: ${errMsg(e)}`);
  } finally {
    conv.sending = false;
    convSendBtn.disabled = conv.uploading;
  }
}

/* ---------------- 发文件 (#ejjauf, 分块上传到 Hub 产出物链路) ---------------- */

const UPLOAD_MAX_BYTES = 10 * 1024 * 1024;
const UPLOAD_CHUNK_BYTES = 256 * 1024;
// 按扩展名取常见 MIME, 未知回退 application/octet-stream (与 Flutter 同一张表)。
const UPLOAD_MIME_BY_EXT = {
  txt: 'text/plain',
  md: 'text/markdown',
  csv: 'text/csv',
  json: 'application/json',
  xml: 'application/xml',
  html: 'text/html',
  htm: 'text/html',
  pdf: 'application/pdf',
  zip: 'application/zip',
  png: 'image/png',
  jpg: 'image/jpeg',
  jpeg: 'image/jpeg',
  gif: 'image/gif',
  webp: 'image/webp',
  svg: 'image/svg+xml',
  doc: 'application/msword',
  docx: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
  xls: 'application/vnd.ms-excel',
  xlsx: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  ppt: 'application/vnd.ms-powerpoint',
  pptx: 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
};

function uploadMimeFor(name) {
  const dot = name.lastIndexOf('.');
  if (dot < 0 || dot === name.length - 1) return 'application/octet-stream';
  return UPLOAD_MIME_BY_EXT[name.slice(dot + 1).toLowerCase()] || 'application/octet-stream';
}

function formatUploadSize(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function readFileAsArrayBuffer(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = () => reject(reader.error || new Error('读取文件失败'));
    reader.readAsArrayBuffer(file);
  });
}

function bytesToBase64(bytes) {
  let binary = '';
  const step = 0x8000;
  for (let i = 0; i < bytes.length; i += step) {
    binary += String.fromCharCode.apply(null, bytes.subarray(i, i + step));
  }
  return btoa(binary);
}

async function sha256Hex(bytes) {
  const digest = await crypto.subtle.digest('SHA-256', bytes);
  return Array.from(new Uint8Array(digest)).map((b) => b.toString(16).padStart(2, '0')).join('');
}

function setUploadUi(uploading, label) {
  conv.uploading = uploading;
  convFileBtn.disabled = uploading;
  convSendBtn.disabled = uploading || conv.sending;
  convFileBtn.title = label || '发文件';
}

function handleConvFileClick() {
  if (conv.uploading || conv.sending || !conv.agentId) return;
  convFileInput.value = '';
  convFileInput.click();
}

// 选单个文件 -> (无当前任务先按既有模式派发) -> 分块上传 -> complete -> task.body 通知 agent。
// 任一步失败即停并 showError('conv'), 不调 complete, 不发通知。
async function handleConvFileChosen() {
  const file = convFileInput.files && convFileInput.files[0];
  convFileInput.value = '';
  if (!file || conv.uploading || !conv.agentId) return;
  clearError('conv');
  const fileName = file.name;
  if (file.size > UPLOAD_MAX_BYTES) {
    showError('conv', `发文件失败: 文件超过 ${formatUploadSize(UPLOAD_MAX_BYTES)} 上限 (${formatUploadSize(file.size)})`);
    return;
  }
  const agentId = conv.agentId;
  let stage = '读取文件';
  setUploadUi(true, `准备上传 ${fileName}`);
  try {
    const bytes = new Uint8Array(await readFileAsArrayBuffer(file));
    let taskId = conv.taskId;
    if (!taskId) {
      stage = '派发';
      const result = await dispatchFromConversation(`发文件: ${fileName}`, fileName);
      if (!result.ok) {
        showError('conv', `发文件失败: ${result.message}`);
        return;
      }
      taskId = result.task ? taskIdOf(result.task) : null;
      if (!taskId) {
        showError('conv', '发文件失败: 派发成功但未拿到任务 ID, 请在任务列表确认后重试');
        return;
      }
    }
    const contentType = uploadMimeFor(fileName);
    stage = '创建产出物';
    const created = await hub.createTaskArtifact(taskId, { content_type: contentType, total_size: bytes.length });
    const artifactId = created && (created.artifact_id ?? (created.artifact && created.artifact.artifact_id));
    if (!artifactId) {
      showError('conv', '发文件失败: Hub 未返回 artifact_id');
      return;
    }
    const total = bytes.length ? Math.ceil(bytes.length / UPLOAD_CHUNK_BYTES) : 1;
    for (let index = 0; index < total; index++) {
      const chunk = bytes.subarray(index * UPLOAD_CHUNK_BYTES, Math.min((index + 1) * UPLOAD_CHUNK_BYTES, bytes.length));
      stage = `上传第 ${index + 1}/${total} 块`;
      setUploadUi(true, `上传 ${fileName} ${index + 1}/${total}`);
      await hub.uploadTaskArtifactChunk(taskId, artifactId, {
        index,
        sha256: await sha256Hex(chunk),
        size: chunk.length,
        lastChunk: index === total - 1,
        content_type: contentType,
        data: bytesToBase64(chunk),
      });
    }
    stage = '完成校验';
    const done = await hub.completeTaskArtifact(taskId, artifactId);
    const status = String((done && (done.status ?? (done.artifact && done.artifact.status))) ?? '');
    if (status && status !== 'COMPLETED') {
      showError('conv', `发文件失败: 上传未完成 (${status})`);
      return;
    }
    stage = '通知 agent';
    await hub.sendTaskMessage(taskId, {
      sender_agent_id: 'console',
      recipient_agent_id: agentId,
      event_type: 'task.body',
      payload: { text: `已发送文件 ${fileName} (${formatUploadSize(bytes.length)}, artifact_id ${artifactId})` },
    });
  } catch (e) {
    showError('conv', `发文件失败 (${stage}): ${errMsg(e)}`);
  } finally {
    setUploadUi(false);
  }
}

async function handleConvStop() {
  if (!conv.taskId) return;
  if (!confirm('确定终止当前任务吗?')) return;
  try {
    clearError('conv');
    await hub.setTaskStatus(conv.taskId, { status: 'cancelled' });
  } catch (e) {
    showError('conv', `终止任务失败: ${errMsg(e)}`);
  }
}

/* ---------------- SSE 状态按钮 (§4.9) ---------------- */

const SSE_VIEW = {
  connected: ['已连接', 'ok'],
  connecting: ['重连中', 'warn'],
  disconnected: ['已断开', 'bad'],
  error: ['已断开', 'bad'],
};
function renderSseButton() {
  if (!sseBtn) return;
  const [label, cls] = SSE_VIEW[streamStatus] || SSE_VIEW.disconnected;
  sseBtn.className = `sse-btn sse-${cls}`;
  sseBtn.querySelector('.sse-label').textContent = `SSE ${label}`;
  sseBtn.title = '真实连接状态';
}

function updatePollBadge() {
  if (pollBadgeEl) pollBadgeEl.classList.toggle('hidden', !fallbackPolling);
}

/* ---------------- 设置面板 (§4.6, 与 Windows 同结构同键名) ---------------- */

const SETTINGS_GROUPS = [
  { title: '语言', items: [
    // 本次只实现中文文案; 选 English / 繁體中文 时界面保持中文。
    { key: 'language', label: '界面语言', type: 'select', options: [['zh-CN', '简体中文'], ['en', 'English'], ['zh-TW', '繁體中文']] },
    { key: 'timeFormat', label: '日期与时间', type: 'select', options: [['24h', '24 小时'], ['12h', '12 小时']] },
    { key: 'timezone', label: '时区显示', type: 'select', options: [['America/New_York', '美东 ET'], ['system', '跟随系统'], ['UTC', 'UTC']] },
  ] },
  { title: '外观', items: [
    { key: 'theme', label: '主题', type: 'select', options: [['system', '跟随系统'], ['dark', '深色'], ['light', '浅色']] },
    { key: 'glass', label: '毛玻璃', type: 'toggle' },
    { label: '强调色', type: 'static', value: '翡翠绿 #22C55E' },
    { key: 'reduceMotion', label: '减少动态', type: 'toggle' },
    { key: 'compactList', label: '紧凑列表', type: 'toggle' },
  ] },
  { title: '权限', items: [
    { key: 'permReadFiles', label: '读取本机文件', type: 'toggle' },
    { key: 'permApproveCommands', label: '执行命令前先批准', type: 'toggle' },
    { key: 'permNetwork', label: '联网访问', type: 'toggle' },
    { key: 'permLocation', label: '位置信息', type: 'toggle' },
    { key: 'permDiagnostics', label: '共享诊断数据', type: 'toggle' },
  ] },
  { title: '通知', items: [
    { key: 'notifyNewApprovals', label: '新的待批准项弹系统通知', type: 'toggle' },
    { key: 'notifyTaskCompleted', label: '任务完成通知', type: 'toggle' },
    { key: 'notifyOnlyWhenIdle', label: '仅在空闲时通知', type: 'toggle' },
  ] },
  { title: '个性化设置', items: [
    { key: 'displayName', label: '显示名称', type: 'text' },
    { key: 'startPage', label: '启动时打开', type: 'select', options: [['agents', 'Agents'], ['tasks', '任务'], ['approvals', '批准'], ['budgets', '预算']] },
    { key: 'restoreLastSession', label: '恢复上次会话', type: 'toggle' },
    { key: 'desktopNotifications', label: '桌面通知', type: 'toggle' },
    { key: 'sound', label: '提示音', type: 'toggle' },
  ] },
];

function prefControlHtml(item) {
  if (item.type === 'static') {
    return `<div class="set-row"><span>${item.label}</span><span class="accent-text">${item.value}</span></div>`;
  }
  const v = prefs[item.key];
  if (item.type === 'toggle') {
    return `<label class="set-row"><span>${item.label}</span><input type="checkbox" data-pref="${item.key}" ${v ? 'checked' : ''} /></label>`;
  }
  if (item.type === 'select') {
    const opts = item.options.map(([val, text]) => `<option value="${val}" ${v === val ? 'selected' : ''}>${text}</option>`).join('');
    return `<label class="set-row"><span>${item.label}</span><select data-pref="${item.key}">${opts}</select></label>`;
  }
  return `<label class="set-row"><span>${item.label}</span><input type="text" data-pref="${item.key}" value="${escapeHtml(v ?? '')}" /></label>`;
}

function subscriptionStatusLabel(s) {
  if (s === 'valid') return '有效';
  if (s === 'missing') return '缺失';
  if (s === 'expired') return '已过期';
  if (!s) return '未知';
  return `待核验 (${s})`;
}

function formatEt(iso) {
  if (!iso) return '未知';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso);
  return `${d.toLocaleString('zh-CN', { timeZone: 'America/New_York', hour12: false })} ET`;
}

function pairingText() {
  if (streamStatus === 'connected') return '已配对 · SSE 长连接正常';
  if (streamStatus === 'connecting') return '连接中';
  const err = eventStream && eventStream.lastError;
  return err ? `连接失败: ${err}` : '未配对';
}

function hubGroupHtml() {
  return `
<section class="set-group glass"><h4>连接 Hub</h4>
<div class="set-row"><span>Hub 地址</span><span class="set-value" title="${escapeHtml(hubUrl)}">${escapeHtml(hubUrl)}</span></div>
<div class="set-row"><span>租户 ID</span><span class="set-value">${escapeHtml(tenantId || '未填写')}</span></div>
<div class="set-row"><span>配对状态</span><span id="pairingText" class="set-value" title="${escapeHtml(pairingText())}">${escapeHtml(pairingText())}</span></div>
<div class="set-actions"><button type="button" class="secondary" data-action="repair">重新配对</button></div>
</section>`;
}

// 订阅组: 租户下各成员订阅状态汇总, 点成员看详情; 不显示用量 (Hub 无用量接口)。
function subscriptionGroupHtml() {
  const members = dataCache.agents.filter((a) =>
    String(a.status ?? '').toLowerCase() === 'active' && a.subscription_status === 'valid').length;
  const rows = dataCache.agents.map((a) => {
    const id = agentIdOf(a);
    const name = a.name || id;
    const open = subscriptionDetail.id === id;
    return `<button type="button" class="set-row sub-row" data-action="sub-detail" data-id="${escapeHtml(id)}"><span title="${escapeHtml(name)}">${escapeHtml(name)}</span><span>${escapeHtml(subscriptionStatusLabel(a.subscription_status))}</span></button>${open ? `<div class="sub-detail">${subscriptionDetail.html}</div>` : ''}`;
  }).join('');
  return `
<section class="set-group glass"><h4>订阅</h4>
<div class="set-row"><span>成员数 (Active 且订阅有效)</span><span>${members}</span></div>
${rows || '<p class="placeholder">暂无成员</p>'}
</section>`;
}

async function showSubscriptionDetail(id) {
  if (subscriptionDetail.id === id) {
    subscriptionDetail.id = null;
    renderSettings();
    return;
  }
  subscriptionDetail.id = id;
  subscriptionDetail.html = '加载中...';
  renderSettings();
  let html;
  try {
    const res = await hub.getAgentSubscription(id);
    const sub = res && res.subscription;
    const status = escapeHtml(subscriptionStatusLabel(res && res.subscription_status));
    html = sub
      ? `当前套餐: ${escapeHtml(sub.plan_label ?? '未知')}<br>有效期: ${escapeHtml(formatEt(sub.expires_at))}<br>订阅状态: ${status}`
      : `该成员暂无订阅记录<br>订阅状态: ${status}`;
  } catch (e) {
    html = escapeHtml(`加载订阅详情失败: ${errMsg(e)}`);
  }
  if (subscriptionDetail.id === id) {
    subscriptionDetail.html = html;
    renderSettings();
  }
}

function renderSettings() {
  if (!settingsBodyEl || !prefs) return;
  const groups = SETTINGS_GROUPS.map((g) =>
    `<section class="set-group glass"><h4>${g.title}</h4>${g.items.map(prefControlHtml).join('')}</section>`).join('');
  settingsBodyEl.innerHTML = groups + hubGroupHtml() + subscriptionGroupHtml() + updateGroupHtml();
}

function openSettings() {
  renderSettings();
  settingsViewEl.classList.remove('hidden');
}

function closeSettings() {
  settingsViewEl.classList.add('hidden');
}

function applyAppearance() {
  if (!prefs) return;
  const body = document.body;
  body.classList.toggle('no-glass', prefs.glass === false);
  body.classList.toggle('reduce-motion', !!prefs.reduceMotion);
  body.classList.toggle('compact', !!prefs.compactList);
  const light = prefs.theme === 'light'
    || (prefs.theme === 'system' && window.matchMedia('(prefers-color-scheme: light)').matches);
  body.classList.toggle('theme-light', light);
  if (userBtn) {
    const n = prefs.displayName || '';
    userBtn.textContent = n ? initialsFor(n) : '?';
    userBtn.title = n || '个性化设置';
  }
}

async function handlePrefChange(e) {
  const el = e.target.closest('[data-pref]');
  if (!el) return;
  const key = el.dataset.pref;
  const value = el.type === 'checkbox' ? el.checked : el.value;
  prefs = await savePrefs({ [key]: value });
  applyAppearance();
}

/* ---------------- 软件更新 (§4.12: 手动更新, 不上架应用商店, 无自动更新) ---------------- */

// 版本清单 URL: 与 Windows 端 kUpdateManifestUrl 取同一个值。清单尚未建立, 留空 = "未找到版本清单"。
const UPDATE_MANIFEST_URL = '';
const UPDATE_SNOOZE_KEY = 'agentFleetUpdateSnooze';
const updateState = { status: 'idle', info: null, error: null, downloadId: null };

function currentVersion() {
  return chrome.runtime.getManifest().version;
}

function compareVersions(a, b) {
  const pa = String(a).split('.').map((s) => Number.parseInt(s, 10) || 0);
  const pb = String(b).split('.').map((s) => Number.parseInt(s, 10) || 0);
  for (let i = 0; i < Math.max(pa.length, pb.length); i++) {
    const x = pa[i] || 0;
    const y = pb[i] || 0;
    if (x !== y) return x - y;
  }
  return 0;
}

function updateStatusText() {
  switch (updateState.status) {
    case 'checking': return '正在检查…';
    case 'upToDate': return '已是最新版本';
    case 'notFound': return '未找到版本清单';
    case 'available': return `有新版本 v${updateState.info.version}`;
    case 'downloading': return '正在下载新包…';
    case 'downloaded': return '新包已下载, 请手动重载插件';
    case 'failed': return `下载失败, 当前版本保持不变: ${updateState.error || '未知原因'}`;
    default: return '尚未检查';
  }
}

function updateGroupHtml() {
  const notes = updateState.info && updateState.info.notes;
  return `
<section class="set-group glass"><h4>软件更新</h4>
<div class="set-row"><span>当前版本</span><span>v${escapeHtml(currentVersion())}</span></div>
<div class="set-row"><span>状态</span><span class="set-value" title="${escapeHtml(updateStatusText())}">${escapeHtml(updateStatusText())}</span></div>
${notes ? `<div class="hint-text">新版本说明: ${escapeHtml(notes)}</div>` : ''}
<div class="set-actions">
<button type="button" class="secondary" data-action="check-update">检查更新</button>
<button type="button" class="primary" data-action="open-update" ${updateState.info ? '' : 'disabled'}>下载新包</button>
</div>
</section>`;
}

function getSnoozedVersion() {
  return new Promise((resolve) => {
    chrome.storage.local.get([UPDATE_SNOOZE_KEY], (r) => resolve(r && r[UPDATE_SNOOZE_KEY]));
  });
}

// 清单键名 version / notes / chrome_zip_url 为暂定, 须与 xuse 建立的清单对齐; 不编清单内容。
async function checkForUpdate({ silent = false } = {}) {
  updateState.error = null;
  if (!UPDATE_MANIFEST_URL) {
    updateState.status = 'notFound';
    updateState.info = null;
    renderSettings();
    return;
  }
  updateState.status = 'checking';
  renderSettings();
  try {
    const res = await fetch(UPDATE_MANIFEST_URL, { cache: 'no-store' });
    if (!res.ok) throw new Error(String(res.status));
    const m = await res.json();
    const version = m && typeof m.version === 'string' ? m.version : null;
    const zip = m && typeof m.chrome_zip_url === 'string' ? m.chrome_zip_url : null;
    if (!version || !zip) {
      updateState.status = 'notFound';
      updateState.info = null;
    } else if (compareVersions(version, currentVersion()) <= 0) {
      updateState.status = 'upToDate';
      updateState.info = null;
    } else {
      updateState.status = 'available';
      updateState.info = { version, notes: typeof m.notes === 'string' ? m.notes : '', zip };
    }
  } catch (e) {
    updateState.status = 'notFound';
    updateState.info = null;
  }
  renderSettings();
  if (updateState.status !== 'available') return;
  if (silent && (await getSnoozedVersion()) === updateState.info.version) return;
  openUpdateModal();
}

function renderUpdateModal() {
  const info = updateState.info;
  updateTitleEl.textContent = info ? `发现新版本 v${info.version}` : '软件更新';
  updateNotesEl.textContent = info && info.notes ? `更新内容: ${info.notes}` : '更新内容: 未知';
  let status = '';
  if (updateState.status === 'downloading') status = '正在下载新包…';
  if (updateState.status === 'downloaded') {
    status = '新包 ZIP 已下载。请手动重载插件: 1) 把 ZIP 解压, 覆盖当前插件所在目录; '
      + '2) 打开 chrome://extensions; 3) 找到 Octopus, 点「重载」。';
  }
  if (updateState.status === 'failed') status = `下载失败, 当前版本保持不变: ${updateState.error || '未知原因'}`;
  updateStatusEl.textContent = status;
  updateDownloadBtn.disabled = !info || updateState.status === 'downloading';
}

function openUpdateModal() {
  renderUpdateModal();
  updateModalEl.classList.remove('hidden');
}

function closeUpdateModal() {
  updateModalEl.classList.add('hidden');
}

function downloadUpdate() {
  const info = updateState.info;
  if (!info) return;
  updateState.status = 'downloading';
  updateState.error = null;
  renderUpdateModal();
  chrome.downloads.download({ url: info.zip, saveAs: false }, (id) => {
    if (chrome.runtime.lastError || id === undefined) {
      updateState.status = 'failed';
      updateState.error = chrome.runtime.lastError ? chrome.runtime.lastError.message : '未知原因';
      renderUpdateModal();
      renderSettings();
      return;
    }
    updateState.downloadId = id;
  });
}

chrome.downloads.onChanged.addListener((delta) => {
  if (delta.id !== updateState.downloadId || !delta.state) return;
  if (delta.state.current === 'complete') {
    updateState.status = 'downloaded';
  } else if (delta.state.current === 'interrupted') {
    updateState.status = 'failed';
    updateState.error = (delta.error && delta.error.current) || '下载中断';
  } else {
    return;
  }
  renderUpdateModal();
  renderSettings();
});

/* ---------------- 命令面板 ---------------- */

const PALETTE_COMMANDS = [
  { label: '切到 Agents', run: () => activateTab('agents') },
  { label: '切到 连接器', run: () => activateTab('connectors') },
  { label: '切到 任务', run: () => activateTab('tasks') },
  { label: '切到 批准', run: () => activateTab('approvals') },
  { label: '切到 预算', run: () => activateTab('budgets') },
  { label: '新建任务', run: () => { activateTab('tasks'); openTaskModal(); } },
  { label: '刷新当前页', run: () => refreshActive() },
  { label: '打开设置', run: () => openSettings() },
  { label: '检查更新', run: () => { openSettings(); checkForUpdate(); } },
];

function visiblePaletteIndexes() {
  const q = paletteInputEl.value.trim().toLowerCase();
  return PALETTE_COMMANDS.map((c, i) => i).filter((i) => !q || PALETTE_COMMANDS[i].label.toLowerCase().includes(q));
}

function renderPalette() {
  const idx = visiblePaletteIndexes();
  paletteListEl.innerHTML = idx.length
    ? idx.map((i) => `<button type="button" class="palette-item" data-index="${i}">${escapeHtml(PALETTE_COMMANDS[i].label)}</button>`).join('')
    : '<p class="placeholder">没有匹配的命令</p>';
}

function openPalette() {
  paletteInputEl.value = '';
  renderPalette();
  paletteModalEl.classList.remove('hidden');
  paletteInputEl.focus();
}

function closePalette() {
  paletteModalEl.classList.add('hidden');
}

function runPalette(index) {
  const cmd = PALETTE_COMMANDS[index];
  closePalette();
  if (cmd) cmd.run();
}

function refreshActive() {
  const refresher = REFRESHERS[activeTab];
  if (refresher) refresher();
}

/* ---------------- Connectors ---------------- */

function renderConnectors() {
  if (!connectorsListEl) return;
  if (!dataCache.connectors.length) {
    connectorsListEl.innerHTML = '<p class="placeholder">暂无连接器</p>';
    return;
  }
  connectorsListEl.innerHTML = dataCache.connectors.map((conn) => {
    const id = conn.connector_id ?? conn.id ?? '';
    const vendor = conn.vendor ?? '-';
    const apiType = conn.api_type ?? '-';
    const endpoint = conn.endpoint ?? '-';
    const enabled = isConnectorEnabled(conn);
    const statusText = enabled ? '已启用' : '已停用';
    const statusCls = enabled ? 'chip-active' : 'chip-danger';
    const actionLabel = enabled ? '停用' : '启用';
    const actionName = enabled ? 'disable-connector' : 'enable-connector';
    return `
<div class="card connector-card">
<div class="card-row">
<div class="card-main">
<div class="card-title">${escapeHtml(id)}</div>
<div class="card-sub">${escapeHtml(vendor)} · ${escapeHtml(apiType)}</div>
<div class="card-sub">${escapeHtml(endpoint)}</div>
</div>
<div class="card-side"><span class="chip ${statusCls}">${statusText}</span></div>
</div>
<div class="card-actions">
<button data-action="${actionName}" data-id="${escapeHtml(id)}">${actionLabel}</button>
</div>
</div>
`;
  }).join('');
}

async function handleToggleConnector(id, enable, btn) {
  if (btn) btn.disabled = true;
  try {
    clearError('connectors');
    if (enable) {
      await hub.enableConnector(id);
    } else {
      await hub.disableConnector(id);
    }
    await refreshConnectors();
  } catch (e) {
    showError('connectors', `操作连接器失败: ${errMsg(e)}`);
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function refreshConnectors() {
  try {
    const res = await hub.listConnectors();
    dataCache.connectors = toArray(res);
    clearError('connectors');
    renderConnectors();
  } catch (e) {
    showError('connectors', `加载连接器列表失败: ${errMsg(e)}`);
  }
}

function openConnectorModal() {
  connectorForm.reset();
  clearError('connectorForm');
  connectorModal.classList.remove('hidden');
}

function closeConnectorModal() {
  connectorModal.classList.add('hidden');
}

async function handleConnectorSubmit(e) {
  e.preventDefault();
  const formData = new FormData(connectorForm);
  const required = ['connector_id', 'vendor', 'api_type', 'endpoint'];
  const payload = {};
  for (const [key, value] of formData.entries()) {
    const trimmed = (value ?? '').toString().trim();
    if (trimmed) payload[key] = trimmed;
  }
  for (const key of required) {
    if (!payload[key]) {
      showError('connectorForm', '请填写所有必填字段');
      return;
    }
  }
  const submitBtn = connectorForm.querySelector('button[type="submit"]');
  if (submitBtn) submitBtn.disabled = true;
  try {
    clearError('connectorForm');
    await hub.createConnector(payload);
    closeConnectorModal();
    await refreshConnectors();
  } catch (e2) {
    showError('connectorForm', `创建连接器失败: ${errMsg(e2)}`);
  } finally {
    if (submitBtn) submitBtn.disabled = false;
  }
}

/* ---------------- Tasks ---------------- */

function renderTasks() {
  if (!tasksListEl) return;
  if (!dataCache.tasks.length) {
    tasksListEl.innerHTML = '<p class="placeholder">暂无任务</p>';
    return;
  }
  tasksListEl.innerHTML = dataCache.tasks.map((task) => {
    const id = task.task_id ?? task.id ?? '';
    const title = task.title ?? '未命名任务';
    const agentLabel = task.agent_name ?? task.agent_id ?? '-';
    const status = (task.status ?? '').toString();
    const attemptCount = task.attempt_count ?? 0;
    const failureReason = task.failure_reason;
    return `
<div class="card task-card clickable" data-action="open-task" data-id="${escapeHtml(id)}">
<div class="card-row">
<div class="card-main">
<div class="card-title">${escapeHtml(title)}</div>
<div class="card-sub">Agent: ${escapeHtml(agentLabel)}</div>
<div class="card-sub">尝试次数: ${escapeHtml(attemptCount)}</div>
${failureReason ? `<div class="card-sub card-danger-text">失败原因: ${escapeHtml(failureReason)}</div>` : ''}
</div>
<div class="card-side">${statusChipHtml(status)}</div>
</div>
</div>
`;
  }).join('');
}

function openTaskDetail(id) {
  chrome.tabs.create({ url: chrome.runtime.getURL('task-detail.html?id=' + encodeURIComponent(id)) });
}

async function refreshTasks() {
  try {
    const res = await hub.listTasks();
    dataCache.tasks = toArray(res);
    clearError('tasks');
    renderTasks();
  } catch (e) {
    showError('tasks', `加载任务列表失败: ${errMsg(e)}`);
  }
}

function populateTaskAgentOptions() {
  const options = dataCache.agents
    .filter((agent) => (agent.status ?? '').toString().toLowerCase() === 'active')
    .map((agent) => {
    const id = agent.agent_id ?? agent.id ?? '';
    const name = agent.name ?? id;
    return `<option value="${escapeHtml(id)}">${escapeHtml(name)}</option>`;
  }).join('');
  taskAgentSelect.innerHTML = options || '<option value="">暂无可用 Agent</option>';
  // 指派给默认当前主聊成员 (§4.11), 主聊不是 Active 时退回第一项。
  const slot = mainSlotId();
  if (Array.from(taskAgentSelect.options).some((o) => o.value === slot)) taskAgentSelect.value = slot;
}

function openTaskModal() {
  taskForm.reset();
  clearError('taskForm');
  populateTaskAgentOptions();
  taskModal.classList.remove('hidden');
}

function closeTaskModal() {
  taskModal.classList.add('hidden');
}

async function handleTaskSubmit(e) {
  e.preventDefault();
  const formData = new FormData(taskForm);
  const agentId = (formData.get('agent_id') ?? '').toString().trim();
  const title = (formData.get('title') ?? '').toString().trim();
  const taskClass = (formData.get('task_class') ?? 'REQUIRED').toString().trim() || 'REQUIRED';
  const body = (formData.get('body') ?? '').toString();
  if (!agentId || !title) {
    showError('taskForm', '请选择 Agent 并填写标题');
    return;
  }
  const submitBtn = taskForm.querySelector('button[type="submit"]');
  if (submitBtn) submitBtn.disabled = true;
  // #k0v13z (白皮书 v1.1 §7.3): 一次调用异步派发。任务与正文在 Hub 同一
  // 事务落库; 每次提交一个派发键, 重试复用同一个, 不会建出重复任务。
  // 成功即关弹窗、打开详情页 (详情页订阅 tasks=<id>), 不等终态、不手动
  // 刷新列表 (新行由 task.created 事件推来)。
  const request = {
    agent_id: agentId,
    title,
    task_class: taskClass,
    client_idempotency_key: crypto.randomUUID(),
  };
  if (body) request.body = body;
  let newTaskId = null;
  let lastErr = null;
  try {
    clearError('taskForm');
    for (let attempt = 0; attempt < 2 && !newTaskId; attempt++) {
      try {
        const created = await hub.createTask(request);
        newTaskId = created?.task_id ?? created?.id ?? created?.data?.task_id ?? created?.data?.id;
        if (!newTaskId) throw new Error('未获取到新任务 ID');
      } catch (e2) {
        lastErr = e2;
        // 超时/断网 (status 0): 结果未知, 用同一键单次重试确认; 其他错误
        // (403 门禁/预算、400) 表示 Hub 未建任何东西, 不重试。
        if (!(e2 && e2.status === 0)) break;
      }
    }
    if (!newTaskId) {
      if (lastErr && lastErr.status === 0) {
        showError('taskForm', '派发结果未知 (同一派发键可安全重试), 请稍后在任务列表确认');
      } else {
        showError('taskForm', `派发任务失败: ${errMsg(lastErr)}`);
      }
      return;
    }
    closeTaskModal();
    openTaskDetail(newTaskId);
  } finally {
    if (submitBtn) submitBtn.disabled = false;
  }
}

/* ---------------- Approvals ---------------- */

function updateApprovalsTabLabel() {
  const pendingCount = dataCache.approvals.filter(isPendingApproval).length;
  const btn = document.querySelector('.tab-btn[data-tab="approvals"]');
  if (btn) {
    btn.innerHTML = pendingCount > 0 ? `批准<span class="tab-badge">${pendingCount}</span>` : '批准';
  }
  const titleEl = document.getElementById('approvalsTitle');
  if (titleEl) {
    titleEl.textContent = pendingCount > 0 ? `待批准、${pendingCount} 项 · 需你处理` : '全部处理完了';
  }
}

// 大白话后果说明: 只覆盖已知操作, 其余按"操作 + 目标"如实描述, 不编后果。
function approvalConsequence(item) {
  const op = item.operation ?? '-';
  const target = item.target ?? '-';
  if (op === 'budget.limit.set') {
    return `批准后, 可以把租户 ${target} 的预算限额改成申请里的金额。`;
  }
  return `批准后, 将允许对「${target}」执行「${op}」。`;
}

function renderApprovalDetail(item) {
  const decidedBy = item.decided_by ?? '-';
  let usedText = '-';
  if (item.used === true) usedText = '已使用';
  else if (item.used === false) usedText = '未使用';
  return `
<div class="card-detail">
<div class="detail-row"><span class="detail-label">决定人</span><span class="detail-value">${escapeHtml(decidedBy)}</span></div>
<div class="detail-row"><span class="detail-label">使用状态</span><span class="detail-value">${escapeHtml(usedText)}</span></div>
</div>
`;
}

function filteredApprovals() {
  if (approvalFilter === 'all') return dataCache.approvals;
  return dataCache.approvals.filter((a) => (a.status ?? '').toString().toLowerCase() === approvalFilter);
}

function renderApprovals() {
  if (!approvalsListEl) return;
  const items = filteredApprovals();
  if (!items.length) {
    approvalsListEl.innerHTML = '<p class="placeholder">暂无批准记录</p>';
    return;
  }
  approvalsListEl.innerHTML = items.map((item) => {
    const id = item.approval_id ?? item.id ?? '';
    const status = (item.status ?? '').toString();
    const lower = status.toLowerCase();
    const expanded = expandedApproval.id === id;
    let actionHtml = '';
    if (lower === 'pending') {
      actionHtml = `<button class="primary" data-action="approve-approval" data-id="${escapeHtml(id)}">批准</button><button class="secondary" data-action="deny-approval" data-id="${escapeHtml(id)}">拒绝</button>`;
    }
    return `
<div class="card approval-card">
<div class="card-row clickable" data-action="toggle-approval" data-id="${escapeHtml(id)}">
<div class="card-main">
<div class="card-title">${escapeHtml(item.operation ?? '-')}</div>
<div class="card-sub">目标: ${escapeHtml(item.target ?? '-')}</div>
<div class="card-sub">申请人: ${escapeHtml(item.requested_by ?? '-')}</div>
<div class="card-sub">原因: ${escapeHtml(item.reason ?? '-')}</div>
<div class="card-sub">时间: ${escapeHtml(item.created_at ?? item.requested_at ?? '-')}</div>
<div class="card-sub consequence">${escapeHtml(approvalConsequence(item))}</div>
</div>
<div class="card-side">${statusChipHtml(status)}</div>
</div>
${actionHtml ? `<div class="card-actions">${actionHtml}</div>` : ''}
${expanded ? renderApprovalDetail(item) : ''}
</div>
`;
  }).join('');
}

function toggleApprovalExpand(id) {
  expandedApproval.id = expandedApproval.id === id ? null : id;
  renderApprovals();
}

async function handleApprovalDecision(id, action, btn) {
  const reason = prompt('请输入原因 (可留空):', '');
  if (reason === null) return;
  if (btn) btn.disabled = true;
  try {
    clearError('approvals');
    if (action === 'approve') {
      await hub.approveApproval(id, reason);
    } else {
      await hub.denyApproval(id, reason);
    }
    // SSE 在线时靠 approval.* 事件刷新; 断线时补一次单发刷新 (非轮询)。
    if (!streamLive) await refreshApprovals();
  } catch (e) {
    showError('approvals', `操作审批失败: ${errMsg(e)}`);
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function refreshApprovals() {
  try {
    const res = await hub.listApprovals();
    dataCache.approvals = toArray(res);
    clearError('approvals');
    renderApprovals();
    updateApprovalsTabLabel();
  } catch (e) {
    showError('approvals', `加载批准列表失败: ${errMsg(e)}`);
  }
}

/* ---------------- Budgets ---------------- */

function renderBudgetSummary() {
  const usedEl = document.querySelector('[data-budget="used"]');
  const limitEl = document.querySelector('[data-budget="limit"]');
  const remainingEl = document.querySelector('[data-budget="remaining"]');
  const summary = dataCache.budgetSummary;
  if (!summary) {
    if (usedEl) usedEl.textContent = '-';
    if (limitEl) limitEl.textContent = '-';
    if (remainingEl) remainingEl.textContent = '-';
    return;
  }
  if (usedEl) usedEl.textContent = centsToDollarsStr(summary.used_cents ?? summary.used);
  if (limitEl) limitEl.textContent = nullableCentsToDollarsStr(summary.limit_cents ?? summary.limit);
  if (remainingEl) remainingEl.textContent = nullableCentsToDollarsStr(summary.remaining_cents ?? summary.remaining);
}

function renderBudgetEvents() {
  if (!budgetEventsListEl) return;
  if (!dataCache.budgetEvents.length) {
    budgetEventsListEl.innerHTML = '<p class="placeholder">暂无使用记录</p>';
    return;
  }
  budgetEventsListEl.innerHTML = dataCache.budgetEvents.map((ev) => {
    const eventType = ev.event_type ?? '-';
    const taskId = ev.task_id ?? '-';
    const createdAt = ev.created_at ?? '-';
    const amount = centsToDollarsStr(ev.amount_cents ?? ev.cost_cents ?? ev.amount);
    return `
<div class="card budget-event-card">
<div class="card-row">
<div class="card-main">
<div class="card-title">${escapeHtml(eventType)}</div>
<div class="card-sub">任务: ${escapeHtml(taskId)}</div>
<div class="card-sub">时间: ${escapeHtml(createdAt)}</div>
</div>
<div class="card-side">${escapeHtml(amount)}</div>
</div>
</div>
`;
  }).join('');
}

async function refreshBudgets() {
  try {
    const summary = await hub.getBudgetSummary(tenantId);
    dataCache.budgetSummary = summary ?? null;
    clearError('budgets');
    renderBudgetSummary();
  } catch (e) {
    const staleNote = dataCache.budgetSummary ? ' (显示的是上次成功加载的数据)' : '';
    showError('budgets', `加载预算摘要失败: ${errMsg(e)}${staleNote}`);
  }
  try {
    const res = await hub.listBudgetEvents(tenantId);
    dataCache.budgetEvents = toArray(res);
    renderBudgetEvents();
  } catch (e) {
    showError('budgets', `加载使用记录失败: ${errMsg(e)}`);
  }
}

// 待执行的限额审批: 内嵌面板 (非模态), 审批 ID 常驻本页状态,
// 收起后仍可从一行摘要恢复, 不会因关弹窗丢掉。
function renderPendingBudgetApproval() {
  const container = document.getElementById('pendingBudgetApproval');
  if (!container) return;
  if (!pendingBudgetLimit.approvalId) {
    container.innerHTML = '';
    return;
  }
  const statusLabel = approvalStatusLabel(pendingBudgetLimit.status);
  const dollars = (pendingBudgetLimit.cents ?? 0) / 100;
  if (!pendingBudgetLimit.visible) {
    container.innerHTML = `
<div class="card">
<div class="card-row">
<div class="card-main">
<div class="card-title">待执行的限额审批</div>
<div class="card-sub">审批 ID: ${escapeHtml(pendingBudgetLimit.approvalId)} (${escapeHtml(statusLabel)})</div>
</div>
<div class="card-side"><button type="button" class="secondary" data-action="show-budget-approval">查看</button></div>
</div>
</div>
`;
    return;
  }
  const canExecute = (pendingBudgetLimit.status ?? '').toString().toLowerCase() === 'granted';
  container.innerHTML = `
<div class="card">
<div class="card-main">
<div class="card-title">待执行的限额审批</div>
<div class="card-sub">审批 ID: ${escapeHtml(pendingBudgetLimit.approvalId)}</div>
<div class="card-sub">当前状态: ${escapeHtml(statusLabel)}</div>
<div class="card-sub">限额: $${dollars.toFixed(2)}</div>
<div class="card-sub">请到批准页批准这条审批, 批准后点执行设置</div>
</div>
<div class="error-bar hidden" data-error="budgetApproval"></div>
<div class="card-actions">
<button type="button" class="secondary" data-action="refresh-budget-approval">刷新状态</button>
<button type="button" class="primary" data-action="execute-budget-limit" ${canExecute ? '' : 'disabled'}>执行设置</button>
<button type="button" class="secondary" data-action="collapse-budget-approval">收起</button>
</div>
</div>
`;
}

async function handleRefreshBudgetApprovalStatus() {
  if (!pendingBudgetLimit.approvalId) return;
  try {
    clearError('budgetApproval');
    const approval = await hub.getApproval(pendingBudgetLimit.approvalId);
    pendingBudgetLimit.status = approval?.status ?? approval?.data?.status ?? pendingBudgetLimit.status;
    renderPendingBudgetApproval();
  } catch (e) {
    showError('budgetApproval', `刷新状态失败: ${errMsg(e)}`);
  }
}

async function handleExecuteBudgetLimit(btn) {
  if (!pendingBudgetLimit.approvalId || pendingBudgetLimit.cents === null) return;
  if (btn) btn.disabled = true;
  try {
    clearError('budgetApproval');
    await hub.setBudgetLimit(tenantId, pendingBudgetLimit.cents, pendingBudgetLimit.approvalId);
    const dollars = pendingBudgetLimit.cents / 100;
    pendingBudgetLimit.cents = null;
    pendingBudgetLimit.approvalId = null;
    pendingBudgetLimit.status = null;
    pendingBudgetLimit.visible = true;
    renderPendingBudgetApproval();
    await refreshBudgets();
    clearError('budgets');
    showSuccess('budgets', `限额已设置为 $${dollars.toFixed(2)}`);
  } catch (e) {
    const status = errStatus(e);
    const is403 = status === 403 || /\b403\b/.test(errMsg(e));
    if (is403) {
      showError('budgetApproval', '审批未通过或已被使用, 请重新申请');
    } else {
      showError('budgetApproval', `执行设置失败: ${errMsg(e)}`);
    }
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function handleSaveBudgetLimit() {
  const raw = (budgetLimitInput.value ?? '').toString().trim();
  const dollars = Number(raw);
  if (!raw || !Number.isFinite(dollars) || dollars < 0) {
    showError('budgets', '请输入合法的美元金额');
    return;
  }
  const limitCents = Math.round(dollars * 100);
  if (saveBudgetLimitBtn) saveBudgetLimitBtn.disabled = true;
  try {
    clearError('budgets');
    clearSuccess('budgets');
    const approval = await hub.createApproval({
      operation: 'budget.limit.set',
      target: tenantId,
      reason: `设置预算限额 $${dollars.toFixed(2)}`,
    });
    const approvalId = approval?.approval_id ?? approval?.id ?? approval?.data?.approval_id ?? approval?.data?.id;
    if (!approvalId) {
      throw new Error('未获取到审批 ID');
    }
    pendingBudgetLimit.cents = limitCents;
    pendingBudgetLimit.approvalId = approvalId;
    pendingBudgetLimit.status = approval?.status ?? approval?.data?.status ?? 'pending';
    pendingBudgetLimit.visible = true;
    renderPendingBudgetApproval();
  } catch (e) {
    showError('budgets', `创建审批失败: ${errMsg(e)}`);
  } finally {
    if (saveBudgetLimitBtn) saveBudgetLimitBtn.disabled = false;
  }
}

/* ---------------- Polling (仅 SSE 回退用) ---------------- */

const REFRESHERS = {
  agents: refreshAgents,
  connectors: refreshConnectors,
  tasks: refreshTasks,
  approvals: refreshApprovals,
  budgets: refreshBudgets,
};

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
}

function stopFallbackPolling() {
  if (pollTimer) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
  fallbackPolling = false;
  updatePollBadge();
}

function startFallbackPolling() {
  if (fallbackPolling) return;
  const refresher = REFRESHERS[activeTab];
  if (!refresher) return;
  fallbackPolling = true;
  // §4.9 例外 2: SSE 断开超 30s 后才启用, 间隔 30s, UI 标"离线-轮询中"。
  pollTimer = setInterval(refresher, FALLBACK_POLL_INTERVAL_MS);
  updatePollBadge();
}

// 切 tab 只立即刷新一次; 定时轮询仅在 SSE 断开超阈值时作回退,
// 平时不跑 (原先每 tab 5-10s 的定时轮询已由事件驱动取代)。
function startPollingFor(tabName) {
  stopFallbackPolling();
  const refresher = REFRESHERS[tabName];
  if (!refresher) return;
  refresher();
  if (fallbackDue) startFallbackPolling();
}

/* ---------------- Realtime events ---------------- */

// 300ms 防抖定向刷新: 只刷当前 tab、批准角标, 以及打开着的会话。
function scheduleRefresh(name) {
  if (name !== activeTab && name !== 'approvals' && !(name === 'agents' && conv.agentId)) return;
  if (name === 'budgets' && !tenantId) return;
  clearTimeout(refreshDebounce[name]);
  refreshDebounce[name] = setTimeout(() => {
    delete refreshDebounce[name];
    const refresher = REFRESHERS[name];
    if (refresher) refresher();
  }, 300);
}

function handleHubEvent(event) {
  const type = event && event.type ? String(event.type) : '';
  const resync = type === 'resync';
  const taskish = type.startsWith('task.') || type.startsWith('artifact.') || type.startsWith('session.');
  if (resync || taskish) scheduleRefresh('tasks');
  if (resync || type.startsWith('approval.')) scheduleRefresh('approvals');
  if (resync || type.startsWith('agent.') || type.startsWith('task.') || type.startsWith('approval.')) {
    scheduleRefresh('agents');
  }
  if (resync || type.startsWith('connector.')) scheduleRefresh('connectors');
  if (resync || type.startsWith('budget.') || type.startsWith('task.')) scheduleRefresh('budgets');
  // PR #51 P2-2: resync (回放溢出/超出保留窗口) 时中间的 approval.* 可能整段丢失,
  // 待执行的限额审批卡片也要重拉状态, 否则一直显示旧的 pending。
  if ((resync || type.startsWith('approval.')) && pendingBudgetLimit.approvalId) {
    handleRefreshBudgetApprovalStatus();
  }
}

function handleStreamStatus(status) {
  streamStatus = status;
  renderSseButton();
  const pairingEl = document.getElementById('pairingText');
  if (pairingEl) {
    pairingEl.textContent = pairingText();
    pairingEl.title = pairingText();
  }
  streamLive = status === 'connected';
  if (streamLive) {
    fallbackDue = false;
    if (fallbackTimer) {
      clearTimeout(fallbackTimer);
      fallbackTimer = null;
    }
    stopFallbackPolling();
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
      startFallbackPolling();
    }
  }, STREAM_FALLBACK_AFTER_MS);
}

function startEventStream(baseUrl, apiKey) {
  if (eventStream || !baseUrl || !apiKey) return;
  eventStream = new EventStream({
    baseUrl,
    apiKey,
    onEvent: handleHubEvent,
    onStatus: handleStreamStatus,
  });
  eventStream.connect();
}

function stopEventStream() {
  if (eventStream) {
    eventStream.disconnect();
    eventStream = null;
  }
  streamLive = false;
  fallbackDue = false;
}

/* ---------------- Events ---------------- */

openSettingsBtn.addEventListener('click', () => {
  chrome.runtime.openOptionsPage();
});

function activateTab(target) {
  if (!TAB_NAMES.includes(target)) return;
  activeTab = target;
  tabButtons.forEach((b) => b.classList.toggle('active', b.dataset.tab === target));
  tabPanels.forEach((panel) => {
    panel.classList.toggle('active', panel.dataset.panel === target);
  });
  if (hub) startPollingFor(target);
}

tabButtons.forEach((btn) => {
  btn.addEventListener('click', () => activateTab(btn.dataset.tab));
});

function bindEvents() {
  // 头像加载失败走同一条路径 (error 不冒泡, 用捕获阶段)。
  document.addEventListener('error', handleAvatarError, true);

  agentsListEl.addEventListener('click', (e) => {
    const actionEl = e.target.closest('[data-action]');
    if (!actionEl) return;
    if (actionEl.dataset.action === 'open-conv') openConversation(actionEl.dataset.id);
  });
  agentsListEl.addEventListener('keydown', (e) => {
    const row = e.target.closest('[data-action="open-conv"]');
    if (row && (e.key === 'Enter' || e.key === ' ')) {
      e.preventDefault();
      openConversation(row.dataset.id);
    }
  });
  agentsListEl.addEventListener('contextmenu', (e) => {
    const row = e.target.closest('[data-action="open-conv"]');
    if (!row) return;
    e.preventDefault();
    showMemberMenu(row.dataset.id, e.clientX, e.clientY);
  });
  ctxMenuEl.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-action="set-main"]');
    if (btn) setMainSlot(ctxMenuEl.dataset.id);
    hideMemberMenu();
  });
  document.addEventListener('click', (e) => {
    if (!ctxMenuEl.contains(e.target)) hideMemberMenu();
  });
  mainSlotEl.addEventListener('click', () => openConversation(mainSlotEl.dataset.id));
  agentSearchEl.addEventListener('input', () => {
    agentQuery = agentSearchEl.value;
    renderAgents();
  });

  convHeaderEl.addEventListener('click', (e) => {
    if (e.target.closest('[data-action="close-conv"]')) closeConversation();
  });
  convSendBtn.addEventListener('click', handleConvSend);
  convStopBtn.addEventListener('click', handleConvStop);
  convFileBtn.addEventListener('click', handleConvFileClick);
  convFileInput.addEventListener('change', handleConvFileChosen);
  convInputEl.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      handleConvSend();
    }
  });

  refreshBtn.addEventListener('click', refreshActive);
  settingsBtn.addEventListener('click', openSettings);
  userBtn.addEventListener('click', openSettings);
  paletteBtn.addEventListener('click', openPalette);
  paletteInputEl.addEventListener('input', renderPalette);
  paletteInputEl.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
      const idx = visiblePaletteIndexes();
      if (idx.length) runPalette(idx[0]);
    } else if (e.key === 'Escape') {
      closePalette();
    }
  });
  paletteListEl.addEventListener('click', (e) => {
    const item = e.target.closest('[data-index]');
    if (item) runPalette(Number(item.dataset.index));
  });
  paletteModalEl.addEventListener('click', (e) => {
    if (e.target === paletteModalEl) closePalette();
  });

  settingsBodyEl.addEventListener('change', handlePrefChange);
  settingsBodyEl.addEventListener('click', (e) => {
    const actionEl = e.target.closest('[data-action]');
    if (!actionEl) return;
    const action = actionEl.dataset.action;
    if (action === 'repair') chrome.runtime.openOptionsPage();
    else if (action === 'sub-detail') showSubscriptionDetail(actionEl.dataset.id);
    else if (action === 'check-update') checkForUpdate();
    else if (action === 'open-update') openUpdateModal();
  });
  settingsDoneBtn.addEventListener('click', closeSettings);
  settingsResetBtn.addEventListener('click', async () => {
    // 恢复默认: 保留本地厂商映射与主聊槽位以外的全部恢复 (vendorMap 由 resetPrefs 保留)。
    prefs = await resetPrefs();
    applyAppearance();
    renderSettings();
    renderAgents();
  });

  updateDownloadBtn.addEventListener('click', downloadUpdate);
  updateLaterBtn.addEventListener('click', () => {
    if (updateState.info) {
      chrome.storage.local.set({ [UPDATE_SNOOZE_KEY]: updateState.info.version });
    }
    closeUpdateModal();
  });

  connectorsListEl.addEventListener('click', (e) => {
    const actionEl = e.target.closest('[data-action]');
    if (!actionEl) return;
    const id = actionEl.dataset.id;
    if (actionEl.dataset.action === 'enable-connector') {
      handleToggleConnector(id, true, actionEl);
    } else if (actionEl.dataset.action === 'disable-connector') {
      handleToggleConnector(id, false, actionEl);
    }
  });

  tasksListEl.addEventListener('click', (e) => {
    const actionEl = e.target.closest('[data-action="open-task"]');
    if (!actionEl) return;
    openTaskDetail(actionEl.dataset.id);
  });

  approvalsListEl.addEventListener('click', (e) => {
    const actionEl = e.target.closest('[data-action]');
    if (!actionEl) return;
    const action = actionEl.dataset.action;
    const id = actionEl.dataset.id;
    if (action === 'toggle-approval') {
      toggleApprovalExpand(id);
    } else if (action === 'approve-approval') {
      handleApprovalDecision(id, 'approve', actionEl);
    } else if (action === 'deny-approval') {
      handleApprovalDecision(id, 'deny', actionEl);
    }
  });

  approvalFilterChipsEl.addEventListener('click', (e) => {
    const btn = e.target.closest('.chip-btn');
    if (!btn) return;
    approvalFilter = btn.dataset.filter;
    approvalFilterChipsEl.querySelectorAll('.chip-btn').forEach((b) => b.classList.toggle('active', b === btn));
    renderApprovals();
  });

  newConnectorBtn.addEventListener('click', openConnectorModal);
  connectorModal.querySelector('[data-action="cancel-connector"]').addEventListener('click', closeConnectorModal);
  connectorForm.addEventListener('submit', handleConnectorSubmit);

  newTaskBtn.addEventListener('click', openTaskModal);
  taskModal.querySelector('[data-action="cancel-task"]').addEventListener('click', closeTaskModal);
  taskForm.addEventListener('submit', handleTaskSubmit);

  saveBudgetLimitBtn.addEventListener('click', handleSaveBudgetLimit);
  const budgetsPanel = document.querySelector('[data-panel="budgets"]');
  budgetsPanel.addEventListener('click', (e) => {
    const actionEl = e.target.closest('[data-action]');
    if (!actionEl) return;
    const action = actionEl.dataset.action;
    if (action === 'refresh-budget-approval') {
      handleRefreshBudgetApprovalStatus();
    } else if (action === 'execute-budget-limit') {
      handleExecuteBudgetLimit(actionEl);
    } else if (action === 'collapse-budget-approval') {
      pendingBudgetLimit.visible = false;
      renderPendingBudgetApproval();
    } else if (action === 'show-budget-approval') {
      pendingBudgetLimit.visible = true;
      renderPendingBudgetApproval();
    }
  });
}

async function init() {
  const settings = await getSettings();
  const configured = !!(settings && settings.hubUrl && settings.apiKey);
  unconfiguredEl.classList.toggle('hidden', configured);
  mainEl.classList.toggle('hidden', !configured);
  prefs = await getPrefs();
  applyAppearance();
  if (!configured) return;
  tenantId = settings.tenantId ?? null;
  hubUrl = settings.hubUrl;
  hubAddressEl.textContent = hubUrl;
  hubAddressEl.title = hubUrl;
  hub = new HubClient({
    baseUrl: settings.hubUrl,
    apiKey: settings.apiKey,
  });
  bindEvents();
  renderSseButton();
  startEventStream(settings.hubUrl, settings.apiKey);
  // 起始 tab: 系统通知点开带 ?tab=approvals 优先, 否则按"启动时打开"。
  const tabParam = new URLSearchParams(location.search).get('tab');
  const start = TAB_NAMES.includes(tabParam) ? tabParam : (prefs.startPage || 'agents');
  activateTab(TAB_NAMES.includes(start) ? start : 'agents');
  // 批准角标与成员状态不论起始 tab 都要有数据。
  if (activeTab !== 'agents') refreshAgents();
  if (prefs.restoreLastSession && prefs.lastConvAgentId) {
    openConversation(prefs.lastConvAgentId);
  }
  checkForUpdate({ silent: true });
}

document.addEventListener('DOMContentLoaded', init);
window.addEventListener('unload', () => {
  stopPolling();
  stopEventStream();
});
