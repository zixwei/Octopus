# 合并思路: 第1流量 + 第6消息可靠 + 取消监听七点 (2026-12-24 ET, xuse, 待 guse 审核)

一句话: Hub 从"被轮询"改成"主动推", 监听脚本从"各自轮询+看门狗"
退役成"一条长连接+cursor补拉", 流量和可靠性同一个根一起治。
审核过了再写代码; 第6条已写代码 (reply_state 阶梯, 本地未推) 并入
本设计第5点, 不单独推。

## 现状锚点 (实查)
- 服务端 #420 已部署: ETag/304、增量游标、默认页50、限流、计数。
  出口 14:05 ET 54.1KB/s、16:15 ET 52.8KB/s, 未达删限速门槛 32。
- 已有: /deliveries/watch 长轮询55s+事件唤醒+5s内部兜底、SSE
  /events/stream、hub_events tenant_seq 游标、deliveries ack/退避、
  wake_notify webhook+email 预算10/5min 最小间隔60s。
- 缺: 推的增量不完整 (watch 只推 delivery 行, 客户端还要回拉全量);
  ack 不证明真回复; 每人监听脚本各自轮询+看门狗, 健康状态散在各家。

## 七点
1. 事件总线主动推增量: hub_events 为唯一事件源, SSE (桌面/agent
   通用, 已有 /events/stream 扩) 为主推通道, WebSocket 只在 SSE
   不够 (双向 ack 同连接) 时加, 不两套并行。推的是增量事件本身
   (ids+kind+level+最小载荷), 不是"有新消息自己去拉全量"。
2. cursor 补拉: 每连接带 tenant_seq/delivery cursor, 断线重连
   since=cursor 只补缺口; cursor 过期/落后太多回 410 触发一次
   全量对账 (默认页50+ETag)。补拉与推送同一事件格式, 幂等按
   event_id/delivery_id 去重, 只处理一次。
3. 三级唤醒: urgent 立即推+webhook/email 阶梯 (20s重推豁免最小
   间隔预算硬顶、40s第二通道DB认领只发一次); normal 推连接+
   批量合并, 无连接等心跳; notice 只进账本。级别沿用现有
   urgent/normal/notice, 不新造。
4. 健康收归 Hub: 连接在/不在、cursor 落后多少、ack/replied 耗时、
   最后事件时间, 全由 Hub 连接注册表出 (presence 25s 续已有);
   各家看门狗退役, Hub 判失联 (租约过期) 并升级, 不靠脚本自报。
5. ack/replied 1分钟闭环: reply_state awaiting->acked->replied|
   escalated, urgent deadline 60s/normal 15min; 实质回复 (非
   auto-ack exact 形状) 置 replied, 发送方/人工可纠正误判;
   60s 未 replied 通知 sender+lead。ack 只停重推不停表。
6. 分阶段双跑对账, 逐人关监听看门狗: 阶段A 新推通道与旧轮询
   双跑, Hub 对账两路事件集 (漏/重/序) 出报告; 阶段B 逐人切:
   对账连续达标 (如 24h 零漏) 才关该人旧监听+看门狗, 一人一
   验收, 可回滚 (重开旧监听 cursor 不丢); 阶段C 全员切完删
   旧轮询路径。双跑期流量只许降不许升 (见止血)。
7. 出站 <32 再删限速: 沿用 #420 门槛 (60s实测<32KB/s + 24h
   304>=50% + 429<0.1%), guse 删临时64KB/s; 删后15min超阈
   回滚。推通道上线本身不构成删限速理由, 数据达标才删。

## 止血不增流量 (硬约束)
- 双跑期: 新通道只推增量小事件 (单 delivery 事件实测 473 B,
  空超时 187 B/55s), 旧轮询同步降频 (ETag 304 + 连续无变化
  退避), 两路合计出站不高于现状 52.8KB/s 基线, 每阶段报前后
  对比 (网卡60s + /ops/traffic 计数)。
- watch/SSE 线上列冻结, 新字段走 list 端点 ETag 缓存, 不往推
  通道塞大体; 快扫/健康检查只查索引, 空转零出站。
- 任一阶段出站超基线: 停该阶段, 先降频再继续, 不带病推进。

## 验收
- 漏/重/序: 双跑对账报告零漏, 重复只处理一次, cursor 补拉
  断线演练通过。
- 1分钟: urgent ack<=20s、replied<=60s 发送方可见; 没挂连接
  20/40/60 阶梯账本有行。真机 UNKNOWN (主人发一条不经主聊
  提醒1分钟真回复只回一次, 未验不报通)。
- 流量: 每阶段前后对比表, 终局 <32KB/s 删限速。
- 逐人关看门狗有名单+对账证据, 不是一刀切。

## 不做
- 不新造唤醒通道/级别; 不改 status 枚举; SSE 够用不加 WS;
  不在双跑期删旧路径; 不拿限速删除当上线庆祝。
