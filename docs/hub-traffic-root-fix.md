# Hub 轮询流量根治思路 (#jty691, PR #420)

状态: 2026-12-24 ET。muse 令 #420 暂停合入, 本文档经 wuse 审 PASS 后再合。
操作口径 (端点行为/限流账/删限速门槛) 见 `fleet-kit-docs/06-realtime-and-limits.md`
「Hub 轮询流量」一节; 本文档只记思路: 为什么这么改、每条设计落在哪、
游标族三轮 FAIL 的教训、验收证据、限流移除门槛。真机 UNKNOWN。

## 1. 根因: 流量 = 轮询频率 x 全量响应体

派单 (muse, 2026-12-24 10:35 ET): Hub 出口流量高, guse 已临时限速
300 -> 64KB/s, 出口降 79%。限速是止血, 不是根治: 它拖慢所有请求,
包括真正有变化的那一次。

云端 Hub 实测 (2026-12-24 ET, agent 凭证, gzip, 限速下):

| 请求 | 回体 | 说明 |
|---|---|---|
| `GET /tasks` (默认 limit=200) | 23,536 B, total=385, 59.3s | 无 ETag |
| `GET /tasks?limit=20` | 3,071 B | 页大小线性决定体大小 |
| `GET /deliveries/mine` (默认 200) | 16,262 B, total=1321 | 无 ETag |
| `GET /deliveries/mine?limit=20` | 2,001 B | |
| `GET /fleet/board` / `GET /agents` | 4,672 B / 1,261 B | 无 ETag |
| `GET /health` | 3,030 B -> gzip 1,003 B | gzip 已生效 |

代码现状 (改前 main c0ceb68):

- 已有: gzip (`_HubGZipMiddleware`, minimum_size=512, SSE 豁免);
  `/tasks` 与 `/deliveries/mine` 分页 (默认 200, 上限 500, 游标+headers);
  `/events` since 游标; `/deliveries/watch` 长轮询 (wait 上限 55s)。
- 缺: 条件请求 ETag/304 (无变化轮询仍全量回体); `/tasks` 无增量参数;
  `/deliveries/mine` 无 since 过滤; 轮询 GET 无 per-agent 限流
  (只有鉴权失败 backoff); 无流量计数, 删不删临时限速没有数据依据。
- 客户端放大器: 桌面端 SSE 断开回退可见 5s/不可见 30s, 六页各自全量刷新。

结论: 压缩已经做了, 再压收益小。根治靠四件事叠加:
**304 让无变化轮询近零体 + 增量让有变化只回新行 + 小默认页封顶单次体 +
限流兜底防失控轮询**, 再加计数给删临时限速提供量化门槛。

反方自检: 只调低轮询频率 (如 5s -> 30s) 也能降流量, 但直接伤实时性,
且仓外监听器频率不受仓内控制; 只加限流会把正常多台桌面一起误伤
(见 D5 账)。304+增量不伤实时性, 是正解; 限流只做兜底。

## 2. 设计条款 D1-D7 与落点

| 条款 | 思路 | 落点 |
|---|---|---|
| D1 条件请求 | 六个轮询 GET (`/tasks`、`/deliveries/mine`、`/agents`、`/fleet/board`、`/group-chats`、`/approvals`) 回弱 ETag, `If-None-Match` 命中回 304 空体。ETag 在鉴权过滤后对 identity 体规范化计算, 跨 tenant/agent 不共享、不泄漏存在性; 鉴权失败先 401 再谈 304。省带宽不省服务端 DB/CPU, 这点写死不夸大 | `fleet-kit/app/traffic.py` 中间件 (gzip 内层) |
| D2 增量 | `/tasks?updated_after=` 与 `/deliveries/mine?since_cursor=` 只回新于复合游标的行, 升序, 推进点为末行; 与既有分页参数同传 422。删除/可见性移除无 tombstone, 客户端周期全量对账 (每日/重连) 写进口径, 不假装增量能感知删除 | `fleet-kit/app/main.py` (updated_after/since_cursor 端点、422 校验)、`fleet-kit/app/orchestration/__init__.py`、`fleet-kit/app/storage/__init__.py` |
| D3 默认页 50 | 默认 limit 200 -> 50, 上限 500 不变; `X-Total-Count`/`X-Has-More`/`X-Next-Cursor` 语义不变, 截断可见不静默。改默认前先清点调用方 (M3) | `fleet-kit/app/main.py` (默认 limit=50 的 Query 定义)、`fleet-kit/app/orchestration/__init__.py`、`fleet-kit/app/storage/__init__.py` |
| D4 gzip 256 | minimum_size 512 -> 256, SSE 豁免不变, 不引入 brotli 新依赖。304 无体无 `Content-Encoding` | `fleet-kit/app/main.py` |
| D5 限流兜底 | 非 304 轮询响应 per 凭证哈希令牌桶 600/min (容量 600, 补充 10/s), 超限 429 + `Retry-After`; 304 不计桶; watch/SSE/heartbeat 豁免; 限流器故障 fail-open 并计数, 不因限流器 bug 断全队; 阈值 config 可调可关 | `fleet-kit/app/traffic.py` |
| D6 客户端 | 桌面回退轮询带 `If-None-Match`; ETag 按端点+身份+规范化查询分键, 写/登出清除, 序号防乱序覆盖, in-flight 合并, 304 供 stale 体刷新 TTL, 429 按 `Retry-After`+抖动封顶 30s。agent 监听改走 `/deliveries/watch` 长轮询写进口径; 仓外监听器逐家改 UNKNOWN, 不在本 PR 假装完成 | `flutter-app/lib/core/api_client.dart` |
| D7 计数 | `GET /ops/traffic` (operator 鉴权) per route 模板请求数/状态类/identity 字节/wire 估算/304/429/uptime; 进程内计数重启清零。先计数再定门槛, 删临时限速有数据才删 | `fleet-kit/app/traffic.py` |

