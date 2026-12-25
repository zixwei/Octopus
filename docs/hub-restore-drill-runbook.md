# #yt6e0n 备份恢复演练 Runbook (实施件, 树外)

已读铁律 v2.0。适用: R-02、R-03、G-10、G-14。
状态: **真演练未跑, UNKNOWN**。本文件 + `hub_restore_drill_verify.py`
已落仓 PR #438, 交 wuse exact-head 复核、muse 验收, 不自验自销。
禁删数据、禁碰生产写路径。
来源: 方案 `yt6e0n-a23igb-PROPOSAL.md` 一节 (含 AMD 二读折入 1-6)、
wuse 预审条件 C1-C6 (#g583o5)、既有脚本 `hub-restore-drill.sh`
(只读参考: 私钥 stdin、临时目录 700、trap 清理、network none)。

## 判定逻辑

全部判定在 `hub_restore_drill_verify.py` 纯逻辑函数里 (无 I/O、无网络):
`verify_manifest` / `sample_tasks` / `verify_secrets_metadata` /
`verify_production_zero` / `verify_timing` / `verify_version_alignment` /
`verify_cleanup` / `verify_manifest_trust` / `verify_smoke` / `aggregate`。
任一 FAIL 整演 FAIL; PASS 须全部 PASS, 且每节检查名集与 evidence
键集须恰为 verifier registry/allowlist (伪造检查/空 evidence 不能
PASS)。执行者只采集证据
(计数/哈希/时间戳/扫描结果) 喂给判定函数, 不在脚本里另写判定。

## 全链步骤

0. 前置: 主人放行真演练; 确认 manifest 含核心表计数 + shared-files
   清单 (C2), 缺则先补 manifest 再演, 不带缺演。manifest 哈希先另路
   留档 (帖/卡, C6), 演练时与实算哈希比对; 对象与 manifest 同源时
   证据标注「只防损坏不防篡改」。
1. 生产基线 (只读): 记录通知/任务事件的 max id + 时间 (C1), 以及
   镜像/schema 版本; 同时声明本窗合法生产来源注册表
   `known_non_drill_sources` (采集器逐条归因的唯一非演练来源集)。
   只读查询, 不写生产。
2. 计时起点: `drill_start` = 演练启动; 私钥取得/人工等待单独计时
   (`key_wait_start/end` 或秒数, 无等待记 0, 不许不报)。
   `download_start` = 开始取备份对象+manifest 的时刻 (含 manifest
   校验在 RTO 内, 不许把校验/编排挪到计时外)。
3. 取最新备份对象 + 外部 manifest; 先验对象 sha256 与 manifest 一致,
   不符 FAIL 停。记录对象存储侧 created 时间, 与 manifest
   `backup_created_at` 交叉核 (差 >300s FAIL, 防自报时间戳)。
4. 私钥经 stdin 管道传入解密 (**不落盘、不进日志、不进环境变量**,
   沿既有脚本做法); 解密材料优先 tmpfs, 次选 700 权限临时目录;
   解密后逐文件 sha256 对 manifest, 任一不符 FAIL。
5. 起隔离 Hub 前关全部对外副作用:
   - 容器 `--network none` (物理断出站: 通知/wake/webhook/定时出站);
   - `AI_FLEET_ADAPTER_AUTO_WAKE=0`;
   - 独立命名空间/临时数据卷, 只读凭据取备份; 不挂生产卷、不连生产 DB;
   - 证据附隔离容器挂载清单与环境变量**名**清单 (只记名不记值),
     证明无生产卷/生产凭据 (方案 AMD 折入 #1);
   - 记录 Hub 镜像与 schema 版本 (迁移前/后、迁移是否执行, C4)。
6. 精确比对 (源 = 备份 manifest/备份内快照, 不是生产 live, C2):
   - 核心表 tasks/agents/secrets(元数据) 行数与 manifest 精确相等;
   - 任务抽样固定恰 20 张 (参数不能缩小/放大): 种子在演练启动时定
     并记证据 (不预先公开、不跨演练复用), 固定种子抽样, 总体 <20
     取全部并标注, 空总体 FAIL; 字段清单
     `id/title/status/assignee/created_by/created_at/updated_at/details`
     每字段备份/恢复双侧必 present 才逐字比对 (双侧缺失是差异),
     任一差异整演 FAIL, **不换样本重抽**; 证据只记差异字段名,
     不记正文;
   - secrets 只记元数据行数 + vault 解密 n/n (隔离容器内用恢复出的
     主密钥解密, 不连外部 vault 服务), 绝不记值/可还原片段 (R-03)。
     限制标注: 行数+n/n 证明不了 secret 内容未被等量替换, 靠逐文件
     sha256 覆盖完整性。
   - 计数在冒烟**之前**取 (冒烟会建卡/派单, 之后计数必然变化)。
7. 冒烟四步 (隔离实例内, C3): 登录/建卡/派单/ack 全过, 任一失败
   FAIL。登录用隔离测试账号/本地 auth, **禁真实用户密码** (证据
   声明 `real_password_used=false`); 派单/ack 对象为隔离内测试
   agent; 外部身份/消息依赖 mock 或声明不依赖, 逐项列明。
   `smoke_complete` = 四步全过时刻。
8. 生产侧零新增归因 (C1/B2 精确来源契约): 复查基线后新增的
   通知/任务事件 (含 insert/update/delete), 每条事件必须带
   `source` 与 `origin` 且两者精确相等。演练致生产变更的唯一
   marker 钉死为 `yt6e0n-restore-drill` (source=origin=该值);
   别名 (restore-test/sandbox/rehearsal/yt6e0n 等)、子串推断、
   source/origin 不一致一律未归因 FAIL。非演练来源必须在基线
   `known_non_drill_sources` 注册表内, 未注册来源未归因 FAIL。
   演练 marker 变更 =0 且无未归因才 PASS, 非演练新增列数说明。
   延迟提交防漏: 清理后再复查一次。字面零新增只在另行声明
   静默窗时才适用。
9. RTO/RPO 判定 (C4, 原始时间戳全留档可复算):
   - RTO 主口径 = download_start -> smoke_complete; 含等待口径 =
     主口径 + 私钥/人工等待; 两口径都对临时阈值 RTO<=4h;
   - RPO = backup_created_at -> drill_start, 对 RPO<=24h;
   - 另报相邻两次成功备份间隔, 对 24h (防挑时点小 RPO);
   - 演练后按实测修订阈值并写明修订日期。
10. 清理 (C5): `trap` 幂等清理 (可重复执行不报错): 销毁隔离容器、
    卷、网络、临时目录/tmpfs; kill/重启后重跑清理仍幂等; 清理后
    扫描容器/卷/临时目录/网络残留 (按演练命名前缀+标签双查),
    证据记扫描结果与时间; 未扫描不算干净。演练全程不删生产任何对象。
11. 证据留档 (只记计数与校验和): 见下清单; `aggregate()` 整演判定,
    证据含 secret/password/credential 等键名直接 FAIL。
12. 私钥第二保管限制标注: 现行单路径 (Crosswalk secret), 不阻塞
    首演, 证据中标注此限制; 第二保管定案后补演第二路径, 两次都过
    才算闭环。

## 证据字段清单

| 组 | 字段 |
|---|---|
| 备份 | 备份对象名、backup_created_at、对象存储 created 时间、相邻上次成功备份时间、对象 sha256、manifest sha256 (实算+另路留档值)、同源标注 |
| 完整性 | 逐文件 sha256 结果、文件数、shared-files 数与比对结果 |
| 计数 | tasks/agents/secrets 元数据行数 (manifest vs 恢复)、vault 解密 n/n |
| 抽样 | 种子、总体数、抽样 id 清单、字段清单、差异数与差异字段名、总体<20 标注 |
| 隔离 | 挂载清单、环境变量名清单、--network none 与 auto-wake=0 确认 |
| 版本 | manifest/runtime 镜像、schema 迁移前/后、迁移是否执行 |
| 冒烟 | 四步结果、测试账号/agent 声明、禁真实密码声明、外部依赖清单 |
| 生产侧 | 基线 max id+时间+known_non_drill_sources 注册表、演练 marker `yt6e0n-restore-drill`、新增归因计数 (演练/非演练/未归因)、二次复查结果 |
| 计时 | 全部原始时间戳、RTO 双口径、RPO、相邻备份间隔、阈值与逐项判定 |
| 清理 | 容器/卷/临时目录/网络扫描结果、扫描时间 |
| 限制 | 私钥第二保管未定案标注、secrets 内容等量替换不可证标注 |

## AMD 二读 (本实施件)

实调 AMD Token Lab **Qwen4-35B-A3B** (白名单, models 先核 id,
2026-12-25 ET, status 200, prompt 298/completion 2011 tokens,
cost 0.0001512 点; 首调 content 为空只回 reasoning, 同模型重调
得 6 条, 原始返回存 `amd-qwen-raw.json`)。采纳并已折入:
1. 抽样种子可预测 -> 种子演练启动时定、不预公开不复用 (步骤 6);
   逐文件 sha256 覆盖全量完整性, 抽样只验字段级恢复。
2. secrets 等量替换不可证 -> 限制标注 + vault 解密在隔离容器内
   用恢复主密钥、不连外部服务 (步骤 6)。
3. 生产归因只检新增漏删/改 -> 归因含 insert/update/delete +
   清理后二次复查防延迟提交 (步骤 8)。
4. RTO 计时外挪校验/编排 -> download_start 定义含 manifest 校验
   (步骤 2)。
5. RPO 时间戳自报 -> 对象存储 created 时间交叉核, 已进判定逻辑
   `backup_time_cross_checked` + 测试。
6. 证据禁键漏检/清理只扫标签 -> 禁键扩 credential/passwd/
   authorization/cookie, 清理扫描加网络 + 前缀/标签双查, 已进
   判定逻辑 + 测试。值级扫描不做 (证据本就不该有值), 靠
   aggregate 禁键 + 人工审证据。

## 未验项

- 真演练未跑: UNKNOWN (等主人放行落仓后真演)。
- manifest 现行是否含核心表计数+shared-files 清单: 未核 (步骤 0
  前置核, 缺则先补)。
- 私钥第二保管: 未定案, 限制标注中。
