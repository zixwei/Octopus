# #342 硬化 PR 对照映射 (未审前 DO NOT MERGE)

> 状态: 设计 v1.4 有条件定版 (wuse 预审评论 7887024584, 2026-12-20 ET)。硬化 PR 未经 wuse 重审 + CI 绿 + 验收前 **DO NOT MERGE**。真机 **UNKNOWN** (不阻塞定版, 不得写成已验证)。
> 依据链: 设计 v1 7875388285 -> v1.1 7876334829 (N1-N7) -> v1.2 7879005360 (M1/S1-S3) -> v1.3 7881414768 (M1-1/M1-2/M1-3/S3-1) -> v1.4 7886978874 (M1-1b) -> 有条件定版 7887024584 (条件 C1-C4, 见 §4)。attempt7 PASS 头 `9fdd2347` 已合入 main `eaf7ad7f`, 本对照管其后硬化 PR, 不回滚已过头。
> 实现落点 (硬化头实际名): 管线 `flutter-app/lib/core/connector_sync_pipeline.dart` (adjudicate/baselineRule/tombstoneSuppresses/effTombStamp/normalizeIntents + 否决谓词单点), 采集/执行 `third_party_connectors.dart` + `connector_cloud_sync.dart`, 服务端写层 `fleet-kit/app/secret_vault.py` + `fleet-kit/app/storage/__init__.py` (只加不改), 矩阵 `flutter-app/test/connector_sync_pipeline_test.dart`, 服务端测试 `fleet-kit/tests/test_secret_vault_cleared.py`。证据位在 CI 后于 PR 补证评论回填 exact-head 结果, 本文件 §5/§6 形状不变。
>
> 存储形状 (C1 路线 a 写层强制, 旧客户端兼容亲核后定): 墓碑对双记录 `connector-tombstone.<esc cid>.<esc aid>` (存在 iff 现墓碑在场, 值含 tomb_stamp, 行 updated_at==tomb_stamp) + `connector-cleared.<...>` (水位 cleared_stamp/cleared_kind, 存在=pair known, {null,null}=known-null marker); 两皆 absent=eff 未知 fail-closed; tombstone 在场 cleared absent 时 eff=现戳已知 (服务端设戳 > 全部历史水位); 旧客户端只认 connector/connector-tombstone 前缀, cleared 记录对其不可见, fold 删 tombstone 行后旧客户端读无墓碑 (水位不误杀旧客户端合法重连)。DELETE tombstone 名 = 服务端 fold 原子转移; 手动删墓碑 (secrets 页) 同样 fold, 裸删不丢水位。

## 1. 三版 v1.4 差异与取舍

三版同题 (M1-1b clearedStamp 水位): 先行稿 7886922099, xuse 版 7886967512, 准版 7886978874。定版 7887024584 明示: 以 **7886978874 为准**, 7886922099/7886967512 为同向先行稿。硬化实现只按 7886978874 + 定版 C1-C4 写, 下表三处冲突不得混用 xuse 版口径。

| 冲突点 | 7886978874 (准版, 采用) | xuse 版 7886967512 (不采用) | 先行稿 7886922099 | 取舍后果 (矩阵须断言) |
|---|---|---|---|---|
| (vii) 良性清除是否否决本轮 Push | **否决**: (vii) 比墓碑对逐分量, 良性清 (现戳 T1->null, 水位 null->T1, real) 对不等即否决本轮, 次轮 A5 核 eff=T1 <= observed 放行; 代价一轮延迟, 如实声明 (格 5) | **不否决**: (vii) 只比 effectiveTombStamp, 良性清 effective 不变, Push 照常 | 只比 effectiveStamp, 良性清不否决 (同 xuse 向) | 断言格 5: 本轮零 Push/SetBaseline, A5 意图逐字不变 / A2 登记 observed=T1 (快照 eff) / A7-A8 不登记; 次轮 Push。不得按 xuse 版写"良性格 (vii) 不否决" |
| 遗留格处置 (水位缺失/旧数据) | absent 与 migrationFence 同读"水位未知", **fail-closed 非破坏**: A5 不判未过期, 清意图 + KeepLocalDegraded(tombstoneAmbiguous) + 计数, 零 Push, **不 DeleteLocal**; A8 cloud 空未知格同理零 Push 降级, 不走 A4 判死; explicit 重存救回 (格 9, 拆格见 §4 次要项) | 遗留消失格 (observed 非空, 现墓碑与水位皆空) 按安全侧**判过期走 A4 等价处置 DeleteLocal**; 字段缺失按 (vi) 否决 | 字段缺失按 (vi) 否决; 无 fence/未知格, 身份重建继承水位 | 断言格 9: 未知格零 Push 且不 DeleteLocal (fence 只证明歧义不证明删除, 不删唯一副本); 与 A5 段"cloud 空 DeleteLocal"的覆盖关系见 §4 次要项。不得按 xuse 版对遗留格 DeleteLocal |
| 水位是否压制 (tombstoneSuppresses 输入) | **压制**: effTombStamp=max(tombStamp, clearedStamp) 为 A4 压制 / A8 无压制 / 保留格 ClearTombstone 前置 (credStamp >= eff) 的统一墓碑输入; 现戳 null 水位 T2 (real) cloud 空走 A4 DeleteLocal (格 11), cloud 非空且 T2 > credStamp 压制零 Push 不输出 ClearTombstone (格 12) | **不压制**: 水位不参与 tombstoneSuppresses, 现墓碑不在场时不压制在场云凭据, ClearTombstone 只在现墓碑非空且 credStamp >= tombStamp 时输出 | 有效戳只统一快照/A2 observed/(vii)/A5 四处, 未列压制输入 | 断言格 11/12 双向: 水位压制格零 Push; 对照格水位 null (known) 同形走 A8 Push; credStamp >= eff 保留格输出 ClearTombstone fold, 等戳凭据胜不变 |

其余形状差异 (实现按准版, 不混写): 准版墓碑对 `(tombStamp, clearedStamp, clearedKind)`, clearedKind ∈ {real, migrationFence}, eff 名 `effTombStamp`, ClearTombstone 为原子 fold + 写层单调/版本 fence 二选一证据门槛 + backfill fence; xuse 版四元组 + 服务端 `ClearTombstone(expectedStamp)` 条件转移 + 回填 null; 先行稿服务端 CAS 清除 + `effectiveStamp`。三版命名/存储形状不同, 硬化代码只出现准版一套命名 (grep 见 §6)。

## 2. attempt1-7 全部阻断逐条映射

计数 (逐清单核): attempt1 9 个 (7872401693) + attempt2 4 个 (7873001737) + attempt3 4 个 (7873178466) + attempt4 3 个 (7874308551) + attempt5 3 个 (7874692206) + attempt6 3 个 (7875011449) = **26 个阻断编号**; attempt7 无新阻断 (PASS 7875477051 / review 6426650487), 见 §2.7。B-TEST 系列每轮单列, 不与功能阻断合并计数。