D5 限流账 (为什么不是设计初稿的 120/min): 桌面回退 5s x 六页 = 72/min/台,
多台共用租户键, 120/min 两台必撞; 600/min 容 8 台。agent 5s 轮询
deliveries = 12/min, 120 是其 10 倍余量。304 不计桶是关键:
正常无变化轮询再密也不该被限流打, 只有真回体的请求计桶。

## 3. 设计预审改点 M1-M8 落点 (wuse 预审, 帖 #nduol0)

| 改点 | 要求 | 落实 |
|---|---|---|
| M1 | ETag 规范化排除易变字段; 401 先于 304 | 易变字段枚举排除 (`duration_ms` 等回 VOLATILE_KEYS 并 pin); 未鉴权带 ETag 也先 401; 畸形体 ETag 不 500 |
| M2 | 复合游标防丢行; tombstone 取舍钉死 | 游标 = (epoch_us 整数, task_id) 元组同口径过滤+排序; 无 tombstone + 周期全量对账写死 docs |
| M3 | 默认页 50 前清点调用方防静默少拿 | 桌面 `listTasks` 显式 limit=200; approvals 页显式 200+分页; 仓内无裸调用; 仓外 UNKNOWN 以 headers 为准 |
| M4 | 限流账: 同租户多机、304 计数、桶参数 | 见 D5 账; 304 不计桶; per 凭证哈希隔离; 多进程为 per-process (现单 api 进程) 写明 |
| M5 | 客户端分键/切号清除/乱序/429 退避/in-flight | D6 代码落实 (分键/序号/登出清除/in-flight); flutter 两测 pin 关键路径 (304 供 stale+写清除、429 Retry-After) |
| M6 | 计数口径 + 删限速量化门槛 | D7 计数; 门槛见第 5 节 |
| M7 | D -> V -> 测试名对照表; 畸形/降级/嵌套/导出形状 | 变体 V1-V12 逐条 pin (PR body 对照表) |
| M8 | 频率无实测证据, 先计数再定门槛; 120/min 依据 | 承认未实测; /ops/traffic 先跑一轮; 桶改 600/min 并给账 (D5) |

## 4. 游标族教训: 三轮 FAIL 换来的口径

#420 三轮 exact-head FAIL 全部栽在游标与边界, 不是主干设计。逐轮记:

| 轮 | head / review | 阻断 | 根因与修法 |
|---|---|---|---|
| 1 | 3da6cfb / 6498566085 | B1 SSE 被缓冲; B2 游标字符串比较; B3 route 模板泄 id/无界 | 中间件只 capture 六轮询 GET, SSE/watch 直通; 时间比较不能比字符串 (时区形不同序不同); 模板白名单字面段, 短 id 归 `{id}`, 未知归 `/{other}`, 封顶 128 |
| 2 | 283f066 / 6498689473 | B2 `julianday` 量化漏行 | 浮点 julianday 精度约 1ms, 微秒级相邻行被量化吞掉。弃浮点比对: 解析为整数 epoch 微秒, 元组比较 |
| 3 | a373216 / 6498853642 | B1 CI 红 2 (seed); B2 分页 walk 不终止; B3 畸形游标静默空; B4 精确过滤无 LIMIT | 见下四条 |

第三轮四条是通用教训, 以后所有游标/增量接口照此自检:

1. **存量时间形: 已枚举现实形必须同口径**: SQLite `julianday` 解析不了 `+0000`/`+00`/
   空格形返回 NULL, 行被静默丢弃; 小写 `z` 存量行被 Python 侧排除。
   修法: SQL 与 Python 同口径规范化已枚举现实形 (Z/z/偏移/分数/空格分隔);
   未覆盖形 (偏移带秒 `+00:00:30`、小写 `t` 分隔、基本形 `20260101T000000Z`)
   存量行 SQL 不解析会被增量页排除, 溢出形 encode 未捕获可致 500,
   列为已知限制 (第 6 节), 不声称所有存量形同口径。
   规范化不了的游标输入 422, 绝不静默回空——静默空和"真没有新行"
   客户端分不出来, 是最危险的失败形。
