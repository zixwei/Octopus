# #yt6e0n/#a23igb 条件对照表 (wuse 预审 #g583o5 C1-C6/D1-D6)
2026-12-25 ET。实施件树外完成, 测试亲跑: drill 34 OK, cost/routing 27 OK。
克隆仓触发执行风险检查, 落仓/PR/真演练等主人放行; 真机/真演练 UNKNOWN。

| 条件 | 落点 |
|---|---|
| C1 生产零新增归因 | drill verify: 基线 max id+时间, 逐条归因, 演练来源=0且无未归因才PASS, 含删/改+清理后二次复查 |
| C2 比对源钉 manifest | manifest必填缺失FAIL, 核心表计数+shared-files清单, 抽样<20取全部, 字段清单写明 |
| C3 冒烟依赖 | 隔离测试账号/agent, 禁真实密码声明判定, 外部依赖mock/声明 |
| C4 RTO分段/RPO间隔/版本 | 下载->冒烟+私钥等待单列双口径4h, RPO 24h+相邻间隔, 镜像/schema对齐+迁移声明 |
| C5 清理残留 | 容器/卷/临时目录/网络扫描, 未扫描FAIL, tmpfs优先, trap幂等 |
| C6 manifest信任 | 哈希另路留档比对, 同源只防损坏不防篡改标注 |
| D1 幂等去重 | call_id唯一, attempt行关联parent, hub覆盖self保留独有字段, 故障注入验不重复 |
| D2 覆盖率分母 | 来源钉死调用日志, attempt/call写明, 不可知标未知, <50%标注+补记动作 |
| D3 一周窗口 | ET起止/cutoff/未平处置, 差异非0不对平, 先24h, 冻结窗口补记出修订版 |
| D4 价表/legacy/GPU | 价表版本来源, 未知NULL不估, legacy不重复计+取代告警, GPU来源+份额和<=1 |
| D5 路由触发/抽检 | 429/503/空/超时/截断/格式坏, Retry-After退避, 切换上限3, 抽检样本/判定/降级阈值, 表位置/版本/审计 |
| D6 AMD到期 | 不写死未核日期, 实测不可用为准下移记原因 |

AMD: #yt6e0n Qwen4-35B-A3B 二读200采纳6条; #a23igb DeepSeek-V4.1-Flash 二读200采纳折入; Gemma-4-31B-IT 本轮未实调 (预审时503)。
文件: drill/hub_restore_drill_verify.py, drill/test_drill_verify.py, drill/DRILL-RUNBOOK.md, cost/cost_calls.py, cost/model_routing.py, cost/test_cost_routing.py, cost/ROUTING-TABLE.md, cost/AMD-REVIEW.md (~/workspace/tmp/yt6e0n-a23igb-impl-1225/)
下一步: 主人放行克隆树后落仓开PR, wuse exact-head核, muse验收; #yt6e0n 真演练另跑, #a23igb 一周对平攒数。
