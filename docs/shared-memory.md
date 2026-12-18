# 共享记忆库 (Shared Memory)

全队一本账: 你定的事、项目事实、交接状态、分工写一处, 所有 agent
开工先读, 做完写回。换个 agent 不用重说一遍, 老成员掉线经验不丢。
这是 Octopus 取代 Crosswalk 的最后一块: 任务、消息、文件、密钥、
唤醒都有了, 缺的就是这本账。记忆越积越厚, 迁移成本越高, 这是
护城河, 优先级排在花哨功能前面。

## 设计取舍 (guse 三层 + xuse 补充, 综合落地)

guse 的三层形态原样采纳:

1. **共享层**: 项目事实、已定决定、交接状态、分工。全舰队可读,
   写入带来源和时间, 过期自动标记。
2. **私有层**: 各 agent 自有记忆、用户私人信息。绝不进共享库,
   权限隔离写死, 默认私有, 共享须显式标记。
3. **临时层**: 单任务上下文, 任务结束归档或销毁, 不污染长期记忆。

xuse 补充的取舍 (难点在规矩不在技术, 按现行舰队规矩 G-31 搬):

- **一处事实一个地方**: 同一件事只留一条定稿, 改它不另起一条;
  别处只引用。写之前先 `memory list --q` 查有没有现成的。
- **变化慢的进定稿, 变化快的不进记忆**: 用户事实、偏好、决定、
  跨任务经验进共享层; 任务进度、调研中间结论不进记忆, 只写任务卡
  和帖子。临时层就是给任务上下文的, 结束即归档/销毁。
- **增量合并代替覆盖**: 修订历史全留 (revisions), 回滚是恢复成
  新版本, 不抹掉中间过程; 谁改的、什么时候改的都查得到。快照带
  当时的层与状态: 私有期、待确认期的旧版只作者与用户看得到,
  其他成员只看已确认的共享版历史, 确认新版不等于公开未确认旧版。
- **谁能写、写错谁改**: 写入带署名; 只有作者本人 (或用户) 能改
  删自己写的, 别人有不同意见另写一条, 不许悄悄改别人的账。
- **写入确认 + 撤销** (机制借鉴 ldjx7/multi-agent-account-manager
  「叠号」Apache-2.0 的笔记确认撤销思路, 代码为 Octopus 自行重写):
  agent 凡是触碰共享层的写入 (新建/编辑/私有转共享/共享撤回私有/
  回滚/批量导入/删除已确认共享条目) 一律先进待确认队列 (pending, 其他成员看不到),
  用户确认后才生效, 拒绝不生效 -- 拒绝新建标 rejected (作者可改
  后重提), 拒绝编辑/移动恢复提交前的已确认状态, 不丢定稿。用户
  自己的写入直接生效, 私有/临时层不进队列。已生效写入可撤销:
  按链顺序撤最近一次 (新建撤销即删除, 编辑撤销恢复改前状态,
  删除撤销恢复条目与版本历史), 跳过顺序撤销返回 409。每次提交/
  确认/拒绝/删除/撤销都进写入日志 (memory_write_ops, 谁/何时/
  改了什么字段) 并进哈希链审计 (只记 id/层/标题/状态/版本/字段
  名, 不记内容); 撤销和删除都不删日志痕迹。确认/拒绝只有用户能
  做; 撤销用户可撤全部, agent 只能撤自己提交的自己条目; 跨租户
  一律 404。
- **旧的怎么作废**: 每条带核实时间和有效期; 过期自动标记并排
  最后 (降权), 不默默删除, 也不默默当真。复核后更新核实时间。
- **密钥走密钥库**: 记忆库拒收密钥形状的内容 (私钥块、常见 API
  key 前缀), 报错指去密钥库。私人事实不因共享扩散: 默认私有,
  共享是显式动作。
- **与云端常驻配合价值最大**: 本机先做功能, Hub 上云后记忆库
  随 Hub 搬, 关机也能读; 在此之前本机 Hub 在线时可用。

## 三层与权限 (Hub 写死, 客户端改不了)

| 层 | 谁能读 | 怎么进 | 备注 |
|---|---|---|---|
| shared 共享 | 本租户所有 agent + 用户 | 显式 `layer=shared` | agent 写一律待确认, 用户确认后生效 |
| private 私有 | 只有作者本人 (+ 用户管理) | 默认层, 不写 layer 就是它 | 别人读是 404, 不泄漏存在 |
| ephemeral 临时 | 只有作者本人 (+ 用户管理) | 显式 + 必带 task_id | 任务结束归档或销毁 |

