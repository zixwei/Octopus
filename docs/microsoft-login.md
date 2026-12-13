# Octopus 微软登录

登录页在「使用 Google 登录」旁有「用微软账号登录」。走 Microsoft 身份
平台桌面公共客户端: 系统浏览器打开授权页 -> 本机 loopback
(`http://localhost:<随机端口>/callback`) 收授权码 -> PKCE (S256) 换
token -> 只取账号 ID / 邮箱 / 名字 / 头像, token 用完即丢不保存。

- 申请权限: `openid profile email User.Read` (只拿身份, 不申请
  Mail.Read; Outlook 连接器是另一条流程, 权限分开)。
- 本地只存一条登录身份 (vendor=microsoft + SHA-256(账号 ID) +
  显示名 + 打码邮箱 + 头像缓存), 不存 token, 不存完整邮箱。
  重启读这条记录即已登录; 退出登录删记录回登录页。
- 「跳过, 先本地使用」保留, 不登录也能用内嵌 Hub。
- 发给 Hub 的只有 vendor + account_ref_hash, 与 Google 登录同一套
  身份绑定 (Hub IDENTITY_VENDORS 含 google / microsoft)。

## 配置

与 Outlook 连接器共用同一个 Microsoft 公共客户端应用:
`assets/oauth_config.json` 的 `microsoft.client_id`, CI 打包时从
仓库 Secrets `MICROSOFT_OAUTH_CLIENT_ID` 注入 (公共客户端无 secret)。
应用注册要求: 重定向 URI `http://localhost`, 委托权限含
`User.Read`。未配置时按钮置灰并明说尚未配置, 本地模式照常。

真机 UNKNOWN: 待微软后台注册完成、发版后真机实测登录/重启免登录/
登出。
