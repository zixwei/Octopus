# Gmail 邮箱连接器

主人 2026-12-13 令: 连接器加 Gmail 邮箱, 点击连接跳转网页授权
登录 (同 Google Workspace 口径), 少粘贴 token。

## 做法

| 项 | Gmail |
|---|---|
| 授权 | Google OAuth 网页授权 (系统浏览器 + loopback PKCE) |
| 客户端 | 复用 Workspace 桌面客户端 (google_workspace 段) |
| 权限 | 只读起步: openid email profile + gmail.readonly |
| 多账号 | prompt=select_account, 按邮箱分条目, 「再连接一个」 |
| 存储 | 令牌包只存本机安全存储, 不发 Hub、不进日志、不回显 |
| 备路 | 粘贴 Google OAuth 访问令牌, Gmail profile 接口校验 |
| logo | 官方 Gmail mark (2020), 256 透明底 |

## agent 可用范围 (如实标注)

当前只做连接与账号状态: 程序里显示连的是哪个邮箱、连接状态,
可再连/断开单个账号。令牌不发 Hub, agent 还不能经 Octopus
读邮件; 页面文案已明说。后续要让 agent 读邮件, 需另做本机
代理或 Hub 转发设计并经主人确认权限范围, 不在本批冒充打通。

## 未配置时

Gmail 复用已有 Workspace 客户端, 无需新注册; 注意该客户端在
Google Cloud 的同意屏幕需含 gmail.readonly scope
(Workspace 已申请同一 scope)。
