# 静态能力表 (#164)

谁能干什么, 主人手工维护一张表。舰队成员都是自己人, 谁能干什么
主人清楚, 不做能力验证、不发探针任务、不按实绩打分 -- 那是外部
agent 加入产品化阶段的事, 到时候用任务账本的实绩自动校准。

## 和自报能力的区别

| | 来源 | 可信度 | 用途 |
|---|---|---|---|
| `agents.capabilities` | agent 注册时自报 | 未核实, 可能吹牛 | 仅供对照, 看和表里差多少 |
| 能力表 `capability_table` | 主人手工维护 | 主人定的 | 派活依据 |

写能力表不动自报字段; 读表时自报字段一并带回 (`self_reported_capabilities`),
方便主人发现漂移。

## 等级

- `primary` 擅长: 派活首选
- `secondary` 能做: 次选 (不写等级默认这个)
- `excluded` 不接: 派活必须跳过, 哪怕它自报会

能力名是主人自己的词 (如 代码开发 / 独立复核 / 配图), 自由文本,
最长 64 字; 一人最多 64 项; 备注最长 500 字; 同一人同名能力
(不分大小写) 重复会被拒, 不静默合并。

## 接口

读: 租户内任何凭证 (agent 派活要查)。写: 只有主人 (tenant key),
agent 不能改自己的行 -- 改了就又成自报了。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/capability-table` | 全表按成员分组, 没填的成员也在 (空列表) |
| GET | `/capability-table?capability=代码开发` | 候选人: 擅长在前、能做在后, 不接的单列 `excluded` |
| GET | `/capability-table/{agent_id}` | 单个成员 |
| PUT | `/capability-table/{agent_id}` | 整表替换该成员条目 `{"entries":[{capability,level,note}]}`; 空数组清空 |
| DELETE | `/capability-table/{agent_id}/{capability}` | 删一项 (不分大小写) |

按能力查是精确匹配 (去空格、不分大小写), 不做模糊匹配 --
模糊匹配等于替主人发明能力。跨租户看不到对方成员 (404 / 空表)。
写入记审计 `capability_table.replace` / `capability_table.delete`。

## 程序里维护

顶栏「能力表」按钮进页面: 按成员看全表, 点成员编辑条目
(能力名 + 等级 + 备注), 保存整表替换。自报能力在页面上单独标
「自报, 未核实」, 不和表里条目混。
