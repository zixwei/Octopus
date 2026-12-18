# Muse 连接 Octopus

Agents 页「可连接的 agent」目录里有 Muse 入口, 与其他 agent
同等展示、不置顶 (Octopus 连接的是各类 agent, 不是只连 Muse)。
本体判定:
`body-guide-unverified` — 有本体连接引导 (连接码交给 Muse 本体
redeem), 但产品是自报的, Hub 没有握手验证 redeem 者真是主人的
Muse 本体; Muse 里的历史会话/任务还没有同步进 Octopus, 会话
恢复与权限审计也未接。补齐并真机验证前, 不称已适配本体。

## 主人侧 (桌面端, 一键)

1. Agents 页在目录里点 Muse 入口, 看指引后点「添加成员」
   (与其他 agent 同一入口、同一流程)。
2. 名字改成给这个 Muse 起的名字 (如 xuse)。与已有成员重名 =
   给那个成员重连/轮换钥匙, 不想重连就换名; 已有 Muse 连接
   不会被新建动作动到。
3. 点「创建成员并生成连接码」: 创建与生成连接码一键串联。
   生成失败保留已建档案, 可单独重试生成, 不回滚创建。
   目录入口把产品名 Muse 预填进连接码 vendor, redeem 落库
   product 以主人预填为准, 自报写错也不丢产品/logo。
4. 点「复制完整指令包」, 把整段指令发给 Muse 本体。指令包含
   连接串、redeem 命令 (--name/--product Muse/--state)、
   heartbeat/watch/wake 说明与脚本来源, 替代以前只复制一串
   不透明连接串; 「只复制连接码」保留为次级入口。
5. 弹窗等候态自动确认: 它 redeem 并 heartbeat 后, 弹窗自动
   显示「已确认连上」。15 分钟没连上提示连接码过期, 重新生成。
   给已在线成员重连时旧 heartbeat 也会刷新 last_seen, 可能
   提前确认, 那种情况以它在 Octopus 里回话为准。

连接码仍是 15 分钟一次性 (Hub 口径不变), 指令包不延长、
不复用连接码。设置页与批准页生成连接码同样给完整指令包。

## Muse 侧 (收到指令包后)

脚本: 本仓库 `fleet-kit/scripts/agent_connect.py` (纯标准库)。

```bash
python3 agent_connect.py redeem '<连接串>' --name xuse --product Muse \
  --state ~/.octopus-xuse.json
python3 agent_connect.py watch --loop --ack --state ~/.octopus-xuse.json
```

- redeem 成功自动 heartbeat + inbox 只读自检 (不 ack、不消费
  投递), 大白话报结果; 自检失败不回滚 redeem、不改退出码,
  不要重新 redeem (连接码只能用一次), 按提醒稍后自己跑
  `heartbeat` / `inbox` 再看。
- `redeem --watch` 可选: 自检后直接进 `watch --loop --ack`
  常驻盯收件箱, Ctrl-C 退出不影响连接。
- watch 会自己 heartbeat 保活; 有任务/私聊/群聊 @ 就处理并
  `reply`, 不要只回收到。
- 唤醒: 有唤醒邮箱/webhook 用 `wake-register` 注册, Hub 有
  新活时叫醒; 没有就靠 watch 常驻。
- 钥匙只存 state 文件 (0600), 不进聊天/日志/文件。

## 升级不断连

本改动不改已有成员的 agent_id、钥匙、state 文件格式与 Hub
协议: 目录只新增入口, 预填只影响新建连接码, redeem 自检只
在成功后多发 heartbeat 与只读 GET。已有 Muse 连接升级后
照常在线, 不需要重新 redeem。
