# Google 登录 (桌面版)

Octopus 首次打开时有一个登录页: **使用 Google 登录**, 或者 **跳过, 先本地使用**。
内置 Hub 的本地模式不登录也能完整使用; 登录只用来确认"你是谁", 把你名下成员的订阅绑定到这个 Google 账号。

## 主人只需要做一件事

在你自己的 Google 账号下建一个 **桌面应用** 类型的 OAuth 客户端, 把客户端 ID (和客户端密钥) 填进
`flutter-app/assets/oauth_config.json`。代码里没有写任何密钥, 仓库里的这个文件只有占位符;
占位符没换掉之前, 登录按钮是灰的, 其余功能照常。

### 1. 建 OAuth 客户端 (Google Cloud Console)

1. 打开 <https://console.cloud.google.com/>, 用你自己的 Google 账号登录。
2. 顶部项目选择器 -> **新建项目**, 名称填 `Octopus` -> **创建**, 然后切到这个项目。
3. 左上角菜单 -> **API 和服务** -> **OAuth 权限请求页面**
   (新版控制台这里叫 **Google Auth Platform**; 第一次进会提示"开始使用", 点它)。
   - **品牌塑造 (Branding)**: 应用名称填 `Octopus`, 用户支持邮箱和开发者联系邮箱选你自己的邮箱, 保存。
   - **目标对象 (Audience)**: 用户类型选 **外部 (External)**。
     - 先自己测: 保持"测试"状态, 在 **测试用户** 里加上你自己的 Gmail。
     - 给别人用: 点 **发布应用 (Publish app)** 改成"正式版"。Octopus 只请求 `openid` 和 `email`
       两个基础权限, 不需要 Google 的敏感权限审核。
   - **数据访问 (Data access)**: 不用加任何权限 (`openid` / `email` 是默认基础权限)。
4. 左侧 **客户端 (Clients)** (旧版控制台: **API 和服务** -> **凭据** -> **+ 创建凭据** -> **OAuth 客户端 ID**)
   -> **创建客户端**:
   - **应用类型**: 选 **桌面应用 (Desktop app)**。
   - **名称**: `Octopus Desktop`。
   - 点 **创建**。
5. 弹窗里会显示 **客户端 ID** (以 `.apps.googleusercontent.com` 结尾) 和 **客户端密钥**。
   当场复制下来 (也可以点"下载 JSON")。客户端密钥只在这一次显示, 之后看不到。

桌面应用类型不需要填"已获授权的重定向 URI": Google 对桌面客户端直接放行
`http://127.0.0.1:<任意端口>` 这种本机回调地址, Octopus 每次登录随机选一个端口。

### 2. 填入配置

编辑 `flutter-app/assets/oauth_config.json`, 只换掉两个占位符:

```json
{
  "_说明": "...",
  "google": {
    "client_id": "123456789012-xxxxxxxxxxxxxxxx.apps.googleusercontent.com",
    "client_secret": "GOCSPX-xxxxxxxxxxxxxxxxxxxxxxxx"
  }
}
```

- `client_id` 必填; 仍是占位符时登录按钮置灰。
- `client_secret` 建议填。Google 把桌面应用定义为 public client: 密钥会跟着安装包分发, 不算机密,
  登录安全性靠 PKCE + 本机回调; 不填时换 token 不带它。

然后照常让 CI 打安装包 (或本地 `flutter build windows`), 新装的 Octopus 就能用 Google 登录了。

> 实际采用的是 CI 写入: GitHub push protection 会拦下直接提交的客户端 ID/密钥, 所以两个值存在仓库
> Secrets (`GOOGLE_OAUTH_CLIENT_ID` / `GOOGLE_OAUTH_CLIENT_SECRET`, 2026-12-11 已设置, 项目
> octopus-517503), `build-windows` 在 `flutter build` 之前生成 `oauth_config.json` 写进安装包;
> 仓库里保留占位符。Secrets 缺失时安装包保持占位符, 登录按钮置灰, 本地模式照常。

## 登录流程 (实现说明)

1. 登录页点 **使用 Google 登录**。
2. Octopus 在 `127.0.0.1` 上开一个随机端口, 生成 PKCE `code_verifier` / `code_challenge` (S256)、`state`、`nonce`,
   用系统默认浏览器打开 Google 授权页 (`scope=openid email profile` (profile 只为头像 picture, 头像 URL 只存本地, 不发 Hub))。
3. 你在浏览器里选账号、同意; Google 把浏览器重定向到 `http://127.0.0.1:<端口>/callback?code=...&state=...`。
   Octopus 只接受 `state` 匹配的回调, 其他请求一律拒绝并继续等; 5 分钟没回调按超时处理; 登录页可随时 **取消**。
4. Octopus 用授权码 + `code_verifier` 向 `https://oauth2.googleapis.com/token` 换 token,
   校验 `id_token` 的 `iss` / `aud` / `exp` / `nonce`, 取出 `sub` 和 `email`。
   (`id_token` 是本进程直接经 TLS 从 Google 拿到的, 按 OpenID Connect 规范可不验签名。)
5. 所有 token (access / refresh / id) 到这里就丢弃, 不落盘, 也不发给 Hub。

## 存了什么, 存在哪里

