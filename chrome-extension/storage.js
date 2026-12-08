// 读 / 写插件设置
const STORAGE_KEY = 'agentFleetSettings';
// 设置面板 (§4.6) 各组 + 本地厂商映射 + 主聊槽位; 与凭据分键存, 凭据键名不变。
const PREFS_KEY = 'agentFleetPrefs';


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

// 暂定默认值: 简报只定了"新的待批准项弹系统通知"默认开、主题默认深色毛玻璃,
// 其余以预览 v21 为准, 待核对。
const DEFAULT_PREFS = {
  language: 'zh-CN',
  timeFormat: '24h',
  timezone: 'America/New_York',
  theme: 'dark',
  glass: true,
  reduceMotion: false,
  compactList: false,
  permReadFiles: true,
  permApproveCommands: true,
  permNetwork: true,
  permLocation: false,
  permDiagnostics: false,
  notifyNewApprovals: true,
  notifyTaskCompleted: true,
  notifyOnlyWhenIdle: false,
  displayName: '',
  startPage: 'agents',
  restoreLastSession: true,
  desktopNotifications: true,
  sound: false,
  mainSlotAgentId: 'muse',
  vendorMap: {}
};

function getPrefs() {
  return new Promise((resolve) => {
    chrome.storage.local.get([PREFS_KEY], (result) => {
      const saved = (result && result[PREFS_KEY]) || {};
      resolve({
        ...DEFAULT_PREFS,
        ...saved,
        vendorMap: { ...(saved.vendorMap || {}) }
      });
    });
  });
}

async function savePrefs(patch) {
  const current = await getPrefs();
  const next = { ...current, ...(patch || {}) };
  return new Promise((resolve) => {
    chrome.storage.local.set({ [PREFS_KEY]: next }, () => resolve(next));
  });
}

function resetPrefs() {
  const keepVendorMap = getPrefs().then((p) => p.vendorMap);
  return keepVendorMap.then((vendorMap) => new Promise((resolve) => {
    const next = { ...DEFAULT_PREFS, vendorMap };
    chrome.storage.local.set({ [PREFS_KEY]: next }, () => resolve(next));
  }));
}

export {
  getSettings, saveSettings, DEFAULT_SETTINGS, STORAGE_KEY,
  getPrefs, savePrefs, resetPrefs, DEFAULT_PREFS, PREFS_KEY
};
