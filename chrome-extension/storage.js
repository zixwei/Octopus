// 读 / 写插件设置
const STORAGE_KEY = 'agentFleetSettings';

const DEFAULT_SETTINGS = {
  hubUrl: 'http://127.0.0.1:8000',
  apiKey: '',
  tenantId: ''
};

function normalizeHubUrl(url) {
  if (!url) return '';
  return String(url).trim().replace(/\/+$/, '');
}

function getSettings() {
  return new Promise((resolve) => {
    chrome.storage.local.get([STORAGE_KEY], (result) => {
      const saved = (result && result[STORAGE_KEY]) || {};
      resolve({
        hubUrl: normalizeHubUrl(saved.hubUrl) || DEFAULT_SETTINGS.hubUrl,
        apiKey: saved.apiKey || DEFAULT_SETTINGS.apiKey,
        tenantId: saved.tenantId || DEFAULT_SETTINGS.tenantId
      });
    });
  });
}

function saveSettings(obj) {
  const toSave = {
    hubUrl: normalizeHubUrl(obj && obj.hubUrl) || DEFAULT_SETTINGS.hubUrl,
    apiKey: (obj && obj.apiKey) || '',
    tenantId: (obj && obj.tenantId) || ''
  };
  return new Promise((resolve) => {
    chrome.storage.local.set({ [STORAGE_KEY]: toSave }, () => {
      resolve(toSave);
    });
  });
}

export { getSettings, saveSettings, DEFAULT_SETTINGS, STORAGE_KEY };
