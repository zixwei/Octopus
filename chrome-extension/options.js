import { getSettings, saveSettings } from './storage.js';
import { HubClient } from './api.js';

const hubUrlInput = document.getElementById('hubUrl');
const apiKeyInput = document.getElementById('apiKey');
const tenantIdInput = document.getElementById('tenantId');
const saveBtn = document.getElementById('saveBtn');
const testBtn = document.getElementById('testBtn');
const statusEl = document.getElementById('status');

function setStatus(text, type) {
  statusEl.textContent = text || '';
  statusEl.className = type || '';
}

async function loadIntoForm() {
  const settings = await getSettings();
  hubUrlInput.value = settings.hubUrl || '';
  apiKeyInput.value = settings.apiKey || '';
  tenantIdInput.value = settings.tenantId || '';
}

saveBtn.addEventListener('click', async () => {
  const saved = await saveSettings({
    hubUrl: hubUrlInput.value,
    apiKey: apiKeyInput.value,
    tenantId: tenantIdInput.value
  });
  hubUrlInput.value = saved.hubUrl;
  apiKeyInput.value = saved.apiKey;
  tenantIdInput.value = saved.tenantId;
  setStatus('已保存', 'success');
});

testBtn.addEventListener('click', async () => {
  setStatus('正在测试连接...', '');
  const client = new HubClient({
    baseUrl: hubUrlInput.value,
    apiKey: apiKeyInput.value
  });
  try {
    // 用带密钥的 listAgents 校验: /health 无鉴权, 错密钥也能过。
    await client.listAgents();
    setStatus('连接成功, 密钥有效', 'success');
  } catch (err) {
    setStatus('连接失败: ' + (err && err.message ? err.message : String(err)), 'error');
  }
});

function isPlainHttpNonLoopback(url) {
  try {
    const u = new URL(String(url || '').trim());
    if (u.protocol !== 'http:') return false;
    const host = u.hostname.toLowerCase();
    return host !== 'localhost' && host !== '127.0.0.1' && host !== '[::1]';
  } catch (e) {
    return false;
  }
}

hubUrlInput.addEventListener('input', () => {
  if (isPlainHttpNonLoopback(hubUrlInput.value)) {
    setStatus('注意: 该地址为明文 http 且非本机, 租户密钥将明文传输, 建议使用 https 或本机地址。', 'error');
  } else if (statusEl.textContent.startsWith('注意: 该地址为明文 http')) {
    setStatus('', '');
  }
});

document.addEventListener('DOMContentLoaded', loadIntoForm);
