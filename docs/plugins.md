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
- 凭证不进 manifest (格式白名单设计 v2.3, 2026-12-20 定版):
  拒绝只来自三处: (i) 逐字段格式白名单违规 (slug/semver/env 名/
  license/brandColor/email/路径/command 单 token 等, 严格类型
  不强转); (ii) 精确凭据标签 (闭集 2098 形, 规范化后整名命中)
  绑定字面值 (任意嵌套 JSON key、赋值、query/fragment/matrix
  参数、flag、header、散文 token 形值), 占位/引用
  (`${VAR}`/`$VAR`/`{{VAR}}`/`env:`/`ref:`/`vault:`/`file:` 路径)
  放行; (iii) 强形凭据值 (已知 vendor 前缀、`sk-` 形、JWT、
  私钥头、webhook URL、URL userinfo、`Authorization: Bearer ...`、
  卡号/SSN/IBAN 形、高熵串, 含 base64/hex/百分号解码变体),
  无论挂什么名字。名字本身不是凭据值: 描述性名
  (`tenant_key`/`darkness`/`harness`) 绑普通值放行, 精确标签
  的变形 (复数/leet/近义) 不扩张判定。已知限制: 描述性名绑
  弱值、闭集外变形绑弱值、数值绑值总位数 <4、bool/null 绑值
  均放行记录; 其值若强形仍由 (iii) 拒绝。每次拒绝带来源标记
  `[source=format|exact-label|strong-form]` (对应 (i)/(ii)/(iii)),
  错误信息永不回显被拒值或原键。数值绑值按源 token 计数
  (含指数部数字): 安装入口保留 JSON 数字原文, `12.30`、
  `123.0`、`1e-999` 在精确标签下拒绝; 只有 float 值可得时
  `12.30` 已丢尾零 (变为 12.3) 放行, 记已知限制。语义名判定与
  语义快照已退役删除, 不再以词表扩张追兄弟变体。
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

## M-GATE4 根层管线不变量说明 (G1-G5)

- G1 五步顺序: 原始层 (格式/剥离/warnings 均在此步, 原始串
  永不落库) -> 逐字段格式白名单 -> 白名单规范化 -> 结构
  复扫 -> sha 只基于规范化结果落库。读路径 `_view` 只复检
  存量列与 manifest 并降级坏行, 不是第六个写步。
- G2 B-PH 两条机制: `_PLACEHOLDER_TOKEN` 是提取层完整占位
  形捕获, `_is_placeholder` 是值文法判定, 占位内强形先于
  占位豁免判定 (P1), 开闭形绑定 (P2); 原始层与复扫双路
  都判绑定, 占位后紧跟 token 字符退回通用捕获照拒。
- G3 B-ARGS 归类: user/pass/header 为特殊判 flag, args 与
  hooks 同施 `_scan_args` (hooks 先 shlex 切分), 裸赋值元
  与下一元成对 (下一元为 flag 时跳过), 成对名走 fold+百分
  号解码单管线 (P3/P10), header 名元素按强形判 (P14)。
- G4 B-WARN/B-CMD: warnings 不落库、不进 sha, 强形字段名
  只计数优先于普通名回显; command 过 UNC 格式门后仍过
  identifier 强形残余检。
- G5 diff 范围 (gate2 头): plugins.py 提取/绑定/args/
  header/url 端口/生命周期严格化, router 原始 body 入口,
  entry-gate 与 gate2 测试, docs; 未新增词表, 精确标签
  闭集仍 2098 形。
