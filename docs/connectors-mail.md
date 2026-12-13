# Gmail / Outlook 邮箱连接器

主人 2026-12-13 令: 连接器加 Gmail 和 Outlook 邮箱, 点击连接跳转
网页授权登录 (同 Google Workspace 口径), 少粘贴 token。

## 做法

| 项 | Gmail | Outlook |
|---|---|---|
| 授权 | Google OAuth 网页授权 (系统浏览器 + loopback PKCE) | Microsoft OAuth 网页授权 (系统浏览器 + loopback PKCE, 公共客户端无 secret) |
| 客户端 | 复用 Workspace 桌面客户端 (google_workspace 段) | microsoft 段 client_id, 仓库占位符, CI 从仓库 Secrets `MICROSOFT_OAUTH_CLIENT_ID` 注入 |
| 权限 | 只读起步: openid email profile + gmail.readonly | 只读起步: openid profile email offline_access User.Read Mail.Read |
| 多账号 | prompt=select_account, 按邮箱分条目, 「再连接一个」 | prompt=select_account, 按邮箱分条目, 「再连接一个」 |
| 存储 | 令牌包只存本机安全存储, 不发 Hub、不进日志、不回显 | 同左 |
| 备路 | 粘贴 Google OAuth 访问令牌, Gmail profile 接口校验 | 粘贴 Microsoft Graph 访问令牌, Graph /me 校验 |
| logo | 官方 Gmail mark (2020), 256 透明底 | 官方 Outlook mark (2025), 256 透明底 |

Microsoft 桌面公共客户端的回环重定向认 `http://localhost`
(端口任意), 故 Outlook 登录的 redirect_uri 用 localhost,
监听仍绑 127.0.0.1; Google 路径仍用 127.0.0.1。

## agent 可用范围 (如实标注)

当前只做连接与账号状态: 程序里显示连的是哪个邮箱、连接状态,
可再连/断开单个账号。令牌不发 Hub, agent 还不能经 Octopus
读邮件; 页面文案已明说。后续要让 agent 读邮件, 需另做本机
代理或 Hub 转发设计并经主人确认权限范围, 不在本批冒充打通。

## 未配置时

microsoft 段 client_id 是占位符时, Outlook 一键登录会明确提示
尚未配置, 粘贴令牌备路照常。主人需在 Microsoft Entra 注册
公共客户端应用 (重定向 http://localhost, 委托权限 Mail.Read /
User.Read / offline_access) 后把 client_id 放进仓库 Secrets,
打包即生效。Gmail 复用已有 Workspace 客户端, 无需新注册;
注意该客户端在 Google Cloud 的同意屏幕需含 gmail.readonly
scope (Workspace 已申请同一 scope)。
