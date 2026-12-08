import { getSettings } from './storage.js';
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

const AGENTS_POLL_INTERVAL = 10000;
const CONNECTORS_POLL_INTERVAL = 10000;
const TASKS_POLL_INTERVAL = 10000;
const APPROVALS_POLL_INTERVAL = 5000;
const BUDGETS_POLL_INTERVAL = 10000;

const POLL_INTERVALS = {
  agents: AGENTS_POLL_INTERVAL,
  connectors: CONNECTORS_POLL_INTERVAL,
  tasks: TASKS_POLL_INTERVAL,
  approvals: APPROVALS_POLL_INTERVAL,
  budgets: BUDGETS_POLL_INTERVAL,
};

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

const expandedAgent = { id: null };
const cardVerificationCache = new Map();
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

function parseCapabilities(caps) {
  if (Array.isArray(caps)) return caps;
  if (typeof caps === 'string') {
    try {
      const parsed = JSON.parse(caps);
      if (Array.isArray(parsed)) return parsed;
    } catch (e) {
      /* 非 JSON 字符串, 当作无能力数据 */
    }
  }
  return [];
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

/* ---------------- Agents ---------------- */

async function fetchCardVerification(agentId) {
  try {
    const res = await hub.getAgentCardVerification(agentId);
    return res ?? null;
  } catch (e) {
    return null;
  }
}

function renderAgentDetail(agent, id) {
  const endpoint = agent.endpoint ?? '-';
  const lastSeen = agent.last_seen_at ?? '-';
  let verificationHtml;
  if (!cardVerificationCache.has(id)) {
    verificationHtml = '加载中...';
  } else {
    const v = cardVerificationCache.get(id);
    verificationHtml = v === null ? '未取到' : escapeHtml(JSON.stringify(v));
  }
  return `
<div class="card-detail">
<div class="detail-row"><span class="detail-label">Endpoint</span><span class="detail-value">${escapeHtml(endpoint)}</span></div>
<div class="detail-row"><span class="detail-label">最近活跃</span><span class="detail-value">${escapeHtml(lastSeen)}</span></div>
<div class="detail-row"><span class="detail-label">卡片核验</span><span class="detail-value">${verificationHtml}</span></div>
</div>
`;
}

function renderAgents() {
  if (!agentsListEl) return;
  if (!dataCache.agents.length) {
    agentsListEl.innerHTML = '<p class="placeholder">暂无 Agent</p>';
    return;
  }
  agentsListEl.innerHTML = dataCache.agents.map((agent) => {
    const id = agent.agent_id ?? agent.id ?? '';
    const name = agent.name ?? id ?? '未命名 Agent';
    const status = (agent.status ?? '').toString();
    const lower = status.toLowerCase();
    const caps = parseCapabilities(agent.capabilities);
    const expanded = expandedAgent.id === id;
    let actionHtml = '';
    if (lower === 'pending') {
      actionHtml = `<button class="primary" data-action="approve-agent" data-id="${escapeHtml(id)}">批准</button>`;
    } else if (lower === 'active') {
      actionHtml = `<button class="danger" data-action="suspend-agent" data-id="${escapeHtml(id)}">停用</button>`;
    }
    return `
<div class="card agent-card">
<div class="card-row clickable" data-action="toggle-agent" data-id="${escapeHtml(id)}">
<div class="card-main">
<div class="card-title">${escapeHtml(name)}</div>
<div class="card-sub">能力数量: ${caps.length}</div>
</div>
<div class="card-side">${statusChipHtml(status)}</div>
</div>
${actionHtml ? `<div class="card-actions">${actionHtml}</div>` : ''}
${expanded ? renderAgentDetail(agent, id) : ''}
</div>
`;
  }).join('');
}

async function toggleAgentExpand(id) {
  if (expandedAgent.id === id) {
    expandedAgent.id = null;
    renderAgents();
    return;
  }
  expandedAgent.id = id;
  renderAgents();
  if (!cardVerificationCache.has(id)) {
    const result = await fetchCardVerification(id);
    cardVerificationCache.set(id, result);
    if (expandedAgent.id === id) {
      renderAgents();
    }
  }
}

async function handleApproveAgent(id, btn) {
  if (btn) btn.disabled = true;
  try {
    clearError('agents');
    await hub.approveAgent(id);
    await refreshAgents();
  } catch (e) {
    showError('agents', `批准 Agent 失败: ${errMsg(e)}`);
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function handleSuspendAgent(id, btn) {
  if (!confirm('确认停用该 Agent?')) return;
  if (btn) btn.disabled = true;
  try {
    clearError('agents');
    await hub.suspendAgent(id);
    await refreshAgents();
  } catch (e) {
    showError('agents', `停用 Agent 失败: ${errMsg(e)}`);
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function refreshAgents() {
  try {
    const res = await hub.listAgents();
    dataCache.agents = toArray(res);
    clearError('agents');
    renderAgents();
  } catch (e) {
    showError('agents', `加载 Agent 列表失败: ${errMsg(e)}`);
  }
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
  let newTaskId = null;
  try {
    clearError('taskForm');
    const created = await hub.createTask({ agent_id: agentId, title, task_class: taskClass });
    newTaskId = created?.task_id ?? created?.id ?? created?.data?.task_id ?? created?.data?.id;
    if (!newTaskId) {
      throw new Error('未获取到新任务 ID');
    }
  } catch (e2) {
    showError('taskForm', `创建任务失败: ${errMsg(e2)}`);
    if (submitBtn) submitBtn.disabled = false;
    return;
  }
  // 正文用 sender console 单独发: Hub 租户密钥的 send-as 白名单
  // (AI_FLEET_TENANT_SEND_AS) 缺省 console 会 403, 此时必须取消已建任务。
  try {
    await hub.sendTaskMessage(newTaskId, {
      sender_agent_id: 'console',
      event_type: 'task.body',
      payload: { text: body },
    });
    closeTaskModal();
    await refreshTasks();
    openTaskDetail(newTaskId);
  } catch (e2) {
    // 超时/断网 (status 0): 发送结果未知, 正文可能已落地, 不取消任务。
    if (e2 && e2.status === 0) {
      showError('taskForm', '任务正文发送结果未知, 请检查任务状态');
    } else {
      try {
        await hub.setTaskStatus(newTaskId, { status: 'cancelled', reason: '正文发送失败: ' + errMsg(e2) });
      } catch (e3) {
        // 取消失败也不再报错, 正文发送的报错才是主错误。
      }
      const msg = e2 && e2.status === 403
        ? '任务正文发送失败: Hub 未把 console 列入租户 send-as 白名单 (AI_FLEET_TENANT_SEND_AS), 该任务已取消, 请联系管理员'
        : '任务正文发送失败: ' + errMsg(e2) + ', 该任务已取消';
      showError('taskForm', msg);
    }
  } finally {
    if (submitBtn) submitBtn.disabled = false;
  }
}

/* ---------------- Approvals ---------------- */

function updateApprovalsTabLabel() {
  const btn = document.querySelector('.tab-btn[data-tab="approvals"]');
  if (!btn) return;
  const pendingCount = dataCache.approvals.filter((a) => (a.status ?? '').toString().toLowerCase() === 'pending').length;
  btn.textContent = pendingCount > 0 ? `批准 (${pendingCount})` : '批准';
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
    await refreshApprovals();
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
}

function startFallbackPolling() {
  if (fallbackPolling) return;
  const refresher = REFRESHERS[activeTab];
  if (!refresher) return;
  fallbackPolling = true;
  const interval = POLL_INTERVALS[activeTab] ?? 10000;
  pollTimer = setInterval(refresher, interval);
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

function handleHubEvent(event) {
  const type = event && event.type ? String(event.type) : '';
  if (type === 'resync' || type.startsWith('task.') || type.startsWith('artifact.')) {
    refreshTasks();
  }
  if (type.startsWith('approval.')) refreshApprovals();
  if (type.startsWith('agent.')) refreshAgents();
  if (type.startsWith('session.')) refreshTasks();
}

function handleStreamStatus(status) {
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
  if (fallbackDue) return;
  if (fallbackTimer) clearTimeout(fallbackTimer);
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

tabButtons.forEach((btn) => {
  btn.addEventListener('click', () => {
    const target = btn.dataset.tab;
    activeTab = target;
    tabButtons.forEach((b) => b.classList.toggle('active', b === btn));
    tabPanels.forEach((panel) => {
      panel.classList.toggle('active', panel.dataset.panel === target);
    });
    startPollingFor(target);
  });
});

function bindEvents() {
  agentsListEl.addEventListener('click', (e) => {
    const actionEl = e.target.closest('[data-action]');
    if (!actionEl) return;
    const action = actionEl.dataset.action;
    const id = actionEl.dataset.id;
    if (action === 'toggle-agent') {
      toggleAgentExpand(id);
    } else if (action === 'approve-agent') {
      handleApproveAgent(id, actionEl);
    } else if (action === 'suspend-agent') {
      handleSuspendAgent(id, actionEl);
    }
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
  if (!configured) return;
  tenantId = settings.tenantId ?? null;
  hub = new HubClient({
    baseUrl: settings.hubUrl,
    apiKey: settings.apiKey,
  });
  bindEvents();
  startEventStream(settings.hubUrl, settings.apiKey);
  startPollingFor(activeTab);
}

document.addEventListener('DOMContentLoaded', init);
window.addEventListener('unload', () => {
  stopPolling();
  stopEventStream();
});
