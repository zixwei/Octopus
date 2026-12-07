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
    await client.get('/health');
    setStatus('连接成功', 'success');
  } catch (err) {
    setStatus('连接失败: ' + (err && err.message ? err.message : String(err)), 'error');
  }
});

document.addEventListener('DOMContentLoaded', loadIntoForm);