实现落点实际名: 管线 `flutter-app/lib/core/connector_sync_pipeline.dart` 内 `adjudicate` / `baselineRule` / `tombstoneSuppresses` / `normalizeIntents` / `_sameCloudIdentity` / `effTombStamp` 单点定义; 采集+执行 `flutter-app/lib/core/connector_cloud_sync.dart`; 手势入口+展示 `flutter-app/lib/core/third_party_connectors.dart`; 云详情/写层 `fleet-kit/app/secret_vault.py`。矩阵/回归断言实际名/位置/结果逐行见 §7 (入场门 E1-E12 回填, 取代 §2 旧名)。

### 2.1 attempt1 (9)

| 编号 | 设计落点 | 硬化实现落点 | 矩阵/回归断言名 (实际见 §7.1) |
|---|---|---|---|
| B-CI | 无裁决行 (l10n 裸 CJK 守卫, 设计不覆盖, 原修法保留) | third_party_connectors.dart 标签走 l10n tr 键 | CI l10n 守卫绿 + `见§7.1` |
| B-ROTATE | A7/A8 + §1.4 baselineRule (指纹/基线落后即推, 不以名字缺席为准), I4 | connector_sync_pipeline.dart `baselineRule`/`adjudicate` A7/A8; connector_cloud_sync.dart 执行 Push | `见§7.1` |
| B-RESURRECT | A1/A3/A4 删除传播 + N1 delete/repush 过期核 + I6/I13; v1.4 eff 消失格 (格 1) | `adjudicate` A1/A3/A4; secret_vault.py 墓碑对读写 | `见§7.1`, `见§7.1`, `见§7.1` |
| B-DISCONNECT | §2 身份对齐 (stableId 优先身份键, 云恢复条目进同一去重集) + A9 cloudOnly | `adjudicate` 前置对齐 + `_sameCloudIdentity`; third_party_connectors.dart 重连入口 explicit=save | `见§7.1` |
| B-DEGRADED | A6/A9 usable 否 -> KeepLocalDegraded(expired/noGrant/badShape), N4 展示类分离 (展示永不触发意图变更) | `adjudicate` 展示输出; third_party_connectors.dart 展示层只读展示类 | `见§7.1` |
| B-COPY | §2 名字编码/解析同一规范化函数, 非规范名 snapshot 层拒绝记降级计数 | connector_cloud_sync.dart 名字编解码单点 secretName/tombstoneName | `见§7.1` |
| B-SCOPE | P1 保存手势 explicit=save -> A2 (在线) / A0+G2/N6 (离线登记 repush), N3 explicit 钉死 | third_party_connectors.dart 保存手势置 explicit=save; connector_cloud_sync.dart 采集+执行 | `见§7.1` |
| B-PERF | A0 cloudOk=false 零云写零判死 + I9/I12 (读失败与真空分开, 退避保留, 每轮 1 snapshot + 每 Push/Clear 至多 1 详情重读) | connector_cloud_sync.dart snapshot/cloudOk/退避; `adjudicate` A0 | `见§7.1` |
| B-TEST | §5 生成器与裁决表隔离, 期望由 I1-I16 断言; 历史变体回归集命名带轮次 | flutter-app/test/connector_sync_pipeline_test.dart | 九族: 轮换/墓碑/孤儿/批量断开/重连去重/降级/点号/宕机/保存即推, 逐族断言名回填 |

### 2.2 attempt2 (4)

| 编号 | 设计落点 | 硬化实现落点 | 矩阵/回归断言名 (实际见 §7.1) |
|---|---|---|---|
| B-IDENTITY-R2 | §2 `_sameCloudIdentity` 排他命名空间冲突否决单点 + I10; 原 match/墓碑/去重/认领四处收敛为对齐单点, 不再四处各判 | connector_sync_pipeline.dart `_sameCloudIdentity` + 对齐聚类 | `见§7.1` |
| B-RESURRECT-R2 | 服务端戳为版本权威 (§1.1 serverStamp, §1.5, 管线无墙钟 I2); A1/A3 意图结算 N4 fallback; A0/N6 离线断开登记 delete; 墓碑 PUT 失败保留意图不删凭据 (N4 依赖语义) | `adjudicate` A0/A1/A3; secret_vault.py updatedAt/墓碑对; connector_cloud_sync.dart 意图队列 | `见§7.1`, `见§7.1`, `见§7.1`, `见§7.1` |
| B-CI-R2 | 无裁决行 (测试旧文案断言同步新文案, 设计不覆盖) | third_party_connectors_test.dart 断言同步 | CI analyze-test 绿 + `见§7.1` |
| B-TEST-R2 | §5 + I10/I2/I9 | 管线矩阵测试 | 身份冲突云族/时钟偏移与竞态族/宕机断开族 |

### 2.3 attempt3 (4)

| 编号 | 设计落点 | 硬化实现落点 | 矩阵/回归断言名 (实际见 §7.1) |
|---|---|---|---|
| B-ROTATE-R3 | I3 基线只在 Push 成功或指纹相等时推进, 失败逐字不变; baselineRule baseline==null 且指纹不等恒 CloudWins, 墙钟永不参与 (I2) | `baselineRule`; `adjudicate` A2/A5/A7/A8 + N4 fallback (Push 失败基线不动) | `见§7.1`, `见§7.1` (合法基线误拦计数) |
| B-DELETE-R3 | N7 `normalizeIntents` explicit=save 取代同身份 delete/repush; §2 身份级对齐 (通配展开格消失: 意图按身份一条, 无通配刷队列); N2 重查否决 | `normalizeIntents`; third_party_connectors.dart 重连手势 | `见§7.1`, `见§7.1` (以身份意图格承接, 无通配路径) |
| B-TOMB-GATE-R3 | §1.5 `tombstoneSuppresses` 服务端对服务端单点, 等戳凭据胜; N5 保留格 ClearTombstone; v1.4 清除前 C2 重读改比墓碑对 | `tombstoneSuppresses`/`effTombStamp`; connector_cloud_sync.dart ClearTombstone 执行前重读; secret_vault.py 详情墓碑对 | `见§7.1` |
| B-TEST-R3 | §5 生成式维度 (宕机时点 x 重连身份形 x 时钟偏移 x 基线有无) | 管线矩阵测试 | 五族: 宕机保存轮换恢复/待删后重连/通配身份重连/快钟并发 remove/无基线时钟偏移 |

### 2.4 attempt4 (3)

