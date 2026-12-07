import { getSettings } from './storage.js';
import { HubClient } from './api.js';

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

const POLL_INTERVAL = 10000;

let hub = null;
let activeTab = 'agents';
let pollTimer = null;

const dataCache = {
  agents: [],
  connectors: [],
  tasks: [],
};

const expandedAgent = { id: null };
const cardVerificationCache = new Map();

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

function statusChipHtml(status) {
  const raw = (status ?? '').toString();
  const lower = raw.toLowerCase();
  let cls = 'chip-default';
  if (lower === 'pending') cls = 'chip-pending';
  else if (lower === 'active') cls = 'chip-active';
  else if (lower === 'suspended' || lower === 'failed') cls = 'chip-danger';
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
  const options = dataCache.agents.map((agent) => {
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
  try {
    clearError('taskForm');
    const created = await hub.createTask({ agent_id: agentId, title, task_class: taskClass });
    const newTaskId = created?.task_id ?? created?.id ?? created?.data?.task_id ?? created?.data?.id;
    if (!newTaskId) {
      throw new Error('未获取到新任务 ID');
    }
    await hub.sendTaskMessage(newTaskId, {
      sender_agent_id: 'console',
      event_type: 'task.body',
      payload: { text: body },
    });
    closeTaskModal();
    await refreshTasks();
    openTaskDetail(newTaskId);
  } catch (e2) {
    showError('taskForm', `创建任务失败: ${errMsg(e2)}`);
  } finally {
    if (submitBtn) submitBtn.disabled = false;
  }
}

/* ---------------- Polling ---------------- */

const REFRESHERS = {
  agents: refreshAgents,
  connectors: refreshConnectors,
  tasks: refreshTasks,
};

function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
}

function startPollingFor(tabName) {
  stopPolling();
  const refresher = REFRESHERS[tabName];
  if (!refresher) return;
  refresher();
  pollTimer = setInterval(refresher, POLL_INTERVAL);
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

  newConnectorBtn.addEventListener('click', openConnectorModal);
  connectorModal.querySelector('[data-action="cancel-connector"]').addEventListener('click', closeConnectorModal);
  connectorForm.addEventListener('submit', handleConnectorSubmit);

  newTaskBtn.addEventListener('click', openTaskModal);
  taskModal.querySelector('[data-action="cancel-task"]').addEventListener('click', closeTaskModal);
  taskForm.addEventListener('submit', handleTaskSubmit);
}

async function init() {
  const settings = await getSettings();
  const configured = !!(settings && settings.hubUrl && settings.apiKey);
  unconfiguredEl.classList.toggle('hidden', configured);
  mainEl.classList.toggle('hidden', !configured);
  if (!configured) return;
  hub = new HubClient({
    baseUrl: settings.hubUrl,
    apiKey: settings.apiKey,
  });
  bindEvents();
  startPollingFor(activeTab);
}

document.addEventListener('DOMContentLoaded', init);
window.addEventListener('unload', stopPolling);
