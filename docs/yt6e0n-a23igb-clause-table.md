# #yt6e0n/#a23igb 条件对照表 (wuse 预审 #g583o5 C1-C6/D1-D6)
2026-12-25 ET。落仓 PR #438; 真演练/真机 UNKNOWN, 不自验自销,
wuse exact-head 复核、muse 验收。

| 条件 | 落点 | 判别测试 |
|---|---|---|
| C1 生产零新增归因 | 基线 max id+时间+known_non_drill_sources 注册表, 逐条 source=origin 精确归因, 演练 marker `yt6e0n-restore-drill`=0 且无未归因才 PASS, 含删/改+清理后二次复查 | `test_non_drill_new_listed_pass`, `test_b2_pinned_drill_source_contract` |
| C2 比对源钉 manifest | manifest 类型化 schema 必填缺失/垃圾类型 FAIL, 核心表计数+shared-files 清单, 抽样固定 20 (<20 取全部), 字段清单写明且双侧必 present | `test_pass` (ManifestTest), `test_b3_sample_fields_present_and_fixed_size`, `test_b4_typed_manifest_files_paths_and_forbidden_families` |
| C3 冒烟依赖 | 隔离测试账号/agent, 禁真实密码声明判定, 外部依赖 mock/声明 | `test_smoke_pass_and_failures` |
| C4 RTO 分段/RPO 间隔/版本 | 下载->冒烟+私钥等待单列双口径 4h, RPO 24h+相邻间隔, 镜像/schema 对齐+迁移声明 | `test_pass_segmented_recomputable`, `test_version_pass_and_migration_variants` |
| C5 清理残留 | 容器/卷/临时目录/网络扫描, 未扫描 FAIL, tmpfs 优先, trap 幂等 | `test_cleanup_pass_residue_and_unscanned_fail`, `test_cleanup_network_residue_fails` |
| C6 manifest 信任 | 哈希另路留档比对, 同源只防损坏不防篡改标注 | `test_manifest_trust` |
| D1 幂等去重 | call_id 唯一, attempt 行关联 parent, hub 覆盖 self 保留独有字段, 故障注入验不重复 | `test_same_call_id_idempotent`, `test_preferred_429_auto_fallback_and_no_double_billing` |
| D2 覆盖率分母 | 来源钉死调用日志, attempt/call 写明, 不可知标未知, <50% 标注+补记动作, 重复 id invalid 不静默折叠 | `test_unknown_denominator_no_percentage`, `test_low_coverage_labelled_with_actions`, `test_b5_coverage_and_legacy_duplicates_never_silent` |
| D3 一周窗口 | ET 起止/cutoff/未平处置, 差异非 0 不对平, 先 24h, 冻结窗口补记出修订版, NULL 不对平 | `test_views_and_reconciled_when_diff_zero`, `test_week_window_et_and_late_cutoff`, `test_b3_unknown_never_reconciled` |
| D4 价表/legacy/GPU | 价表版本来源, 未知 NULL 不估, legacy 不重复计+取代告警+重复 entry_id 标记只计一次, GPU 来源+份额和 <=1 | `test_price_table_version_and_source_stored`, `test_legacy_not_double_counted_with_new_usd`, `test_b5_strict_construction_and_price_tokens` |
| D5 路由触发/抽检 | 429/503/空/超时/连接错误/截断/格式坏, Retry-After 退避, 切换上限 3, 抽检样本/判定/降级阈值, 表位置/版本/审计 | `test_all_triggers_switch`, `test_switch_cap_stops_and_reports`, `test_thresholds_pinned`, `test_b6_malformed_cost_routing_fail_closed` |
| D6 AMD 到期 | 不写死未核日期, 实测不可用为准下移记原因 | `test_amd_whitelist_first_own_token_last` |

## PR #438 FAIL B1-B6 根修对照 (wuse #aim0uk, review 6508824041)
2026-12-25 ET。验证层根修, 不逐变体打补丁。真演练/真机 UNKNOWN。

| 项 | 根修 | 判别测试 |
|---|---|---|
| B1 aggregate 空过 | 恰好 9 个 REQUIRED_SECTIONS + 每节最小检查数 + 状态与检查推导一致, 缺/多/畸形/零检查/矛盾 FAIL | `test_b1_vacuous_aggregate_never_passes` |
| B2 生产零新增 | post-baseline mutation {id,kind,source}: 旧行 update/delete 照常归因, insert id<=baseline fail-closed, 陈旧时间戳 FAIL (来源契约已被 B1-B7 轮 B2 精确 marker 取代) | `test_b2_old_row_update_delete_and_source_variants` |
| B3 对平未知 | NULL != 对平: 任一单位任一侧 NULL 阻断, 唯一出口显式 not_applicable_units 声明并记录, call_id 集合一致+无重复+日志非空 | `test_b3_unknown_never_reconciled` |
| B4 manifest/抽样/secrets | 严格 int>=0 计数+核心表集精确, shared_files 路径归一化唯一, secrets 严格计数, 抽样字段恰为 SAMPLE_FIELDS, restored id 集与备份精确一致, 禁键 camel/snake/kebab 归一化 | `test_b4_manifest_sample_secrets_forbidden_variants` |
| B5 价/GPU/attempt | 他模型价不适用, allocated 必须 gpu_job_id 且校验器不静默跳过, share 全 association 范围校验且仅 allocated 可带, attempt_index 严格 int | `test_b5_price_gpu_attempt_validity` |
| B6 格式坏分类 | content 必须 str, message/choice 必须 dict, status 严格 int, data 解包限深, usage/retry-after 严格过滤, 永不崩 | `test_b6_malformed_classify_never_crashes` |