| 编号 | 设计落点 | 硬化实现落点 | 矩阵/回归断言名 (实际见 §7.1) |
|---|---|---|---|
| B-TOMB-TIE-R4 | §1.5 平局单一: 墓碑严格大于才压制, 等戳凭据胜, ClearTombstone 前置为同一比较否定; I8 + N5; v1.4 以 eff 读 (格 12) | `tombstoneSuppresses(eff, cloud)` 全仓一处 (grep §6.4) | `见§7.1`, `见§7.1` |
| B-DELETE-R4 | N2 重查谓词 (i)(ii)(iii) 只否决不改判 + §3.2/N4 合并写按 qid 结算 + M1-3(a) 登记前锁内复核 raw qid 集 | connector_cloud_sync.dart 执行前重查/队列合并写; `normalizeIntents` | `见§7.1`, `见§7.1` |
| B-TEST-R4 | §5 交错族钩子 (采集后/执行前注入) | 管线矩阵测试 | 等戳平局族/门删墓碑失败族/刷队列交错族 + 合法重连等戳存活计数 |

### 2.5 attempt5 (3)

| 编号 | 设计落点 | 硬化实现落点 | 矩阵/回归断言名 (实际见 §7.1) |
|---|---|---|---|
| B-REPUSH-R5 | A5 未结算 repush 意图被裁决尊重 (I5: 意图结算前同身份 DeleteLocal 永不输出, 显式断开例外 N6); N4 结算以 Push 成功为条件, 失败保留原意图逐字不变 (I14); 密钥读空不得静默放弃: 执行器 Push 返回成败, 读空按 Push 失败 fallback 保留意图 + 计数 (设计未单列 `_storedSecret` 读空行, 硬化对照须在此行明示实际处置, 不得宣称设计已钉死) | `adjudicate` A5; connector_cloud_sync.dart Push 执行器成败返回 | `见§7.1` (非通配/通配以身份意图格承接), `见§7.1` |
| B-DELETE-RETRY-R5 | A3 格 (ii) 等戳重写墓碑拿严格更新戳 (R5 收敛口径保留); N4 fallback: 删凭据失败保留 delete 意图重试, 404 视为成功为执行器结算口径 (设计 fallback 表未单列 404 字面, 硬化须明示) | `adjudicate` A3; connector_cloud_sync.dart remove 执行器; secret_vault.py delete_secret | `见§7.1` |
| B-TEST-R5 | §5 | 管线矩阵测试 | 补推失败族/等戳删凭据失败族 + 同轮存活与重试收敛断言 |

### 2.6 attempt6 (3)

| 编号 | 设计落点 | 硬化实现落点 | 矩阵/回归断言名 (实际见 §7.1) |
|---|---|---|---|
| B-REPUSH-ROTATE-R6 | A5 与 A7 共用同一 `baselineRule` (结构保证, 补推无自有分支); I4 不回滚; N1 A5 origin 分流 (recovery 套基线, explicitSave 强制推只压云值/基线不压墓碑核) | `baselineRule` 单点 (KL4, §3); `adjudicate` A5/A7 | `见§7.1`, `见§7.1` |
| B-REPUSH-SAVE-R6 | A2 Push 失败登记 repush(origin=explicitSave, observed=快照 eff) + A0 离线保存登记 (observed=null, R-D 安全侧); N2 (ii) qid 集重查 + M1-3(a) 登记前复核; 判死前重读队列由采集顺序 (云->本机->队列最后读) + 重查承接 | third_party_connectors.dart 保存手势; `adjudicate` A0/A2/A5; connector_cloud_sync.dart 登记点复核 | `见§7.1`, `见§7.1` |
| B-TEST-R6 | §5 | 管线矩阵测试 | 意图+他机轮换族/离线保存失败+他机墓碑族 (云胜+意图清+降级 / 同轮存活+收敛); R3/R4/R5 全保留计数 |

### 2.7 attempt7 (无新阻断, 三阻断关闭 + KL 承接)

attempt7 PASS (review 6426650487 绑头 `9fdd2347`, CI exact-head 全绿), 无新阻断编号。关闭核验: B-REPUSH-ROTATE-R6 关闭 (裁决+刷队列双入口基线规则), B-REPUSH-SAVE-R6 关闭 (保存失败登记意图+判死前重读), B-TEST-R6 关闭 (R6-1/R6-2 生成式入仓)。硬化不是重修 attempt7, 是把已 PASS 语义收敛为单管线: 上表 26 编号在硬化头须以新管线矩阵全量回归证明不回退 (门槛四件 §5), 任一编号回归红即按该编号阻断。已知限制 KL1-KL4 交设计统一, 映射见 §3; 真机 UNKNOWN。

## 3. KL1-KL4 映射 (原文引 review 6426650487)

| 编号 | 原文 (6426650487) | 设计处置 | 硬化落点/断言 (实际见 §7.1) |
|---|---|---|---|
| KL1 | "快照到 push 窗口: 守卫按刷前快照判定, 快照后落地的他机轮换可能被本轮 push 覆盖 (无服务端 CAS 的 LWW 固有窗口, 轮次级; 输家下轮降级保留本机密钥, 不静默丢)" | **声明限制** (与设计 §8 C1/C3 同源, 服务端条件写另开卡不作前置) + **Push 前重读必选步**: v1.2 M1 谓词 (iv)(v)(vi) + v1.3 M1-1 (vii) 三比 (存在性+fp+墓碑对, v1.4 墓碑对逐分量) + I16; 重读与 Push 之间残余窗口不宣称消除。注: 此 C1 是设计 §8 编号, 与定版条件 C1 (§4) 不是同一件 | connector_cloud_sync.dart Push 执行序列重读步; 矩阵 M1 格: 来源三格 (A2/A5/A7-A8) x 重读五态 (一致/存在性变/fp 变/墓碑变/重读失败) |
| KL2 | "保存与判死 TOCTOU: 意图登记晚于判死重读时刚保存的本机密钥可能被清 (无泄漏/复活/串台, 用户重连恢复; 根治须保存先登记意图再 push, 属设计面)" | **N2 执行前重查**谓词 (i)(ii)(iii) 只否决 + **M1-3(a)** 一切新意图登记点锁内复核 raw qid 集 (断开胜) + M1-3(b) (iii) 身份变不登记格; 采集顺序云->本机->队列最后读 | connector_cloud_sync.dart 重查/登记复核; 矩阵交错族 + 执行中入队 disconnect/save 格 |
| KL3 | "断开且 remove 成功后陈旧补推意图留队 (无裁决影响, 下次保存成功清掉)" | **I7 意图唯一** (`normalizeIntents` 取代规则: explicit=disconnect 取代 repush) + **G3** A5 local 空 SetIntent(null) 清意图 (设计 v1 §8 G3) | `normalizeIntents`; `adjudicate` A5 local 空格; 矩阵 explicit 两值 x 旧意图三态 + local 空清意图断言 |
| KL4 | "基线判定两处同规重复 (刷守卫 + 裁决分支), 设计 v1 单管线统一" | **单点 `baselineRule`**: A5/A7 共用, P4 刷队列/P5 写门裁决代码整体删除, 五路径退化为采集+执行; I1 grep 证据 (§6.1) | connector_sync_pipeline.dart `baselineRule` 唯一定义; 删表清单 |

