// Hub 客户端, 供 popup / options / task-detail 等页面共用
// 后端错误文案: FastAPI 返回 detail (字符串 / [{msg}] / {msg}),
// 只读 message 会把具体原因丢掉; detail 是数组时不能直接当字符串用。
function readBackendMessage(data) {
  const detail = data && data.detail;
  if (typeof detail === 'string' && detail.trim()) return detail;
  if (Array.isArray(detail) && detail.length) {
    const msgs = detail.map((item) => {
      if (item && typeof item === 'object' && item.msg) return String(item.msg);
      return item == null ? '' : String(item);
    }).filter(Boolean);
    if (msgs.length) return msgs.join('; ');
  }
  if (detail && typeof detail === 'object' && detail.msg) return String(detail.msg);
  if (typeof data.message === 'string' && data.message.trim()) return data.message;
  if (typeof data.error === 'string' && data.error.trim()) return data.error;
  return null;
}

function enc(value) {
  return encodeURIComponent(String(value ?? ''));
}

class HubClient {
  constructor({ baseUrl, apiKey } = {}) {
    this.baseUrl = (baseUrl || '').trim().replace(/\/+$/, '');
    this.apiKey = apiKey || '';
  }

  async _request(method, path, { body, params, timeoutMs = 15000 } = {}) {
    let url = this.baseUrl + path;
    if (params && Object.keys(params).length > 0) {
      const qs = new URLSearchParams();
      for (const [k, v] of Object.entries(params)) {
        if (v === undefined || v === null || v === '') continue;
        qs.append(k, v);
      }
      const qsStr = qs.toString();
      if (qsStr) {
        url += (url.includes('?') ? '&' : '?') + qsStr;
      }
    }

    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    let res;
    try {
      res = await fetch(url, {
        method,
        headers: {
          'Content-Type': 'application/json',
          'X-API-Key': this.apiKey
        },
        body: body !== undefined ? JSON.stringify(body) : undefined,
        signal: controller.signal
      });
    } catch (err) {
      clearTimeout(timer);
      if (err && err.name === 'AbortError') {
        const timeoutErr = new Error('请求超时,请检查 Hub 地址是否可访问');
        timeoutErr.status = 0;
        throw timeoutErr;
      }
      const netErr = new Error('网络请求失败: ' + (err && err.message ? err.message : String(err)));
      netErr.status = 0;
      throw netErr;
    }
    clearTimeout(timer);

    const text = await res.text();
    let data = null;
    if (text) {
      try {
        data = JSON.parse(text);
      } catch (e) {
        data = text;
      }
    }

    if (!res.ok) {
      let msg = '请求失败 (' + res.status + ')';
      if (data && typeof data === 'object') {
        msg = readBackendMessage(data) || msg;
      } else if (typeof data === 'string' && data) {
        msg = data;
      }
      const err = new Error(msg);
      err.status = res.status;
      throw err;
    }
    return data;
  }

  get(path, params) {
    return this._request('GET', path, { params });
  }

  post(path, body) {
    return this._request('POST', path, { body });
  }

  put(path, body) {
    return this._request('PUT', path, { body });
  }

  // ---- Agents ----
  listAgents(params) {
    return this.get('/agents', params);
  }

  getAgent(id) {
    return this.get(`/agents/${enc(id)}`);
  }

  createAgent(body) {
    return this.post('/agents', body);
  }

  approveAgent(id) {
    return this.post(`/agents/${enc(id)}/approve`);
  }

  suspendAgent(id) {
    return this.post(`/agents/${enc(id)}/suspend`);
  }
  // GET /agents/{id}/subscription: 无记录时 200 且 subscription 为 null,
  // 原样返回 (含顶层 subscription_status), 不当 404 处理。
  getAgentSubscription(id) {
    return this.get(`/agents/${enc(id)}/subscription`);
  }


  // ---- Connectors ----
  listConnectors(params) {
    return this.get('/connectors', params);
  }

  createConnector(body) {
    return this.post('/connectors', body);
  }

  enableConnector(id) {
    return this.post(`/connectors/${enc(id)}/enable`);
  }