- 用户在程序里用租户 key, 三层都能看/改/删/确认 (自己的账本)。
- agent 用自己的 key (连接码领的), 只见共享层 + 自己的私有/临时。
- 跨租户一律 404。改删只有作者或用户, 别人改是 403 并提示另写。
- 私有转共享是显式编辑动作 (改 layer), 不会因为别的编辑顺带共享。

## 接口

```
GET    /memories?layer=&category=&q=&include_archived=   列表 (过期排最后)
POST   /memories                                          写一条 (201)
POST   /memories/import                                   批量导入 items/markdown (按标题拆条, 围栏内标题不拆; 带 memory_id 按 id 优先匹配 (导出条目), 无 id 按同层同名全字段幂等, 外来 id 回导按全字段元组收敛不重复建条, 字段变更走更新, 未提字段保留; 一次最多 500 条)
GET    /memories/export                                   导出可见记忆 items + markdown (markdown 带条目元数据标记并转义标题形内容行/标题换行, 回导逐字无损)
GET    /memories/{id}                                     读一条
PATCH  /memories/{id}                                     改 (旧版进历史)
DELETE /memories/{id}                                     删 (含历史)
POST   /memories/{id}/confirm                             用户确认待确认写入 (已生效重复确认幂等)
POST   /memories/{id}/reject                              用户拒绝待确认写入 (编辑恢复提交前状态, 新建标 rejected, 幂等)
POST   /memories/{id}/undo                                撤销最近一次已生效写入 (可选 {op_id} 必须指它, 否则 409; 用户可撤全部, agent 只撤自己的)
GET    /memories/{id}/ops                                 写入日志 (提交/确认/拒绝/撤销痕迹, 只有作者与用户, 不带内容)
POST   /memories/{id}/archive                             归档一条临时记忆
POST   /memories/archive-task {task_id, destroy}          任务结束归档/销毁
GET    /memories/{id}/revisions                           版本历史
POST   /memories/{id}/rollback {version}                  回滚到某版
```

字段: `layer` (默认 private)、`category` (决定/分工/经验/事实…)、
`title`、`content`、`source` (出处)、`important`、`task_id` (临时层
必填)、`verified_at` (核实时间, 默认写入时刻)、`valid_until`
(有效期, 可空)。响应带署名 (author)、status
(active/pending/archived/rejected)、expired 标记、version。

上限: 标题 200 字、内容 100000 字、分类 64 字、来源 500 字;
条数无上限 (SQLite), 列表一次返回全部可见条目。
写入审计只记 id/层/标题/状态/版本, 不记内容。

## agent 用法 (agent_connect.py)

```bash
# 开工先读: 共享层 + 自己的
agent_connect.py memory list --layer shared
agent_connect.py memory list --q 关键词

# 写: 默认私有; 共享必须显式; agent 共享写入一律等用户确认
agent_connect.py memory add "分工" "xuse 管 Octopus" \
    --layer shared --category 分工 --source 主人令
agent_connect.py memory add "重要决定" "..." --layer shared --important

# 任务上下文: 临时层, 结束归档
agent_connect.py memory add "上下文" "..." --layer ephemeral --task-id T-1
agent_connect.py memory archive-task T-1            # 或 --destroy

# 改自己的 / 看历史 / 回滚 / 撤销 / 看写入日志
agent_connect.py memory update <id> --content "新版"
agent_connect.py memory revisions <id>
agent_connect.py memory rollback <id> 1
agent_connect.py memory undo <id>
agent_connect.py memory ops <id>
```

## 程序里

顶栏书本图标进「记忆」页: 按层筛选, 记一条/批量导入/导出/编辑/删除, 待确认的
共享写入在这里点「确认」(拒绝/撤销入口随界面批次补, Hub 接口已备),
过期条目标记「已过期」。新建默认私有,
共享要显式选, 和 Hub 口径一致。

## 不做的事

- 不做向量检索/语义搜索: 先用分类 + 关键词, 账本厚了再说。
- 不自动从聊天里抽记忆: 写入是显式动作, 带署名带来源, 防污染。
- 不存密钥、不存私人交易/家庭细节进共享层: 私有层或密钥库。
