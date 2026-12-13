# Notion 一键登录 (官方 OAuth)

主人 2026-12-13 定: 连接尽量走点击跳转网页授权登录。Notion 连接器
据此加「用 Notion 登录连接」, 粘贴 Internal Integration Secret 保留
为备路, 已粘贴连接的账号继续可用, 不强制迁移。

## 流程 (Notion 官方公开连接 OAuth)

1. 程序打开系统浏览器到
   `https://api.notion.com/v1/oauth/authorize?owner=user&client_id=...&redirect_uri=http://localhost:53682/callback&response_type=code&state=...`
2. 用户在 Notion 网页登录, 选工作区和要共享的页面, 点 Allow access。
3. Notion 跳回本机固定回调 `http://localhost:53682/callback?code=...&state=...`,
   程序校验 state 后用 HTTP Basic (client_id:client_secret) POST
   `https://api.notion.com/v1/oauth/token` 换令牌。
4. 令牌包 (access/refresh/workspace) 只存本机安全存储, 按工作区名
   分条目, 可再连第二个工作区; 绝不发给 Hub、不进日志。

与 Google 的区别: Notion 官方 OAuth 没有 PKCE, 回调地址必须与公开
连接里登记的逐字一致 (固定 localhost 端口, 不能随机), 换令牌必须
带 client_secret。client_secret 随安装包分发是桌面应用的既有取舍,
不视为机密; 真正的访问控制靠用户在授权页选页面 + 令牌只存本机。

## 主人要建的一步 (未建前一键登录不可用, 不冒充已通)

1. 打开 Notion 开发者后台 (app.notion.com/developers/connections,
   或 notion.so/my-integrations), 新建 Public 连接 (公开连接),
   名称填 Octopus, 安装范围选 Any workspace。
2. Redirect URI 填 exactly: `http://localhost:53682/callback`
3. Capabilities 按需勾 (读/写页面与数据库), 保存。
4. 把 OAuth client ID 和 client secret 放进 GitHub 仓库 Secrets:
   `NOTION_OAUTH_CLIENT_ID` / `NOTION_OAUTH_CLIENT_SECRET`
   (CI 打包时注入 oauth_config.json 的 notion 段, 不进 git)。
5. 发新版后真机点「用 Notion 登录连接」实测。

在第 4 步完成前, 程序里点一键登录会明说尚未配置并引导粘贴令牌。

官方出处: developers.notion.com/docs/authorization (2026-12-13 核)。
