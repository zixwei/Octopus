# Windows 多账号隔离

每个账号一份独立的数据目录, 切账号就是切目录, 会话与单聊数据
不串台。设计借鉴"每账号独立 UserDataFolder"的思路, 代码独立
实现 (见 `flutter-app/lib/core/account_profile.dart`)。

## 目录布局

```text
%APPDATA%\Octopus\accounts\<profile-id>\
  hub\        该账号的内嵌 Hub 数据 (密钥 / 数据库 / 日志 / hub.json)
  webview2\   该账号的 WebView2 UserDataFolder (预留, 见下)
  session\    该账号的会话文件
  cache\      该账号的缓存
  logs\       该账号的日志
```

- `profile-id` 为 `local` (跳过登录) 或 `acct-<16 位十六进制>`,
  由 `SHA-256(vendor|account_ref_hash)` 派生, 不含邮箱或 sub 原文。
- profile-id 构造即校验 (`local|acct-[0-9a-f]{16}`), 路径穿越
  的值进不来。
- 安全存储里身份记录按账号分键
  (`acct.<profile-id>.login_identity_v1`), 另有活跃档案指针与
  已知账号清单; 退出登录只删当前账号的记录, 先把活跃指针
  写成 `local` 提交再清理, 提交失败保留会话; 全部存储变更
  单队列串行, 异步落盘不能复活已删记录。
- 登录 / 退出 / 切账号时, 内嵌 Hub 先停, 再在新账号目录重启
  (`EmbeddedHubController.switchProfile`); 切换串行化, 切换
  期间的 start() 等切换完成。Hub 凭据另有档案 gate: Hub 档案
  与当前会话档案不一致或切换进行中时凭据一律不给, API / SSE /
  身份绑定全部经凭据取 Hub, 新账号流量落不到上一个账号的
  Hub; 档案变化时绑定同步标记重置, 在新 Hub 上重新绑定。
- 从 `Octopus` 本身到账号 `hub` 目录逐组件检查符号链接 /
  junction, hub 目录内部文件 (`hub-keys.env` / `fleet.db` /
  `hub.json` / `hub.lock` / `logs` 等) 是链接同样拒绝建目录、
  认领与 Hub 启动 (fail-closed); Python 启动器再以
  `--expected-root` 复核 resolved 落点并全目录扫描内链接。
  真机 junction 行为待验。
- 身份落盘以活跃指针为提交点: 提交前失败回滚已写条目/清单
  并保留旧会话, 旧版单键提交后最佳努力双写; 非法活跃指针
  不复活旧版身份 (fail-closed 到登录页)。

## 旧版数据认领

旧版单账号数据在 `%APPDATA%\Octopus\hub`。首次认领尝试时把
属主档案写进 `%APPDATA%\Octopus\legacy-hub-owner` 标记 (属主
= 旧版身份的档案, 旧身份真不存在时为 `local`; 旧身份存在但
不合法或读取失败时属主未知, 认领推迟且不写标记, 绝不默认
`local` 错归; 远程模式首启也先记录), 之后不可重归属。属主启动前整目录搬到
`accounts\<id>\hub` (`adoptLegacyHubDataDir`): 目标已有数据
时不合并、不覆盖, 旧目录原样保留; 别的账号登录时旧目录不
动, 本账号在自己目录启动。搬移失败 / 路径含链接 / 标记损坏
时 Hub 保持停机并给重试入口, 不在旧目录以新账号身份重启,
也不在空的新目录上启动把数据"弄丢"。未指定档案的旧路径
行为不变。

## 已知边界

- `webview2\` 目录已预留并随账号隔离, 但 App 目前没有内嵌
  WebView2 组件; 接入网页登录时必须把该目录作为
  UserDataFolder 传给 WebView2 环境, 否则 Cookie 仍会共享。
- 安全存储分键是命名空间隔离, 不是加密隔离: 同一 Windows
  用户下能读凭据管理器的代码仍能枚举全部条目。
- 账号切换的 UI 入口尚未做; 现有路径是退出后登录另一个
  账号, `LoginController.switchAccount` 已备好给 UI 调用。
- 远程 Hub 模式不走本地数据目录, 隔离靠远程租户本身; 但旧
  数据归属标记在远程首启也会记录, 防之后误认领。
- 长路径 (M1): 未做 `\\?\` 前缀处理。典型 APPDATA 路径远
  低于 260 字符; 极长用户名下 hub 日志路径可能超限, Windows
  长路径 opt-in 状态为真机待验项, 接受此边界。
- 降级分叉 (M3): 旧版本会重建 `%APPDATA%\Octopus\hub`; 再
  升级时目标已有数据则不合并, 降级期数据保留在旧目录不删
  不并, 归属标记防其被别的账号认领。接受此边界。
- 账号目录在切换时建齐 (含 `webview2\` 等预留目录, M2);
  已知账号清单封顶 32 条 (M4)。