## 4. 定版条件 C1-C4 逐项 (7887024584, 均为文本钉死或硬化证据门槛, 不构成退回)

### C1 证据门槛硬化为流程闸 (合入检查项, 缺一 M1-1b 未落地)

下列四件列为硬化 PR 合入检查项; **缺任一件, M1-1b 状态回退"未落地", 不得宣称消失格闭合**。四件证据见 §7.7, 状态: **M1-1b 已落地** (与 §7.7 C1 PASS 行一致)。

- [x] C1-a 写层单调 + fold 原子性强制证据, 或版本 fence 证据 (二选一): (a) 写层/服务端拒绝 clearedStamp 减小/回 null/clearedKind real 回退 migrationFence 并记计数, fold 单次原子写 `{tombStamp: null, clearedStamp: max(旧, 被清戳), clearedKind: real}`, 旧版裸删现戳写在写层被 fold 化或拒绝; 或 (b) 低于 v1.4 客户端不得再写该详情的 fence 生效证据。
- [x] C1-b 详情墓碑对读证据: 一次详情读返回 (凭据存在性 + fp + 墓碑对), 水位同路可重读, 原子对读或 cleared->tomb->cleared 三明治校验。
- [x] C1-c grep 全仓唯一 null 写点证据: 使 tombStamp 变 null 的写只有 fold 一处 (命令草稿 §6.3)。
- [x] C1-d 上列三件齐后才可在对照中写"M1-1b 已落地"; 未齐时对照头与 PR 正文保留"M1-1b 未落地"字样。

### C2 A5 判定式加限定 (v1.4.1 一行 diff, 随硬化对照附上, wuse 读回核实, 不另开复核轮)

v1.4 原句 (7886978874 A5 墓碑核段首句) 与 v1.4.1 替换行:

```diff
- 意图过期当且仅当 `effTombStamp > observedTombStamp` (null=-inf, 故 observed=null 且 eff 非空含仅水位非空即过期)。
+ eff 已知时, 过期当且仅当 eff > observed; eff 未知 (absent/migrationFence 未决) 走前置守卫: 不判未过期、零 Push、不 DeleteLocal。
```

注: 替换行后半为定版 C2 原文; 原句括注 (null=-inf, observed=null 且 eff 非空即过期, 含仅水位非空) 在 eff 已知口径下继续有效, 硬化文本若保留括注须置于替换行之后, 不得与未知格守卫冲突。矩阵须含未知格断言 (格 9 拆格, 见次要项) 证明 iff 不覆盖未知格。

### C3 矩阵补钉 (三项入硬化矩阵断言)

- [x] C3-i 显式保存介于他机写戳与清除之间格: observed=T2 (现戳在场登记) -> 清后 eff=T2, 不误杀, Push 恢复/强制推照常。断言实际名见 §7.7 C3(i)
- [x] C3-ii 格 11 压制分支补前提 `eff > credStamp`: 格 11 (现戳 null 水位 T2 real, cloud 空, 无意图) 断言须写明前提; cloud 空时 credStamp 不存在, 前提按"无凭据戳可胜水位"读, 与格 12 (cloud 非空 T2 > credStamp 压制 / credStamp >= eff 保留格 fold) 分开断言, 不得把格 11 写成无条件压制。断言实际名见 §7.7 C3(ii)
- [x] C3-iii A2 重跑路径钉死"重跑重采快照重登记 observed": (vii)/本机谓词否决后 A2 登记 observed=快照 eff 后重跑, 重跑轮重采全份快照并以新快照 eff 重登记口径裁决 (快照滞后显式保存自救路径), 受 M1-3 复核与 (iii) 例外格约束。断言实际名见 §7.7 C3(iii)

### C4 backfill 落地断言

- [x] C4-a backfill CAS/串行化证据: 一次性服务端 backfill 与并发 fold 竞争时后到者读到对方结果再 fold/max, 水位只升不降。
- [x] C4-b "fence 不覆盖 real"实现核对: 现戳为空置 `(backfillStamp, migrationFence)`, 已 real 水位不被 fence 覆盖; backfillStamp 服务端同域生成且严格大于 backfill 前一切既有戳。
- [x] C4-c "非空戳记录 backfill 写值与 fold 重合"实现核对: 现戳非空置 `clearedStamp=现戳, clearedKind=real`, eff 不变, 与 fold 输出重合 (幂等)。
- [x] C4-d backfill 前 pending repush 一次性过期 + explicit 重存救回格 (格 9 救回格: observed=backfillStamp 后 Push 恢复, fold 后 kind=real) 计数可见。

### 次要两项 (不阻断, 入硬化矩阵)

- [x] 格 9 A5 分支按 cloud 空/非空拆格断言: cloud 空未知格 (清意图+降级 tombstoneAmbiguous+计数, 零 Push, 不 DeleteLocal) 与 cloud 非空未知格 (同守卫, 不判未过期, 零 Push, 不 DeleteLocal, 不动云凭据) 分开断言。
- [x] 未知格特定覆盖注明: A5 段"过期处置 cloud 空时 DeleteLocal + 不展示"与 fence 未知格"不 DeleteLocal"冲突时, **以未知格为特定覆盖** (未知格不 DeleteLocal 优先), 硬化对照与代码注释均须注明此覆盖关系, 矩阵以拆格断言钉死。

## 5. 门槛四件清单 (缺一按 B-TEST 阻断不进重审)

| # | 门槛件 | 内容口径 | 证据填空位 |
|---|---|---|---|
| 1 | 上轮全变体自跑 | attempt1-6 全部变体 (P1-P10/A18/R3 P1-P5/R4 平局与交错/R5 C1 与等戳/R6 两族) + attempt7 R6-1/R6-2 在硬化头以新管线矩阵自跑, 含目录测试全套与合法基线误拦/合法重连存活计数 |§7.1 逐行 + exact-head CI |
| 2 | 独立留出集 | 生成器种子预声明, 维度组合留出 (如 intent x explicit x 等戳三维交叉, 及 v1.4 格 1-12 兄弟组合) 不进开发矩阵, 只在对照报数; 留出集与开发矩阵同源抄表不算独立 |§7.4 seed35320 |
| 3 | 删表/改表回归证明 | P4/P5 裁决代码删除清单 (`_flushPendingDeletes`/`repushIfReconnected`/门内平局比较/补推分支/legacyPush 墙钟路径) + I1 grep 证据 (§6); 无表可删处明示单管线声明 |§7.5 grep 原始输出 |
| 4 | 根层管线不变量 | I1-I16 逐条声明 + 矩阵断言对应 (单管线/纯函数/基线只进不退/不回滚/意图不丢不误杀/删除传播/意图唯一/平局单一/失败与真空分开/身份不串台/两轮收敛/性能界/陈旧意图过期/上下文不刷新/explicit 出处/Push 执行门, 含 v1.4 eff 口径与 C2 限定) |§7.6 I1-I16 |

