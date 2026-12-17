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
  已知账号清单; 退出登录只删当前账号的记录。
- 登录 / 退出 / 切账号时, 内嵌 Hub 先停, 再在新账号目录重启
  (`EmbeddedHubController.switchProfile`); 切换串行化, 切换
  期间的 start() 等切换完成, 请求不落到上一个账号的 Hub。

## 旧版数据认领

旧版单账号数据在 `%APPDATA%\Octopus\hub`。首次按账号启动前,
整目录搬到当前账号的 `accounts\<id>\hub`
(`adoptLegacyHubDataDir`): 目标已有数据时不合并、不覆盖, 旧
目录原样保留; 搬移失败 (文件被占等) 时继续用旧目录运行,
不在空的新目录上启动。未指定档案的旧路径行为不变。

## 已知边界

- `webview2\` 目录已预留并随账号隔离, 但 App 目前没有内嵌
  WebView2 组件; 接入网页登录时必须把该目录作为
  UserDataFolder 传给 WebView2 环境, 否则 Cookie 仍会共享。
- 安全存储分键是命名空间隔离, 不是加密隔离: 同一 Windows
  用户下能读凭据管理器的代码仍能枚举全部条目。
- 账号切换的 UI 入口尚未做; 现有路径是退出后登录另一个
  账号, `LoginController.switchAccount` 已备好给 UI 调用。
- 远程 Hub 模式不走本地数据目录, 隔离靠远程租户本身。
