# P3 OAuth 转 Hub 设计条款对照表 (#b3lnso)

入场依据: 设计 v2.3 P3 阶段对照表 + v2.4 剩 2 + v2.5 剩 1 + v2.6/v2.7/v2.8
窄补句, wuse 只核点头放入场 (2026-12-21 ET). 作者 muse 亲自干 (Nexus 二读
glm-5p3 采纳), wuse exact-head 复核, xuse 验收, DO NOT MERGE.
旧 secret 真轮换/重置属 R-01, 本 PR 不执行, 执行时另请主人批准.

## 定值 (逐项钉死)
- provider 枚举 {notion, google}; state 256bit 只存 sha256 哈希, 过期 10min,
  一次性原子消费 (单条 UPDATE ... WHERE consumed=0 AND expires_at>now,
  rowcount 判定, 并发重放只一胜).
- PKCE S256, verifier 43-128 字符 [A-Za-z0-9-._~], 只存 verifier 哈希;
  redirect_uri 与 Hub 配置精确相等才发起, 回调不接受请求参数改 redirect.
- state 绑 tenant + session_hash + provider + redirect_uri + verifier_hash.
  P2 会话未合入前 interim: start 时 Hub 签发一次性 HttpOnly SameSite=Lax
  10min cookie `octopus_oauth_session`, session_hash = 其值哈希; 回调须带
  同 cookie 才消费 state. P2 合入后换主会话哈希, 列结构不变.
- 发起/绑定限管理员: 本切片管理员 = tenant key (agent key 403); 回调时
  重新跑 tenant 鉴权 + 管理员断言 (不复用发起时上下文), 降权/失效拒绝.
- token envelope AES-256-GCM, AAD = tenant|provider|account, key version
  整数记录; 密钥材料只在 Hub env `OCTOPUS_OAUTH_MASTER_KEYS`
  (JSON {version: base64url 32B}), 未配置时回退 secret_vault 主密钥作
  version 1; 无对应 key version 解密走重授权 (needs_reauth), 不降级明文,
  不试其他版本. 轮换重加密逐行 CAS token_version.
- 刷新单飞按 tenant+provider+account: refresh journal 意图行先落库
  (attempt_id/status/lease 30s), token version 条件写回 (CAS), 响应丢失
  标 lost 可恢复, 不覆盖新版本, 不重放旧 refresh token; 下次刷新先用
  现存 token, 被吊销标 needs_reauth 不写 tombstone.
- account = provider 解析的稳定 id (Notion workspace/bot id, Google sub);
  解析不到拒绝绑定, 不以 token 哈希冒充; 同 tenant 同 account 重绑拒绝
  (先 DELETE), 跨 tenant 已绑 account 改绑拒绝 (统一 409 不泄租户).
- 断开: 撤销 token (provider revoke 尽力) + 删绑定 + 写 tombstone;
  tombstone 后旧 token 不可用, 重连须新授权; 恢复/重试不复活.
- 粘贴令牌备路: scope 只读连接器 (scope_policy=readonly, 使用时强制:
  写操作拒绝), 过期 24h 读取时强制, 不落日志.
- 一切 /oauth 响应 Cache-Control no-store + Referrer-Policy no-referrer,
  收敛于单一最外层中间件 (含 handler 错误分支与中间件拒绝:
  停机 POST 铸造 403、tenant_id 隔离 400、CSRF 403、kill-switch
  503、404、未处理 500); 日志不记 code/token/state/secret 原文.
- start 审计先于 state 行落库 (audit-before-commit, 同 _bind 口径):
  审计失败 503 oauth_audit_failed 且零 state 行; 反向幻影审计
  (审计已落、insert 后失败) 只多报尝试, 永不少报效果.
- 单 secret 切换窗口 72h: 窗口内失败回滚只回窗口内有效旧 secret,
  窗口外不可回滚 (计划层钉, 真轮换 R-01 另批).
- 新包停注入 Notion client_secret: workflow 不再写 notion secret 进
  安装包配置 (client_id 保留), 扫描钉断言; Google PKCE 段同查保留.