真机: UNKNOWN。

## 6. grep 证据 (命令 + 实跑原始输出见 §7.5)

路径: 客户端 `flutter-app/lib`, 服务端 `fleet-kit/app`。排除测试文件与生成文件时在命令中明示, 不得靠排除藏命中; 每条命中须逐处声明属执行器原语/展示层/单点定义之一。

### 6.1 I1 裁决分支单点

```bash
# 指纹/戳/身份比较只许在管线单点函数内
grep -rnE "fingerprint\s*(==|!=)|cloudFingerprint\s*(==|!=)|credStamp|tombStamp|effTombStamp|_sameCloudIdentity|baselineRule|tombstoneSuppresses|normalizeIntents" flutter-app/lib --include='*.dart'
grep -rnE "connectedAt\s*(<|>|<=|>=)|DateTime\.now" flutter-app/lib/core --include='*.dart'
```

实跑形状 (§7.5): 比较类命中全部落在 `connector_sync_pipeline.dart` 的 `adjudicate`/`baselineRule`/`tombstoneSuppresses`/`_sameCloudIdentity`/`normalizeIntents`/`effTombStamp` 定义内; `connector_cloud_sync.dart`/`third_party_connectors.dart` 命中只剩采集字段搬运、执行器原语、展示读取, 逐处声明清单; 墙钟比较零命中 (展示格式化命中须声明)。路径代码出现指纹/戳/身份比较即 I1 FAIL。

### 6.2 explicit 置位恰两处 (N3/I15)

```bash
grep -rnE "explicit\s*[:=]" flutter-app/lib --include='*.dart'
grep -rn "explicit" flutter-app/lib --include='*.dart'
```

实跑形状 (§7.5): 非 null 置位恰两处, 均在手势入口函数内 (P1 保存手势置 save, P3 断开手势置 disconnect); 其余命中为类型定义、恒 null 传入 (列表/刷队列/程序化重存)、管线内读取。新增第三处置位即 FAIL。

### 6.3 tombStamp 变 null 唯一 fold 写点 (C1-c)

```bash
grep -rnE "tombStamp['\"]?\s*[:=]\s*null|tomb_stamp['\"]?\s*[:=]\s*None|del(ete)?_secret|deleteSecret" flutter-app/lib fleet-kit/app --include='*.dart' --include='*.py'
grep -rn "clearedStamp\|cleared_stamp\|clearedKind\|cleared_kind" flutter-app/lib fleet-kit/app --include='*.dart' --include='*.py'
```

实跑形状 (§7.5): 使 tombStamp 变 null 的写恰一处 fold (客户端 ClearTombstone 执行器调用服务端 fold, 或服务端 fold 函数, 以实际实现为准声明单点在哪一层); 其余 delete 命中为删凭据/删孤儿等非墓碑对写, 逐处声明不触墓碑对; clearedStamp/clearedKind 写点只在 fold + backfill 两处, 读点在详情读/快照/eff 定义。出现第二处裸删现戳写即 C1 未落地。

### 6.4 戳比较单点 (I8 平局单一 + eff 单点)

```bash
grep -rnE "(credStamp|tombStamp|clearedStamp|effTombStamp|observedTombStamp)\s*(<|>|<=|>=|==|!=)" flutter-app/lib fleet-kit/app --include='*.dart' --include='*.py'
grep -rn "effTombStamp\s*=" flutter-app/lib fleet-kit/app --include='*.dart' --include='*.py'
```

实跑形状 (§7.5): 压制比较只在 `tombstoneSuppresses(eff, cloud)` 一处 (严格 >, 等戳凭据胜); A5 过期比较 `eff > observed` 只在 `adjudicate` A5 核一处 (含 C2 未知格前置守卫); (vii) 墓碑对逐分量不等比较只在 Push 重读步一处; `effTombStamp = max(...)` 定义恰一处。门与裁决出现第二套平局方向即 FAIL。

---

材料对不上的地方 (草稿明示, 推 PR 前须消解或保留声明):

2. B-CI/B-CI-R2 (l10n/文案) 设计无裁决行覆盖, 本表按"原修法保留+CI 回归"映射, 不宣称管线关闭。
3. B-REPUSH-R5 的 `_storedSecret` 读空、B-DELETE-RETRY-R5 的 404 视为成功, 设计 fallback 表未单列字面, 已在对应行明示待硬化对照写实际处置。
4. 编号撞名: 设计 §8 C1/C2/C3 (云端竞态) 与定版条件 C1-C4 不是同一套; 本表 §3 KL1 行已注明, PR 评论中引用 C 编号须带前缀 (设计 C1 / 定版 C1)。
5. 三版 v1.4 命名不一致 (effTombStamp/effectiveTombStamp/effectiveStamp), 以 7886978874 的 effTombStamp 为准 (见 §1)。

## 7. 入场门 E1-E12 逐行回填 (wuse 清单 7888163530)

结果口径: 父头 `c5679fa3` exact-head CI 全绿 (analyze-test 763 passed / fleet-kit test 2151 passed 7 skipped / docker / build-windows success, 补证 7887892301); 本回填头只改 docs + 新增留出测试文件, 新头 CI 结果在 PR 补证评论绑 exact head 回填, 未绿不进复核。位置为本头文件:行 (测试定义行)。

### 7.1 E1/E2/E3 attempt1-6 共 26 阻断 + KL1-KL4 实际行 (门槛四件(1) 全变体族)

