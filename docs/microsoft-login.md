# 微软登录 + Outlook 连接器 (桌面版)

Octopus 登录页有 **使用微软登录** (与 Google 登录并列), 连接器页有
**Outlook** 卡 (点「用微软登录连接」)。两者共用同一个 Microsoft Entra
应用注册的公开客户端, 系统浏览器 OAuth + PKCE + 本机 loopback 回调,
与 Google 登录同形态 (docs/google-login.md)。

- 本体登录: `common` 租户 (个人 Microsoft 账号 + 工作/学校账号都能登),
  scope 只读起步 `openid profile email User.Read`, 只取 id_token 的
  sub/email, token 用完即丢; 本机只存 vendor=microsoft +
  SHA-256(sub) + 打码邮箱, Hub 只收 vendor + 哈希绑订阅。
- Outlook 连接器: scope `openid profile email offline_access User.Read
  Mail.Read`, **只读, 本期不申请 Mail.Send, 不能发邮件**。令牌包只存
  本机安全存储, 按邮箱分条目, 可连多个微软账号; 也可以粘贴
  Microsoft Graph 访问令牌备路连接 (Graph `/me` 校验, 账号标签取邮箱)。

## 主人只需要做一件事

在 Microsoft Entra 管理中心建一个应用注册 (公开客户端), 把
**应用程序 (客户端) ID** 填进配置。代码里没有写任何密钥, 仓库里
`flutter-app/assets/oauth_config.json` 的 microsoft 段只有占位符;
占位符没换掉之前, 微软登录与 Outlook 一键连接按钮是灰的, 其余功能照常。

### 1. 建应用注册 (Microsoft Entra 管理中心)

1. 打开 <https://entra.microsoft.com/>, 用你自己的微软账号登录。
2. 左侧 **标识** -> **应用程序** -> **应用注册** -> **新注册**:
   - **名称**: `Octopus`。
   - **受支持的帐户类型**: 选 **任何组织目录中的帐户和个人 Microsoft
     帐户** (对应代码里的 `common` 租户)。
   - **重定向 URI**: 平台选 **移动和桌面应用程序**, URI 填
     `http://localhost`。Octopus 每次登录在本机随机选端口回调
     (`http://127.0.0.1:<端口>/callback`), Entra 对 localhost
     重定向忽略端口。
   - 点 **注册**。
3. 注册完在 **概述** 页复制 **应用程序 (客户端) ID** (一串 GUID)。
   公开客户端不需要、也不要建客户端密码。
4. 左侧 **身份验证**: 确认「移动和桌面应用程序」下有
   `http://localhost`; **高级设置** 里「允许公共客户端流」选 **是**。
5. 左侧 **API 权限** -> **添加权限** -> **Microsoft Graph** ->
   **委派的权限**, 勾选 `openid`、`profile`、`email`、`User.Read`、
   `Mail.Read`、`offline_access` -> **添加权限**。这些都是用户可自行
   同意的委派权限, 个人账号不需要管理员批准; 工作/学校账号若被组织
   策略拦下, 需该组织管理员同意。

### 2. 填入配置

CI 打包注入 (与 Google 相同口径): 客户端 ID 存在仓库 Secrets
`MICROSOFT_OAUTH_CLIENT_ID`, `build-windows` 在 `flutter build`
之前生成 `oauth_config.json` 的 microsoft 段写进安装包; 仓库里保留
占位符。Secret 缺失时安装包保持占位符, 微软按钮置灰, 本地模式与
粘贴令牌照常。也可以本地直接编辑
`flutter-app/assets/oauth_config.json` 的 microsoft 段填真值自测,
不要把真值提交进 git。

## 登录流程 (实现说明)

1. 登录页点 **使用微软登录** (或连接器页 Outlook 卡点「用微软登录连接」)。
2. Octopus 在 `127.0.0.1` 开随机端口, 生成 PKCE (S256)、state、nonce,
   系统浏览器打开
   `https://login.microsoftonline.com/common/oauth2/v2.0/authorize`。
3. 浏览器选账号、同意后重定向回 loopback; 只接受 state 匹配的回调,
   5 分钟超时, 可随时取消。
4. 用授权码 + code_verifier 向 `.../common/oauth2/v2.0/token` 换 token
   (公开客户端, 不带 client_secret), 校验 id_token 的 iss 形状
   (`https://login.microsoftonline.com/<租户>/v2.0`) / aud / exp /
   nonce, 取 sub 与 email (无 email 时用 preferred_username)。
5. 本体登录: 所有 token 丢弃。Outlook: 令牌包 (access/refresh/过期
   时间/scope/邮箱) 只存本机安全存储, 过期用 refresh_token 续期。

## 存了什么, 存在哪里

| 位置 | 内容 |
|---|---|
| 本机安全存储 | 登录身份: vendor=microsoft、SHA-256(sub)、头像首字母、打码邮箱、登录时间; Outlook 每账号一条令牌包 |
| Hub (`identity_bindings` 表) | vendor=microsoft、account_ref_hash、绑定的成员与订阅记录 ID |
| 不存 | 本体登录的任何 token、完整邮箱、微软 sub 原文 |

## 怎么验

```bash
# Hub
cd fleet-kit && python -m pytest tests/test_google_identity_binding.py -q

# Flutter (不连微软: OAuth 回调由测试里的假浏览器打本机 loopback)
cd flutter-app && flutter pub get && flutter analyze --no-fatal-infos && flutter test
```

真机 (填好配置后): 登录页 -> 使用微软登录 -> 浏览器选账号 ->
回到 Octopus 进主界面; 连接器页 Outlook 卡 -> 用微软登录连接 ->
连上显示邮箱。真机未验前一律 UNKNOWN。

## 常见问题

- **按钮是灰的**: `oauth_config.json` 的 microsoft 段 client_id
  还是占位符 (CI 的 `MICROSOFT_OAUTH_CLIENT_ID` Secret 没设)。
- **浏览器显示 AADSTS50011 重定向 URI 不匹配**: 应用注册的
  「移动和桌面应用程序」平台下没有 `http://localhost`。
- **工作账号提示需要管理员批准**: 该组织策略要求管理员同意
  Mail.Read 等权限, 换个人账号或找组织管理员。