2. **next 游标必须与过滤同口径**: next 曾带 ISO 字符串而非
   (epoch_us, task_id) 元组, limit=1 逐行 walk 不终止/重复。
   修法: next 游标 `u2.` 编码整数元组, `u1` 兼容读; pin 混合形+
   同秒+微秒 limit=1 全集恰一次终止。
3. **精确判定也要有界**: 精确过滤曾全量 fetchall 再 Python 筛, 无 LIMIT,
   表大即内存/CPU 爆。修法: epoch_us SQL 表达式 (strftime 秒+小数微秒)
   + 复合 WHERE + ORDER BY + LIMIT ?, Python 只收 limit 行; pin 有界 fetch。
4. **seed 也是变体**: CI 红因测试 seed 重复 task-0、deliveries 缺必填字段。
   测试数据形状与生产约束同口径, 不靠宽松 seed 蒙混。

一句话口径: **游标是整数元组, 不是时间字符串; 畸形输入 422 不静默;
过滤/排序/推进三处同口径; 精确层也要 LIMIT。**

## 5. 验收证据与限流移除门槛

验收证据 (exact head 7c34ceb456e25a1130ae2762ea81f5d2474ddd67):

| 项 | 结果 |
|---|---|
| wuse exact-head 复核 | PASS, review 6498989705 (2026-12-24 11:57 ET), 对照 comment 8039923721 推头前已发 |
| CI exact-head | test / docker / analyze-test x2 / build-windows x2 全 success, CodeRabbit skipped |
| 本地 | traffic 套件 24 passed; 独立探针 walk/六形时间/422/u1 兼容/5000 行有界 50 全 PASS |
| 变体 | V1-V12 + B1-B4 pin 全在 `fleet-kit/tests/test_hub_traffic_jty691.py` 与 `flutter-app/test/api_etag_cache_test.dart` |
| 真机 | UNKNOWN (跳过真机发版口径, 不阻断, 不宣称已验) |

删临时 64KB/s 限速量化门槛 (guse 执行, 本 PR 不擅删):
部署后观察 24h, 三项全过才删——六端点 304 占比 >= 50%、
429 占比 < 0.1%、出口持续 < 32KB/s; 删后 15min 内出口 > 64KB/s
或 429 激增即回滚恢复限速。计数来源 `GET /ops/traffic`,
per-process 重启清零, 观察窗内重启则重计。

## 6. 不做与 UNKNOWN

- 不改 SSE 协议, 不动鉴权语义, 无新依赖。
- 仓外监听器改 watch 长轮询: UNKNOWN, 逐家改, 不在本 PR 范围。
- 仓外调用方对默认页 50 的影响: UNKNOWN, headers 可见不静默。
- per-route 轮询频率部署前未实测 (M8): 靠 /ops/traffic 部署后计数补。
- 多进程部署时限流/计数为 per-process: 现单 api 进程, 扩容时须改共享存储。
- 已知限制: 存量时间形只覆盖已枚举现实形 (Z/z/偏移/分数/空格分隔) 同口径;
  偏移带秒 (`+00:00:30`)、小写 `t` 分隔、基本形 (`20260101T000000Z`) 存量行
  SQL 不解析会被增量页排除, 溢出形 SQL 返回但 encode 未捕获可致 500
  (探针 35 形矩阵 6 处不一致, 旧头 PASS review 6498989705 记录)。
  `updated_at` 为服务端生成, 现实形 SQL/Python 一致, 故不阻断;
  仓外直写异形时间戳不在保证内。
- 真机 UNKNOWN。

## 7. INM0 根因与门槛拆账 (2026-12-26)

24h 窗起算样本 (主人 v0.1.98, Hub 15d1e578): 总 304 占比
0.058% FAIL, 但主轮询 /tasks、/tasks/{id}/messages、
/group-chats INM=0, 桌面路径 /agents INM>0、/approvals 与
/fleet/board 有 304。根因: 计数聚合全部凭证, 舰队脚本轮询
不带 If-None-Match 淹没桌面 304; 另桌面 fetchBootstrap 忽略
保留 ETag 且服务端轮询集不含 /bootstrap, 主刷新永不 304。

本 PR: /bootstrap 入轮询集 (ETag/304+计数+限流桶), 桌面
fetchBootstrap 发 If-None-Match, 仓内脚本客户端
agent_connect.py 进程内 ETag 缓存 (hub+path+凭证哈希分键)
+304 回缓存体 (gzip 原已带), 计数按调用方拆账
by_caller (desktop=带客户端版本头 / script=有凭证无版本头 /
anonymous, 固定枚举, 不记版本值与凭证), 含 gzip_accepted。

门槛拆账口径 (报 muse 定版, 限速不擅删): 304>=50% 按
by_caller 分开判——desktop 类达标证明桌面路径成立; script
类未达标时先修仓外脚本轮询 (带 INM+gzip/降频) 再谈删限速,
不拿聚合数一票否决桌面。429<0.1% 与出口<32KB/s 不变。
仓外脚本不在本仓, 本 PR 不假装已修; 真机 UNKNOWN。