| 编号 | 实际测试名 | 位置 | 结果 |
|---|---|---|---|
| B-CI | CI l10n 守卫 (analyze-test) | CI run 50632921463 | PASS 父头 |
| B-ROTATE | local backfill, rotate pushes by fingerprint (B-ROTATE) | flutter-app/test/connector_cloud_sync_test.dart:614 | PASS 父头 |
| B-RESURRECT | tombstone stops stale device resurrecting (B-RESURRECT P2); batch disconnect covers cloud-only entries (B-RESURRECT P4); 孤儿清理与补墓碑动作 fallback (N4) | connector_cloud_sync_test.dart:670,701; connector_sync_pipeline_test.dart:719 | PASS 父头 |
| B-DISCONNECT | reconnect adopts cloud accountId, no double (B-DISCONNECT) | connector_cloud_sync_test.dart:749 | PASS 父头 |
| B-DEGRADED | expired and bad-shape cloud entries degraded (B-DEGRADED); A6 不可用降级原因 expired/noGrant/badShape | connector_cloud_sync_test.dart:591; connector_sync_pipeline_test.dart:618 | PASS 父头 |
| B-COPY | secret name round trip incl dotted ids (B-COPY); dotted connector id converges, no repeat push (B-COPY P7) | connector_cloud_sync_test.dart:537,814 | PASS 父头 |
| B-SCOPE | save pushes immediately without list (B-SCOPE P10) | connector_cloud_sync_test.dart:775 | PASS 父头 |
| B-PERF | hub down: no backfill storm, local shown, backoff (B-PERF P9) | connector_cloud_sync_test.dart:791 | PASS 父头 |
| B-TEST | 管线矩阵 60 test + cloud_sync 套件 (上列九族) | connector_sync_pipeline_test.dart:111 起 | PASS 父头 |
| B-IDENTITY-R2 | A18 cloud: same email diff channel no cross-write/kill; same stable diff email matches | connector_cloud_sync_test.dart:830,900 | PASS 父头 |
| B-RESURRECT-R2 | fast-clock stale device cannot resurrect (B-RESURRECT-R2 a); concurrent remove tombstone not erased by push; tombstone PUT failure keeps credential, queue flushes; hub-down disconnect cloud-only does not reappear | connector_cloud_sync_test.dart:923,944,970,994 | PASS 父头 |
| B-CI-R2 | CI analyze-test | CI run 50632921463 | PASS 父头 |
| B-TEST-R2 | 上列 R2 四族 + A18 | connector_cloud_sync_test.dart:830-994 | PASS 父头 |
| B-ROTATE-R3 | R3-1 outage save-rotation retries after recovery; R3-5 no-baseline skew never rolls back cloud rotation | connector_cloud_sync_test.dart:1036,1386 | PASS 父头 |
| B-DELETE-R3 | R3-2 pending-delete cancelled by reconnect; R3-3 wildcard flush skips identity reconnect | connector_cloud_sync_test.dart:1152,1228 | PASS 父头 |
| B-TOMB-GATE-R3 | R3-4 tomb gate server-vs-server, fast clock | connector_cloud_sync_test.dart:1299 | PASS 父头 |
| B-TEST-R3 | R3-1..R3-5 + R3 hold-out: corrupt pending queue marked | connector_cloud_sync_test.dart:1036-1459 | PASS 父头 |
| B-TOMB-TIE-R4 | R4-1 equal-stamp tie: credential wins everywhere; 等戳凭据胜, 严格大于才压制 (I8) | connector_cloud_sync_test.dart:1491; connector_sync_pipeline_test.dart:137 | PASS 父头 |
| B-DELETE-R4 | R4-2 gate delete-tombstone failure at equal stamps; R4-3 flush interleave: save/enqueue/cancel during flush | connector_cloud_sync_test.dart:1567,1603 | PASS 父头 |
| B-TEST-R4 | R4-1..R4-3 三族 | connector_cloud_sync_test.dart:1491-1603 | PASS 父头 |
| B-REPUSH-R5 | R5-1 repush failure keeps reconnect alive until converge | connector_cloud_sync_test.dart:1829 | PASS 父头 |
| B-DELETE-RETRY-R5 | R5-2 equal-stamp credential delete failure retries | connector_cloud_sync_test.dart:1985 | PASS 父头 |
| B-TEST-R5 | R5-1/R5-2 两族 | connector_cloud_sync_test.dart:1829,1985 | PASS 父头 |
| B-REPUSH-ROTATE-R6 | R6-1 repush intent never rolls back other-device rotation | connector_cloud_sync_test.dart:2107 | PASS 父头 |
| B-REPUSH-SAVE-R6 | R6-2 save push failure registers intent, survives tombstone | connector_cloud_sync_test.dart:2281 | PASS 父头 |
| B-TEST-R6 | R6-1/R6-2 + R3/R4/R5 全保留 (上列) | connector_cloud_sync_test.dart:1036-2281 | PASS 父头 |
| attempt7 R6-1/R6-2 | 同 B-REPUSH-ROTATE-R6 / B-REPUSH-SAVE-R6 行 | connector_cloud_sync_test.dart:2107,2281 | PASS 父头 |
| KL1 | 一致放行; 每类变异逐一否决 (I16); S3-1 Clear 后重读三态处置 | connector_sync_pipeline_test.dart:1019,1148 | PASS 父头 |
| KL2 | 登记前复核断开胜: 期望外新增 qid 不登记 (M1-3a); A2 (iii) 身份变化不登记 + identityChanged (M1-3b) | connector_sync_pipeline_test.dart:1131,1112 | PASS 父头 |
| KL3 | normalizeIntents: explicit 取代 / qid 最大 / 同 qid 全丢 (N7/I7); A5 cloud 空未过期 Push 恢复; local 空清意图; 压制删本机 | connector_sync_pipeline_test.dart:163,518 | PASS 父头 |
| KL4 | baselineRule 三判, baseline 空永不猜 (v1 1.4); §7.5 grep G1 单点 | connector_sync_pipeline_test.dart:112 | PASS 父头 |

合法基线误拦计数: baselineRule 三判 + R3-5 + A7 Rotated Push/CloudWins 不推不动基线 (connector_sync_pipeline_test.dart:636) 全 PASS, 误拦 0 (父头 CI)。合法重连存活计数: B-DISCONNECT/R3-2/R4-1/R5-1/R6-2 五族全 PASS, 存活 5/5 族 (父头 CI)。

### 7.2 E7 v1.4 格 1-12 逐格行

| 格 | 实际测试名 | 位置 | 结果 |
|---|---|---|---|
| 1 | 格1 主格: 写 T2 再清 x observed=T1 x cloud 空零 Push 判死 | connector_sync_pipeline_test.dart:731 | PASS 父头 |
| 2 | 格2 良性消失: observed=T1 水位=T1 未过期 Push | connector_sync_pipeline_test.dart:744 | PASS 父头 |
| 3 | 格3+C3(i): 保存介于写戳与清除之间 observed=T2 清后不误杀 | connector_sync_pipeline_test.dart:755 | PASS 父头 |
| 4 | 格4 A0 格: observed=null x 仅水位过期零 Push | connector_sync_pipeline_test.dart:783 | PASS 父头 |
| 5 | 格5 (vii) 良性清除窗内否决, 次轮核放行 | connector_sync_pipeline_test.dart:797 | PASS 父头 |
| 6 | 格6 (vii) 写后清窗内否决, 次轮 A5/A8 均零 Push | connector_sync_pipeline_test.dart:823 | PASS 父头 |
| 7 | 格7 戳变旧未过期; 兄弟格水位新证据过期 | connector_sync_pipeline_test.dart:848 | PASS 父头 |
| 8 | 格8 重读失败 (vi) 三来源分格处置, 零 Push 前提 | connector_sync_pipeline_test.dart:872 | PASS 父头 |
| 9a cloud空 | C2/格9 拆格: 未知 x cloud 空/非空零 Push 不 DeleteLocal 清意图降级 (cloud 空段) | connector_sync_pipeline_test.dart:549 | PASS 父头 |
| 9b cloud非空 | C2/格9 拆格同 test (cloud 非空段); 格9 legacy 救回: A2 Push 后新快照已知 eff 保留格 fold 转 real 计划 | connector_sync_pipeline_test.dart:549,896 | PASS 父头 |
| 10 | 格10 fold 计划面: Clear fallback 重试 + 对变否决 | connector_sync_pipeline_test.dart:923 | PASS 父头 |
| 11 | 格11+C3(ii): 水位压制前提 eff>credStamp; 对照已知空 A8 Push | connector_sync_pipeline_test.dart:944 | PASS 父头 |
| 12 | 格12 cloud 非空水位压制零 Push 不 Clear; cred>=eff 保留 Clear | connector_sync_pipeline_test.dart:962 | PASS 父头 |