## PR #438 FAIL B1-B7 根修对照 (wuse #ebo724, review 6508926013)
2026-12-25 ET。作者逐条回复 comment 8070521268 后推新头。
验证/归一化层根修, sibling 变体全钉测试。真演练/真机 UNKNOWN。

| 项 | 根修 | 判别测试 |
|---|---|---|
| B1 aggregate identity | verifier-emitted section registry: PASS 须恰为允许检查名集, 重复检查名 FAIL, evidence 恰为 allowlist 键集+类型 sanity; 伪造 x 检查/空 evidence 不能 PASS | `test_b1_registry_exact_check_sets_and_evidence_allowlist` |
| B2 来源契约 | 精确 marker `yt6e0n-restore-drill` 钉 code+runbook; source 与 origin 必双 present 且精确相等; 非演练来源须基线 known_non_drill_sources 注册; 别名/不一致未归因 FAIL, 子串推断退役 | `test_b2_pinned_drill_source_contract` |
| B3 抽样空过 | 样本固定恰 20, 参数不能缩小/放大, 空总体 FAIL; 每抽样字段双侧必 present 才比对, 双侧缺失是差异 | `test_b3_sample_fields_present_and_fixed_size` |
| B4 manifest/evidence | 类型化 manifest schema (恰字段集/字符串/可解析时间/严格 int schema); files 与 shared_files 同路径归一化 (重复/穿越/绝对/盘符 FAIL); evidence allowlist 姿态+禁键 key/auth/session/pwd/passphrase/ssh 家族 | `test_b4_typed_manifest_files_paths_and_forbidden_families` |
| B5 重复/有效性 | coverage 重复 id status=invalid 无百分比并点名; legacy 重复 entry_id 标记只计一次; gpu/usd 元数据无金额也须自洽, bogus 拒绝; price_usd 严格 int token, bool/负/浮拒绝 | `test_b5_coverage_and_legacy_duplicates_never_silent`, `test_b5_strict_construction_and_price_tokens` |
| B6 畸形崩溃/路由 | 验证层回 FAIL verdict/不对平结果不崩 (timing/reconcile/sample 等); sample_size_for_week 严格 int 显式 ValueError; route_call ConnectionError 记失败 attempt 并替补, pinned 停 | `test_b6_malformed_drill_inputs_fail_closed`, `test_b6_malformed_cost_routing_fail_closed` |
| B7 条款->测试 | 本表 C1-C6/D1-D6 每行点名判别测试, B1-B7 每行点名 sibling 测试 | 本表 (测试名与仓内测试逐一对应) |
| CI 红 | exact-head test 失败为 `test_hub_job_queue.py::test_active_dedup_suppresses_duplicate` (claim_next 返回 None), 本 PR diff 不碰 job queue; 本地复跑结果与新头 CI 见 PR 新头评论, CI 不绿不请复审 | `test_active_dedup_suppresses_duplicate` (既有) |

## PR #438 FAIL B1-B4 根修对照 (wuse review 6509006140, exact-head d8768e94)
2026-12-25 ET。作者逐条回复 comment 8078953982 后推新头。验证层根修。真演练/真机 UNKNOWN。

| 项 | 根修 | 判别测试 |
|---|---|---|
| B1 evidence sanity | timing evidence 解析 raw 时间戳重算 rto/rpo/gap/key_wait/incl 并要求一致, 秒数范围+incl=rto+key_wait, 阈值钉 verifier 常量 (段内 verify_timing 同钉), key-wait 双形式须一致; sibling: sample diff_count/production 计数严格 int (False 拒), sampled_ids 类型化唯一, smoke dep 条目校验, trust annotation 精确对应 | `test_b1_timing_evidence_recomputed_and_thresholds_pinned` |
| B2 抽样崩溃/松等 | id 类型/可哈希先于 set/dict 校验 (双侧), unhashable 回 FAIL 不崩; 字段递归严格 type+value 等 (1/True/1.0/"1" 不互等) | `test_b2_unhashable_id_and_strict_field_equality` |
| B3 classify 掩盖状态 | data 解包原样递归, 不强制 status 200; 内层声明 status 照单 (非 200 http_<status>, 非 int malformed) | `test_b3_inner_status_not_masked_by_unwrap` |
| B4 schema_before 垃圾 | 段内显式 schema_before_typed 检查 (严格 int>=1 或 None), registry 检查集同步 | `test_b4_schema_before_typed_at_section_layer` |
