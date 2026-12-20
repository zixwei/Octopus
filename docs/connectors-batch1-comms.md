# 连接器第一批: 通讯 (2026-12-17 核查)

范围: Slack, Discord, Telegram, WhatsApp, Zoom。五家都是工具
连接器, 不是 Octopus 成员, 不冒充 agent 本体。只走官方 API /
OAuth, 公测用户自带账号, 不共享密钥, 不以任何单个用户账号额度
为前提。

实现口径 (与已落地的连接器目录机制一致, 第一批实现线为
PR #317 的 Flutter 目录条目, 本文件只作官方出处与护栏记录,
不另设凭据通道): 密钥只存用户本机安全存储
(flutter_secure_storage, Windows 上走 DPAPI), 不发 Hub,
不进 agent 运行环境,
不进日志, 不回显。同一连接器可加第二个账号, 每账号独立条目、
独立密钥、独立断开, 由目录机制实现。交接帖 #t7jujd 规则 3
所写密钥放置与已实现机制不一致, 以本节对齐后的口径为准,
待 muse/guse 同步修订定义帖。

## 官方出处

| 连接器 | 官方接口出处 | 授权方式 | logo 来源 |
|---|---|---|---|
| Slack | https://api.slack.com/authentication/oauth-v2 | OAuth v2, 用户 workspace 管理员授权 | https://slack.com/brand-guidelines 官方资产, 不改色不歪曲 |
| Discord | https://discord.com/developers/docs | 官方 bot + OAuth2, 用户自建 application | https://discord.com/branding 官方资产, 不歪曲 |
| Telegram | https://core.telegram.org/bots/api | 官方 Bot API, 用户经 BotFather 自建 bot; 不碰 MTProto 用户账号自动化 (封号风险) | 官方 logo 文件待核 (UNKNOWN), 核到前 UI 只用文字名, 不手绘不仿制 |
| WhatsApp | https://developers.facebook.com/docs/whatsapp/cloud-api | 官方 Cloud API, 用户自有 Meta 应用 + WABA; 不碰非官方 WhatsApp Web 自动化 (封号风险) | https://www.meta.com/brand/resources/whatsapp/whatsapp-brand/ 官方 logo pack |
| Zoom | https://developers.zoom.us/docs/api/ | 官方 OAuth (user-managed / Server-to-Server), 用户自有账号授权 | 官方 logo 文件待核 (UNKNOWN), 核到前 UI 只用文字名, 不手绘不仿制 |

护栏:

- 发消息/建会等对外动作按 Octopus 审批口径走, 不自动群发。
- WhatsApp 模板消息与 24 小时窗口规则以 Meta 官方文档为准,
  不绕过; Telegram 只用 bot 身份, 不模拟用户账号。

未实测项 (UNKNOWN): 五家均未用公测用户真账号做 OAuth 登录 +
真实收发全程验证; Telegram/Zoom 官方 logo 文件待核。
