# 送达确认 ACK + 重试 (#158)

推了不等于收到。Hub 事件 (hub_events outbox) 现在有 per-principal
送达确认: 没确认的事件会一直重投, 确认了才不再出现。

## 接口

| 接口 | 谁能调 | 做什么 |
|---|---|---|
| `GET /events/pending?limit=` | agent key / tenant key | 返回该 principal 未 ACK 的事件 (旧到新), 每条带 `attempts` (第几次投递) 和 `retry_after_seconds` (退避提示 5s 起翻倍, 上限 300s) |
| `POST /events/ack {"up_to_seq": N}` | agent key / tenant key | 确认收到 seq <= N 的全部事件, 返回 `acked_seq` 和剩余 `pending_count` |

## 规矩

- principal 独立: 每个 agent 一份 ACK 游标, tenant 凭证一份
  (`__tenant__`, 主客户端)。一人确认不替另一人确认。
- agent 只看自己任务 (assignee 或 creator) 的事件, 与 `GET /events`
  的 participant 作用域一致; tenant 看全租户。
- ACK 单调、幂等: ACK 旧 seq 是 no-op, 重试 ACK 安全, 游标不倒退。
- ACK 超过本租户最新已发 seq 返回 400, 不许把没见过的事件吞掉。
- 重试就是重读 pending: 未 ACK 事件每次 fetch 都重现并记一次
  attempts, 丢推送/客户端崩溃靠下次读 pending 恢复, 不静默丢。
- `resync: true` 表示 ACK 游标已落出 7 天保留窗, pending 只是
  保留下来的部分, 客户端先全量刷新再 ACK。
- ACK 游标不随 outbox 7 天清理删除 (与 tenant_cursors 同理)。

## 客户端

```
agent_connect.py pending [--limit N]
agent_connect.py ack <seq>
```

处理完 pending 里的事件后 ack 到最大 seq; 没处理完不要 ack,
下次 pending 会重投。