| 位置 | 内容 |
|---|---|
| 本机 (Windows 凭据保护的安全存储, `flutter_secure_storage`) | `vendor=google`、`account_ref_hash = SHA-256(sub)`、头像首字母、打码邮箱 (如 `x***@gmail.com`)、登录时间 |
| Hub (`identity_bindings` 表) | `vendor=google`、`account_ref_hash`、绑定的成员与订阅记录 ID、状态、时间 |
| 不存 | 任何 token、完整邮箱、Google `sub` 原文 |

重启 Octopus 时读本机这条记录即视为已登录, 不再连 Google。**设置 -> 账号 -> 退出登录** 删除本机记录并回到登录页。
选了"跳过, 先本地使用"后不会再弹登录页; 之后可以在 **设置 -> 账号 -> 使用 Google 登录…** 回来登录。

## Hub 侧: 身份绑定

登录成功后 (以及之后每次启动、内置 Hub 就绪时), Octopus 把登录身份绑到 **订阅有效** 的成员上:

| 接口 | 说明 |
|---|---|
| `POST /agents/{id}/identity` `{vendor, account_ref_hash}` | 绑到该成员当前有效的订阅 (租户管理员密钥)。同一身份重复绑定返回 `created: false` |
| `GET /agents/{id}/identity` | 读绑定: `binding_status` 为 `bound` / `stale` / `none` (租户密钥或该成员自己的密钥) |
| `POST /agents/{id}/identity/release` | 解除绑定 (租户管理员密钥) |
| `GET /identity/bindings?vendor=&account_ref_hash=` | 该身份在本租户名下生效的成员 (租户管理员密钥) |

规则沿用现有订阅模型 (#c98gun), 没有新增准入规则:

- 只有 **有效 (valid 且未过期)** 的订阅能绑; 否则 409 `subscription_missing` / `subscription_expired` (判定与准入完全相同)。
- 一条订阅记录最多绑一个登录身份, 已被别的身份绑定时 409 `identity_bound_to_other` (不透露是谁)。
  有效订阅本来就在整个 Hub 内只能挂在一个成员上, 所以同一份付费订阅在整个 Hub 里只会被一个身份认领。
- 一个身份可以拥有多个成员 (一个主人, 多份订阅)。
- 订阅续期 (旧记录 superseded)、到期、撤销、释放后, 绑定显示为 `stale`; 下次绑定时自动换到新记录。
- 绑定是纯元数据: 不准入、不暂停、不改成员状态; `approve`、定期订阅复核、订阅接口都不读它。
  没登录 (或选了本地使用) 的成员、没有订阅的成员, 一律按现有准入规则处理。
- 本机退出登录不解除 Hub 上的绑定 ("这些订阅属于这个 Google 账号" 与这台电脑是否登录无关);
  需要解除时调用 `release`。

## 怎么验

```bash
# Hub
cd fleet-kit && python -m pytest tests/test_google_identity_binding.py -q && python -m pytest tests/ -q

# Flutter (不连 Google: OAuth 回调由测试里的假浏览器打本机 loopback)
cd flutter-app && flutter pub get && flutter analyze --no-fatal-infos && flutter test
```

真机 (填好配置后): 全新安装 -> 打开 -> 登录页 -> 使用 Google 登录 -> 浏览器选账号 -> 浏览器显示"登录完成"
-> 回到 Octopus 进主界面, 左下角出现首字母头像 -> 关掉重开不再弹登录页 -> 设置 -> 账号 -> 退出登录 -> 回到登录页。

## 常见问题

- **按钮是灰的**: `oauth_config.json` 里 `client_id` 还是占位符, 或者不是 `.apps.googleusercontent.com` 结尾。
- **浏览器显示 `redirect_uri_mismatch`**: 客户端类型不是"桌面应用"。重新建一个桌面应用类型的客户端。
- **浏览器显示 "Access blocked / 应用未完成验证" 或只有自己能登录**: 目标对象还在"测试"状态且你不在测试用户里;
  加测试用户, 或者发布应用。
- **防火墙弹窗**: 回调只监听 `127.0.0.1`, 不对外开放端口; 一般不会弹, 弹了选"取消"也不影响本机回调。

## Google Workspace 连接器一键登录

连接器页 Google Workspace 卡点「连接」后, 表单顶部有「用 Google 登录连接」:
系统浏览器选 Google 账号 -> loopback PKCE 回调 -> 连上显示邮箱。申请权限
只读起步: openid/email/profile + Drive/Gmail/Calendar readonly, 表单明示。
offline access 拿 refresh_token, 令牌包只存本机安全存储 (连接器账号密钥位),
不发 Hub; access_token 过期可续期。支持多账号: 「再连接一个」选另一个
Google 账号, 按邮箱分条目独立断开。粘贴访问令牌备路保留。

客户端是同一项目 octopus-517503 的桌面客户端 Octopus Workspace, 配置在
oauth_config.json 的 google_workspace 段, CI 从仓库 Secrets
GOOGLE_WORKSPACE_OAUTH_CLIENT_ID / GOOGLE_WORKSPACE_OAUTH_CLIENT_SECRET
注入, 不进 git。同意屏幕仍是测试状态时只有测试用户能登。
