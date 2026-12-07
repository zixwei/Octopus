import { getSettings } from './storage.js';

const unconfiguredEl = document.getElementById('unconfigured');
const mainEl = document.getElementById('main');
const openSettingsBtn = document.getElementById('openSettingsBtn');
const tabButtons = document.querySelectorAll('.tab-btn');
const tabPanels = document.querySelectorAll('.tab-panel');

openSettingsBtn.addEventListener('click', () => {
  chrome.runtime.openOptionsPage();
});

tabButtons.forEach((btn) => {
  btn.addEventListener('click', () => {
    const target = btn.dataset.tab;
    tabButtons.forEach((b) => b.classList.toggle('active', b === btn));
    tabPanels.forEach((panel) => {
      panel.classList.toggle('active', panel.dataset.panel === target);
    });
  });
});

async function init() {
  const settings = await getSettings();
  const configured = !!(settings && settings.hubUrl && settings.apiKey);
  unconfiguredEl.classList.toggle('hidden', configured);
  mainEl.classList.toggle('hidden', !configured);
}

document.addEventListener('DOMContentLoaded', init);
