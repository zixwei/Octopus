import { getSettings } from './storage.js';
import { HubClient } from './api.js';

const ALARM_NAME = 'agent-fleet-approval-poll';

async function clearBadge() {
  try {
    await chrome.action.setBadgeText({ text: '' });
  } catch (e) {
    // 忽略
  }
}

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
    const pendingCount = list.filter((item) => item && item.status === 'pending').length;
    if (pendingCount > 0) {
      await chrome.action.setBadgeBackgroundColor({ color: '#e4f222' });
      await chrome.action.setBadgeTextColor({ color: '#08090a' });
      await chrome.action.setBadgeText({ text: String(pendingCount) });
    } else {
      await clearBadge();
    }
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