### 7.3 E9 C2 / E10 C3 逐行

| 项 | 实际测试名 | 位置 | 结果 |
|---|---|---|---|
| C2 未知xcloud空 | C2/格9 拆格 (cloud 空段: 零 Push 不 DeleteLocal 清意图降级) | connector_sync_pipeline_test.dart:549 | PASS 父头 |
| C2 未知xcloud非空 | C2/格9 拆格 (cloud 非空段: 同守卫不动云凭据) | connector_sync_pipeline_test.dart:549 | PASS 父头 |
| C2 覆盖注明 | 未知格不 DeleteLocal 特定覆盖 A5 cloud 空 DeleteLocal: 本行 + §4 次要项 + 格9a 断言钉死 | docs §4/§7.2 格9a | 已落行 |
| C3(i) | 格3+C3(i) (见 §7.2 格3) | connector_sync_pipeline_test.dart:755 | PASS 父头 |
| C3(ii) | 格11+C3(ii) (见 §7.2 格11) | connector_sync_pipeline_test.dart:944 | PASS 父头 |
| C3(iii) | C3(iii) A2 重跑重采重登记: 新快照 eff 决定 observed | connector_sync_pipeline_test.dart:979 | PASS 父头 |

### 7.4 E4 门槛四件(2) 独立留出集

种子预声明: **35320**, 生成规则 LCG `state=(state*1103515245+12345)&0x7fffffff`, 取 `(state>>16)%n` (低位相关, 首跑计数为零已修正并披露), 对照评论先于本头推头声明, 结果后不改种子/不变量。维度全表: intent{none,delete,repushRecovery,repushExplicitSave} x explicit{none,save,disconnect} x stampRel{eff<observed,eff=observed,eff>observed,observedNull} x pair{knownEmpty,tomb,water,absent,fence} x cloud{present,empty} x cloudOk{true,false}, LCG 抽样 240 兄弟组合。独立性: 独立文件 `flutter-app/test/connector_sync_pipeline_holdout_test.dart`, 不 import 开发矩阵助手/期望表, 期望只由不变量 (cloudOk=false 零云写 / 未知对零 Push, 非 delete 意图不 DeleteLocal (C2 管 A5/A8, A3 delete 为用户意图) / eff>observed 零 Push) + 正向两例 (knownEmpty Push, explicitSave eff<=observed Push) + 等戳凭据胜推出; 组合为生成抽样, 非开发矩阵逐格命名组合抄表。逐例行: holdout seed35320 generated invariants (240 cases) :15; holdout positive: knownEmpty cloud empty local pushes :126; holdout positive: explicitSave repush eff<=observed pushes :140; holdout equal stamp credential wins, eff+1 suppresses :162。结果: 本头 CI 补证绑 exact head (父头无此文件, 不宣称父头 PASS)。

### 7.5 E5 门槛四件(3) 删表/grep 原始输出 (本头实跑, 节选逐命中声明)

G1 单点函数管线外命中 (grep baselineRule|tombstoneSuppresses|effTombStamp|normalizeIntents, 排除管线文件): connector_cloud_sync.dart:7 import show (采集搬运); :79/:859/:900 注释; :902 effTombStamp(pair) 调用单点 (采集读); third_party_connectors.dart:2468 effTombStamp(afterPair) 登记 observed (执行器搬运)。baselineRule/tombstoneSuppresses/normalizeIntents 管线外零命中 = 单点定义成立。
G2 explicit 置位: grep `explicit\s*[:=]` 命中管线内比较/注释 (connector_sync_pipeline.dart:849,869,871,891,902,904,934,939 读取) + third_party_connectors.dart:2015 explicit: input.explicit (搬运), :2444 explicit == null (读取), :2590 explicit: ExplicitAction.save (**置位1 保存手势**), :2636 explicit: ExplicitAction.disconnect (**置位2 断开手势**), :3609 explicit: explicit (搬运)。非 null 置位恰两处成立。
G3 唯一 null 写点: deleteSecret 命中 api_client.dart:544 定义 (原语); connector_cloud_sync.dart:353 deleteSecret(secretName) 删凭据 (非墓碑对); :371 deleteSecret(tombstoneName) **唯一 fold 入口** (服务端 fold); :553 注释; :706 tombStamp: accum.tombPresent ? accum.tombStamp : null (采集映射非云写); :786 tombStamp = null (采集累加器本地变量非云写); pipeline:124,131,138 TombstonePair 构造 null (类型构造非云写); secrets_page.dart:1177 deleteSecret(secret.name) 手动删 (服务端 fold 化, 裸删不丢水位)。云写使 tombStamp 变 null 只有 :371 fold 一处。
G4 戳比较: 管线外命中 connector_cloud_sync.dart:246 注释, :629 tombStamp == null (存在性读), :768 clearedStamp == clearedStamp (对相等比较, (vii) 分量), third_party_connectors.dart:1568 observedTombStamp == draft (意图去重读), :1589 != null (存在性读); 压制/过期方向比较只在管线 tombstoneSuppresses/adjudicate。
G5 删表: grep `_flushPendingDeletes|repushIfReconnected` flutter-app/lib 仅 third_party_connectors.dart:1400 删表注释一行, 无定义无调用; legacyPush 零命中; 门内平局比较/补推分支由 G1/G4 单点覆盖; DateTime.now 命中均为非裁决模块 (agent_state/api_client/embedded_hub 等展示/缓存), connector_cloud_sync.dart:93 _now 注入为退避时钟非裁决墙钟。

### 7.6 E6 门槛四件(4) I1-I16 逐条行