- secret 扫描模式集 + 占位符精确闭集七项 + 统一候选值判定
  (无引号 token 按 {空白,#,;,,,),],}} 截断, 引号值剥一层不截断,
  截断/剥引号后长 >=8 且不在闭集全等命中), 见下表扫描行.

## 对照表 (条款 -> 落点 -> 测试钉 -> 变异)
| 条款 | 落点 | 测试钉 | 变异 |
|---|---|---|---|
| state 原子消费绑 tenant+session+provider+redirect+verifier hash, 管理员发起, 回调重验角色 | oauth_hub.start/callback + interim cookie | 并发重放只一胜; 跨租户/过期/降权/无 cookie/redirect 不精确全拒; agent key 发起 403 | 非原子 SELECT-then-UPDATE / 去 session 绑定 / 去角色重验转红 |
| PKCE S256 verifier 43-128 | start 生成 + 交换带 verifier | challenge=sha256(verifier) b64url; verifier 长度边界 | 明文存 verifier / 弱 challenge 转红 |
| 日志脱敏 + no-store/no-referrer 全分支 | 最外层 _OAuthHeadersMiddleware 收敛一切 /oauth 响应 | handler 成功/错误两头齐; 停机 POST 三端点 403、隔离拒绝五端点 400、CSRF 403、kill-switch 503、404 逐形两头齐; 非 oauth 响应不改头 | 删最外层补头 -> 中间件层各形转红; 记原文转红 |
| start 审计先于 state 落库 | oauth_hub.start audit_hook 在 INSERT 前 | 审计抛错 503 oauth_audit_failed + 两头 + oauth_states 零行 | 审计移回 insert 后 / handler 不传 hook -> 零行/503 钉转红 |
| 跨租户改绑拒; 同租户重绑拒; account 解析不到拒 | 绑定写入 | 已绑被另一租户改绑 409; 同租户重绑 409; 无 account 响应拒绑不落库 | 改绑放行 / token 哈希冒充 account 转红 |
| 断开撤销 + tombstone 不复活 | DELETE binding | 断开后旧 token 读拒; tombstone 在; 重连须新 state | 删 tombstone / 断开不撤销转红 |
| envelope AAD tenant+provider+account, key version, 无 version 重授权不降级, 轮换重加密 | oauth_hub envelope | 错 AAD 解不开; 库中无明文 token; 未知 version needs_reauth; 轮换后新 version 可解旧 version 行 CAS | 明文降级 / AAD 去 account 转红 |
| 密钥材料不入备份/日志 | manifest 钉 | 备份 manifest/日志扫描无 key material 字段与值形 | manifest 带密钥转红 |
| 刷新单飞 + version CAS + lost 可恢复不重放 | refresh journal | 并发只一胜; 失败方不重放旧 refresh; 响应丢失标 lost, 下次刷新转 needs_reauth 不重放旧 token 不覆盖 | 双刷 / 重放旧 token / 覆盖新版本转红 |
| 正向基线: 正常绑定 + 正常刷新业务可用 | 全流程假 provider | 绑定落库 tenant+provider+account 齐; 刷新后新 token 调业务成功 version+1 | 误拒合法流程转红 |
| 粘贴备路正向: 只读 scope/24h/日志无原文 | paste-token + 使用时强制 | 绑定落库 scope readonly; 写操作拒只读可用; 24h 临界内可用过期拒; 日志扫描无原文 | 误拒备路 / scope 只存不强制 / 过期不强制转红 |
| secret 扫描模式集 (v2.4 七模式 + JSON 引号键 + 大写 env) | secret_scan.py | 每模式合成样本命中; 占位符七项不命中 | 删任一模式转红 |
| YAML 形态: 行首锚定四 snake 键, 无引号/单双引号键, 行尾注释, 统一终止符截断 (v2.6-v2.8) | secret_scan.py | 四键样本/缩进/引号键/行尾注释/七终止符 placeholder 不命中真值命中/值长 7-8 边界/近似键非行首不命中 | 删形态/去任一键/去锚定/删任一终止符/恢复空白-# 两类/截断误作用引号值各转红 |
| camelCase 四键三子形态 + 引号键两种引号 (v2.6/v2.7) | secret_scan.py | 四键 x 子形态样本逐一命中; 等号分隔; 近似键不命中; placeholder 终止符截断 | 删子形态/去任一键/大小写不敏感/恢复不截断各转红 |
| 占位符精确闭集七项全等大小写精确 | secret_scan.py | 七项逐一不命中; 八近似值逐一命中 | 泛化通配/前缀子串/大小写不敏感/闭集增项/删豁免各转红 |
| 旧 secret 盘点/切换/回滚计划 + 新包停注入扫描钉 | workflow + docs/oauth-hub-plan.md | workflow 无 notion secret 注入; 扫描包配置无 secret 形; 窗口外回滚拒/窗口内回滚成功 (计划层) | 恢复注入 / 窗口外回滚转红 |
| 扫描不误伤自身: 精确文件豁免闭集 | secret_scan.py 豁免表 | 扫描仓库自身测试/文档合成样本不红; 豁免外同形仍红 | 豁免泛化为目录通配转红 |

## 已知限制 (随头注明)
- P2 会话未合入: session 绑定为 interim 一次性 cookie, P2 后换主会话哈希.
- 角色体系未落地: 管理员 = tenant key, 回调重验同一断言; 降权钉以
  鉴权失效/非管理员形态覆盖.
- provider 真实交换/撤销/业务调用无真凭据实测 UNKNOWN (假 transport 钉).
- 旧 secret 真轮换、旧令牌失效实测: R-01 另批, 本 PR 只写计划与窗口钉.
- Flutter 端改走 Hub 端点不在本切片 (安装包停注入后旧直连路径失效,
  粘贴备路兜底; 客户端接线随 P7/后续卡).
