# 内部协议 (第2/12条定版 #zrx49n, v1.0.0)
唯一存放: docs/protocol/ (envelope.schema.json + tool-registry.json + model-routing.json + VERSION)。只做内部标准化, 不扩对外协议服务。
信封: 必填缺失拒收回错误码; 只加字段不改语义; 破坏性 bump major 双版本并行一轮; 未知字段忽略。状态只认九态; 错误枚举 retryable/needs_human/r01/permission_denied。
MCP: 无登记表条目即拦; 写工具确认人=验收人, 4h催办, 24h自动拒绝并回卡事件通知, 不静默。
成本账: 分单位 (token/点/美元/GPU小时) 不折算; 调用层自动记; Hub外记不到标未知单列覆盖率; 三视图只对已入账对平。
路由: AMD三白名单优先, 429/503/空自动替补记原因, 自己token最后, 交付注明实际模型; 命令来源与待确认到期见 model-routing.json。
恢复演练: 隔离先关副作用 (通知/wake/webhook/定时/出站禁用), 生产零新增通知/事件; 核心表行数精确+抽20逐字零差异; 证据只计数校验和, secrets只元数据行数; 临时RTO<=4h RPO<=24h; 私钥第二保管补演闭环。
告警: 同因30分钟合并, 警告2h升紧急, 恢复只发一次; 映射见 fleet-kit/protocol/alerts.py; 断DB/备份超期/证书3天不等基线。
可观测: correlation_id=task_id#attempt; 五指标见 metrics.py, 拿不到写未知。
二读吸收 (AMD DeepSeek-V4.1-Flash): 校验失败只拒该条进死信队列不拖整链, 可重试类退避重试; 写确认一经确认不可撤回改写须新确认, 并发以先确认者胜后到者拒, 验收人转移由总协调改派并记卡事件; 演练抽样用固定种子随机抽20并记种子, RTO从演练启动计到冒烟PASS, RPO=备份时间点到演练时点差, 隔离验证=生产零新增通知/事件计数前后比对。
返工 (guse FAIL #rkqws6): 写工具 confirmed_by/acceptor 任一未命名即拒 (None/None 不放行); 催办恰一次靠 ConfirmTracker (每确认请求一个, 事件进卡事件流, 重启按卡事件重建 reminded/terminal); 告警升级时钟从首次未恢复计, 30分钟重发不重置, recover 清时钟且恢复只发一次。AMD DeepSeek-V4.1-Flash 二读: pyc 历史 blob 仍在分支旧提交 (PR diff 已无), tracker 持久化/键控为实施层事项已在此注明。
返工2 (zuse FAIL): 测试在 fleet-kit/tests/test_protocol_v1.py, CI fleet-kit.yml 的 pytest tests/ 实际收集 (根 tests/ 只跑 taskflow); 确认截止优先: >=24h 的迟到确认一律自动拒绝不执行, 无效等待时长 fail-closed; validate_envelope 与 envelope.schema.json 逐字段对齐 (version 形/类型/非空/列表项), schema 同步 minLength。