  disableConnector(id) {
    return this.post(`/connectors/${enc(id)}/disable`);
  }

  // ---- Tasks ----
  listTasks(params) {
    return this.get('/tasks', params);
  }

  getTask(id) {
    return this.get(`/tasks/${enc(id)}`);
  }

  createTask(body) {
    return this.post('/tasks', body);
  }

  async listTaskMessages(id) {
    const data = await this.get(`/tasks/${enc(id)}/messages`);
    return this._normalizeMessages(data);
  }

  sendTaskMessage(id, body) {
    return this.post(`/tasks/${enc(id)}/messages`, body);
  }

  relayTask(id, body) {
    return this.post(`/tasks/${enc(id)}/relay`, body);
  }

  setTaskStatus(id, body) {
    return this.post(`/tasks/${enc(id)}/status`, body);
  }

  listTaskArtifacts(id) {
    return this.get(`/tasks/${enc(id)}/artifacts`);
  }

  readTaskArtifact(id, artifactId) {
    return this.get(`/tasks/${enc(id)}/artifacts/${enc(artifactId)}`);
  }

  // POST /tasks/{id}/artifacts (201): body {content_type, total_size}
  createTaskArtifact(id, body) {
    return this.post(`/tasks/${enc(id)}/artifacts`, body);
  }

  // POST /tasks/{id}/artifacts/{artifact_id}/chunks:
  // body {index, sha256, size, lastChunk, content_type, data(base64)}
  uploadTaskArtifactChunk(id, artifactId, body) {
    return this.post(`/tasks/${enc(id)}/artifacts/${enc(artifactId)}/chunks`, body);
  }

  completeTaskArtifact(id, artifactId) {
    return this.post(`/tasks/${enc(id)}/artifacts/${enc(artifactId)}/complete`, {});
  }

  // ---- Approvals ----
  async listApprovals(params) {
    const data = await this.get('/approvals', params);
    return this._normalizeApprovals(data);
  }

  async getApproval(id) {
    const item = await this.get(`/approvals/${enc(id)}`);
    return this._normalizeApprovalItem(item);
  }

  createApproval(body) {
    return this.post('/approvals', body);
  }

  approveApproval(id, reason) {
    return this.post(`/approvals/${enc(id)}/approve`, { reason });
  }

  denyApproval(id, reason) {
    return this.post(`/approvals/${enc(id)}/deny`, { reason });
  }

  // ---- Budgets ----
  getBudgetSummary(tenantId) {
    return this.get(`/budgets/${enc(tenantId)}`);
  }

  listBudgetEvents(tenantId, params) {
    return this.get(`/budgets/${enc(tenantId)}/events`, params);
  }

  setBudgetLimit(tenantId, limitCents, approvalId) {
    return this.put(`/budgets/${enc(tenantId)}/limit`, { limit_cents: limitCents, approval_id: approvalId });
  }

  postBudgetCost(tenantId, body) {
    return this.post(`/budgets/${enc(tenantId)}/cost`, body);
  }

  // ---- 内部: 防御性解析 ----
  _normalizeMessages(data) {
    const list = Array.isArray(data) ? data : (data && Array.isArray(data.items) ? data.items : []);
    return list.map((msg) => {
      if (!msg || typeof msg !== 'object') return msg;
      let payload = msg.payload;
      if (typeof payload === 'string') {
        try {
          payload = JSON.parse(payload);
        } catch (e) {
          // 解析失败则保留原始字符串, 不抛错
        }
      }
      return { ...msg, payload };
    });
  }

  _normalizeApprovals(data) {
    if (Array.isArray(data)) {
      return data.map((item) => this._normalizeApprovalItem(item));
    }
    if (data && Array.isArray(data.items)) {
      return { ...data, items: data.items.map((item) => this._normalizeApprovalItem(item)) };
    }
    return data;
  }

  _normalizeApprovalItem(item) {
    if (!item || typeof item !== 'object') return item;
    if ('used' in item) {
      return { ...item, used: !!item.used };
    }
    return item;
  }
}

export { HubClient };