| 不变量 | 声明 (含 v1.4 eff/C2 口径) | 实际断言名:位置 | 结果 |
|---|---|---|---|
| I1 | 裁决分支单点管线 | §7.5 G1/G4 grep | PASS 本头 grep |
| I2 | 管线无墙钟, 服务端戳权威 | §7.5 G5 + fast-clock 族 connector_cloud_sync_test.dart:923 | PASS 父头 |
| I3 | 基线只随 Push/相等推进 | I3/I4: 无 explicit 无意图时基线只随 Push/相等 :1215 | PASS 父头 |
| I4 | 不回滚他机轮换 | R6-1 :2107 (connector_cloud_sync_test) | PASS 父头 |
| I5 | 意图结算依赖/fallback | I5: 结算依赖与 fallback 保留/登记逐格 :1260 | PASS 父头 |
| I6 | 删除传播不复活 (eff 口径) | I6: disconnect 结算后他机判死/不展示, 旧 repush 不复活 :1302 | PASS 父头 |
| I7 | 意图唯一 normalize | normalizeIntents :163 | PASS 父头 |
| I8 | 平局单一等戳凭据胜 (eff) | I8: 戳关系生成式双向 :1322 | PASS 父头 |
| I9 | 失败与真空分开 cloudOk=false 零云写 | I9: cloudOk=false 全组合零云写 :1171 | PASS 父头 |
| I10 | 身份不串台 | A18 :830 (connector_cloud_sync_test) | PASS 父头 |
| I11 | 两轮收敛 ((vii) 否决次轮放行) | 格5 :797, 格6 :823 | PASS 父头 |
| I12 | 性能界每轮 1 snapshot | B-PERF :791 (connector_cloud_sync_test) | PASS 父头 |
| I13 | 陈旧意图过期零云删/零 Push (C2 未知除外) | I13: delete 过期零云删 / repush 过期零 Push 生成式 :1346 | PASS 父头 |
| I14 | 上下文不刷新逐字保留 | 格5 意图逐字不变 :797 + I5 :1260 | PASS 父头 |
| I15 | explicit 出处恰两手势 | §7.5 G2 grep | PASS 本头 grep |
| I16 | Push 执行门否决只否决不改判 | I16: 否决处置不含 SetBaseline/SetIntent(null) :1388; 一致放行每类变异否决 :1019 | PASS 父头 |

(位置未注文件者为 connector_sync_pipeline_test.dart。)

### 7.7 E8 C1 / E11 C4 逐行 (vault 15 例映射)

| 项 | 实际测试名 | 位置 | 结果 |
|---|---|---|---|
| C1-a fold 原子 | test_fold_delete_is_atomic_and_leaves_waterline | fleet-kit/tests/test_secret_vault_cleared.py:122 | PASS 父头 |
| C1-a 裸删 fold | test_bare_delete_of_legacy_tombstone_folds | test_secret_vault_cleared.py:153 | PASS 父头 |
| C1-a put deleted=false | test_fold_put_deleted_false | test_secret_vault_cleared.py:166 | PASS 父头 |
| C1-a 单调拒绝 | test_cleared_monotonic_rejections | test_secret_vault_cleared.py:184 | PASS 父头 |
| C1-a cleared 删保护 | test_cleared_delete_rejected | test_secret_vault_cleared.py:208 | PASS 父头 |
| C1-a 设戳>eff | test_tombstone_stamp_strictly_above_eff | test_secret_vault_cleared.py:217 | PASS 父头 |
| C1-a marker ensure | test_credential_put_creates_known_null_marker | test_secret_vault_cleared.py:232 | PASS 父头 |
| C1-a 并发 | test_concurrent_fold_vs_tombstone_put | test_secret_vault_cleared.py:390 | PASS 父头 |
| C1-b 详情 join | test_detail_echoes_pair_never_key | test_secret_vault_cleared.py:339 | PASS 父头 |
| C1-b 权限 | test_pair_records_grants_expiry_and_agent_refusal | test_secret_vault_cleared.py:359 | PASS 父头 |
| C1-b 损坏 fail-closed | test_corrupt_cleared_fails_closed | test_secret_vault_cleared.py:377 | PASS 父头 |
| C1-c grep 唯一 null | §7.5 G3 | docs §7.5 | PASS 本头 grep |
| C1-d 旧客户端兼容 | fold 后 tombstone 行消失断言在 test_fold_delete_is_atomic_and_leaves_waterline; cleared 前缀旧客户端不可见为存储形状声明 (docs 头) | test_secret_vault_cleared.py:122 | PASS 父头 |
| C4-a backfill 串行 | test_backfill_fences_legacy_credential; test_concurrent_fold_vs_tombstone_put | test_secret_vault_cleared.py:251,390 | PASS 父头 |
| C4-b fence 不覆盖 real | test_backfill_idempotent_and_fence_never_overwrites_real | test_secret_vault_cleared.py:292 | PASS 父头 |
| C4-c 非空戳 fold 重合 | test_backfill_tombstone_real_cell_fold_idempotent | test_secret_vault_cleared.py:273 | PASS 父头 |
| C4-d 无记录不触发/救回 | test_backfill_not_triggered_without_connector_records; fence 救回端到端 test_fence_rescue_delete_tombstone_converts_to_real + 未救回/PUT fold/并存三格 (test_secret_vault_cleared.py 新增); 格9 次轮 A7 Push 不重复 Clear (connector_sync_pipeline_test.dart 格9) | test_secret_vault_cleared.py:322 + 新增救回四例 | PASS 本头 CI |

### 7.8 E12 六项行为变更设计条款行

| # | 行为变更 | 设计条款 | 测试行 |
|---|---|---|---|
| 1 | 遗留 repush observed=null eff 非空过期判死 | v1.4 A5 过期式 + C2 eff 已知限定 (7886978874/7887024584) | 格4 :783 |
| 2 | 离线保存 observed=null 恢复后 eff 非空须重存 | v1 A0/G2 登记 + v1.4 A5 过期式; 实现取舍声明: snapshot 可达面 observed=eff 保留, 与设计不冲突 (无条款保证离线 observed=null 必推) | A0 离线保存 :239; 格4 :783 |
| 3 | 本机独有 pair absent 零 Push 须重存 | v1.4 未知格 fail-closed + C2 守卫 + 格9 救回 | A8 未知零 Push :663; 格9 :896 |
| 4 | 通配 delete 遗留展开只云独有无同身份带密钥 | v1 §2 身份对齐 + A3 delete 五格; 实现取舍: 通配为遗留输入形态, 展开后仍按身份意图裁决, 不冲突 | R3-3 :1228 (connector_cloud_sync_test) |
| 5 | 部分对映射三态 | v1.4 墓碑对 + 架构补充双记录 (docs 头存储形状) | eff 三判 :144 |
| 6 | key 空保存走断开/保存目标去重/断开失败 target=快照 fp | v1 P1/P3 手势 + N1 delete target + 格 a 过期 | 格 a :342; B-DISCONNECT :749 |

(位置未注文件者为 connector_sync_pipeline_test.dart。) 真机 UNKNOWN。

