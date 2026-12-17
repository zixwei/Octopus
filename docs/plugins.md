# Octopus 插件打包格式与生命周期 (第一期骨架)

插件包根目录放 `.octopus-plugin/plugin.json`, 字段习惯对齐 Codex
`.codex-plugin/plugin.json`, 降低作者迁移成本。一份 manifest 声明
插件带的全部能力:

```json
{
  "name": "demo-plugin",
  "version": "1.0.0",
  "description": "Demo plugin",
  "author": {"name": "you", "url": "https://example.test"},
  "homepage": "https://example.test/demo",
  "repository": "https://github.com/you/demo-plugin",
  "license": "MIT",
  "keywords": ["demo"],
  "skills": ["skills/demo"],
  "mcpServers": {
    "demo-remote": {"url": "https://example.test/mcp"},
    "demo-local": {"command": "npx", "args": ["-y", "demo-mcp"],
                   "env": ["DEMO_API_TOKEN"]}
  },
  "connectors": [{"id": "slack", "auth": "oauth"}],
  "hooks": {"Stop": [{"command": "echo done"}]},
  "interface": {"displayName": "Demo", "shortDescription": "Demo",
                "category": "tools"}
}
```

规则:

- `name` 是 slug, `version` 是 semver。未知顶层字段忽略并在安装
  响应 `warnings` 里列出, 兼容上游新字段; 只解释白名单字段。
- `skills` 是包内相对路径, 路径穿越/绝对路径拒绝。
- `mcpServers` 每台二选一: `url` (必须 https, scheme 大小写不敏感,
  不许带 userinfo) 或本地 `command` (非空)。`env` 只声明变量名,
  永不带值; 凭证走 Hub 密钥库。
- `connectors` 只声明应用 id (字符串 slug) 与 auth 方式 (`oauth`/
  `api_key`/`none`), 不存凭证; id/auth 错型一律拒绝, 不强转。
- 凭证不进 manifest: 无论字段名 (`apiKey`/`x-api-key`/`token` 等,
  任意嵌套) 还是值 (URL userinfo、query 凭证参数、
  `Authorization: Bearer ...`、`--api-key=...`、`sk-...` 等密钥
  形状、webhook/签名 URL, 含编码变体) 出现都拒绝安装; 裸 `user:pass@host` 在描述文字里同档拒绝。`${VAR}`/`{{VAR}}` 占位引用、`--api-key-file`/`--token-env` 等 file/env 引用、`?auth=login` 等 auth 动作、`session_timeout`/`session_file` 等 session 元数据与 auth 讨论文字可以。homepage 裸域、logo data URI、keywords 空串一律拒绝 (严格口径)。
- URL 字段 (`homepage`/`repository`/`author.url`/interface 的
  website/privacy/terms) 只许 http/https (repository 另许
  `git@host:path` 与 `ssh://user@host/path`, 用户名不限、永不带密码), 不许 userinfo 与 `javascript:` 等 scheme;
  `skills` 只许包内相对路径, scheme 与编码穿越拒绝。
- `hooks` 事件白名单: SessionStart, UserPromptSubmit, PreToolUse,
  PostToolUse, Stop, SubagentStop。第一期只声明不激活, 激活与
  信任档在第二期。
- 风险系统推导: 声明钩子或本地 MCP command 即 high, 安装须
  `acknowledge_risk=true`, 装完默认停用; ack 按版本 + 规范化 manifest sha256 双绑, 任一变化须重新 ack, 换包后默认停用。
- Hub 不执行包内内容, 不抓取 manifest 里的任何 URL。

## 生命周期接口 (Hub)

写操作 (install/enable/disable/uninstall) 只认租户管理员钥匙,
agent 钥匙调写操作一律 403。只读操作 (GET 清单与 POST
update-check) 租户内任意钥匙可调, 含已注册 Active 的 agent
钥匙: update-check 虽是 POST, 但只做 advisory 版本比较, 不改
安装状态, 不落审计, 不抓取 URL, 返回的 installed_version 本就
在清单快照里。跨租户一律 404, 无钥匙 401。

| 接口 | 说明 |
|---|---|
| `POST /plugins/install` | 写, 管理员钥匙; body `{manifest, acknowledge_risk?, allow_downgrade?, source?}`, 幂等安装/升级, 降级默认 409 |
| `GET /plugins` | 只读, agent 钥匙可调; 本租户已装插件清单 (含版本/启用/风险/manifest 快照) |
| `POST /plugins/{id}/enable` | 写, 管理员钥匙; 启用 |
| `POST /plugins/{id}/disable` | 写, 管理员钥匙; 停用 |
| `DELETE /plugins/{id}` | 写, 管理员钥匙; 卸载记录 |
| `POST /plugins/{id}/update-check` | 只读, agent 钥匙可调; body `{latest_version}`, advisory 提示, 不改状态, 不自动更新 (市场在第三期) |
