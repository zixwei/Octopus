import { getSettings, getPrefs } from './storage.js';
import { HubClient } from './api.js';
// MV3 service worker 不能持长连接: 保留 1 分钟 alarm (§4.9 例外 1)。

const ALARM_NAME = 'agent-fleet-approval-poll';
const SEEN_KEY = 'agentFleetSeenPendingApprovals';
const NOTIFY_PREFIX = 'agent-fleet-approval:';

async function clearBadge() {
  try {
    await chrome.action.setBadgeText({ text: '' });
  } catch (e) {
    // 忽略
  }
}
// 只对"新出现"的 pending 审批弹通知; 首次运行只记基线不弹, 避免装完刷屏。
async function notifyNewPending(pendingList) {
  const ids = pendingList.map((a) => a && a.approval_id).filter(Boolean);
  let stored = {};
  try {
    stored = await chrome.storage.local.get([SEEN_KEY]);
  } catch (e) {
    stored = {};
  }
  const firstRun = !Array.isArray(stored[SEEN_KEY]);
  const seen = new Set(stored[SEEN_KEY] || []);
  await chrome.storage.local.set({ [SEEN_KEY]: ids });
  if (firstRun) return;
  const prefs = await getPrefs();
  if (!prefs.notifyNewApprovals || !prefs.desktopNotifications) return;
  for (const item of pendingList) {
    const id = item && item.approval_id;
    if (!id || seen.has(id)) continue;
    chrome.notifications.create(NOTIFY_PREFIX + id, {
      type: 'basic',
      iconUrl: 'icons/icon128.png',
      title: '新的待批准项',
      message: `${item.operation ?? '-'} · ${item.target ?? '-'}`,
      silent: !prefs.sound
    });
  }
}

chrome.notifications.onClicked.addListener((notificationId) => {
  if (!notificationId.startsWith(NOTIFY_PREFIX)) return;
  chrome.tabs.create({ url: chrome.runtime.getURL('popup.html?tab=approvals') });
  chrome.notifications.clear(notificationId);
});


async function updateBadge() {
  let settings;
  try {
    settings = await getSettings();
  } catch (e) {
    await clearBadge();
    return;
  }
  if (!settings || !settings.hubUrl || !settings.apiKey) {
    await clearBadge();
    return;
  }

  const client = new HubClient({ baseUrl: settings.hubUrl, apiKey: settings.apiKey });
  try {
    const data = await client.listApprovals();
    const list = Array.isArray(data) ? data : (data && Array.isArray(data.items) ? data.items : []);
    const pending = list.filter((item) => item && item.status === 'pending');
    const pendingCount = pending.length;
    if (pendingCount > 0) {
      // 翡翠绿底 + 深色字。
      await chrome.action.setBadgeBackgroundColor({ color: '#22c55e' });
      await chrome.action.setBadgeTextColor({ color: '#08090a' });
      await chrome.action.setBadgeText({ text: String(pendingCount) });
    } else {
      await clearBadge();
    }
    await notifyNewPending(pending);
  } catch (e) {
    await clearBadge();
  }
}

chrome.runtime.onInstalled.addListener((details) => {
  if (details.reason === 'install') {
    chrome.runtime.openOptionsPage();
  }
  chrome.alarms.create(ALARM_NAME, { periodInMinutes: 1 });
  updateBadge();
});

chrome.runtime.onStartup.addListener(() => {
  chrome.alarms.create(ALARM_NAME, { periodInMinutes: 1 });
  updateBadge();
});

chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === ALARM_NAME) {
    updateBadge();
  }
});
