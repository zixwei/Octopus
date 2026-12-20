# 密钥库 (Secret Vault)

主人把 API 密钥等秘密存进 Hub, 逐条授权给哪些 agent; 被授权的
agent 用自己的钥匙取用, 没授权的一律 403。程序里「密钥库」页
管理: 新增 / 更新值 / 删除 / 授权。已保存项再次点击显示内容
(#r9bsit): 结构化值 (JSON) 的非密码字段 (服务器/账号/端口等)
回显, 密码与未知字段从不回显, 留空保存即保留已存密码, 改账号
不用重填。

## 接口

| 接口 | 谁能用 | 说明 |
|---|---|---|
| `POST /secrets` | 租户钥匙 (主人) | 新增或更新一条; `agent_ids` 给了就同时替换授权名单, 不给则保持原授权; `keep_sensitive_fields=true` 时结构化更新留空的敏感字段保留已存值; `validity_days` 见下「有效期」 |
| `GET /secrets` | 租户钥匙 | 名字 + 授权名单 + 时间 + 到期倒计时, 无原文、无密文 |
| `GET /secrets/expiry/reminders` | 租户钥匙 | 领到期提醒: 到期前 7/3/1 天各一条, 每条只发一次 (原子认领) |
| `PUT /secrets/{name}/expiry` | 租户钥匙 | 只改有效期不重填值: `validity_days` 正整数重新计时, `null` 永不过期, 缺字段拒绝 |
| `GET /secrets/{name}` | 租户钥匙 | 脱敏详情: 结构化值的非密码字段 (白名单) 回显 + 敏感字段名/`password_set` 标记; 密码、未知字段、纯文本值永不回显 |
| `PUT /secrets/{name}/grants` | 租户钥匙 | 替换授权名单; 名单里有未接入成员整单拒绝 |
| `DELETE /secrets/{name}` | 租户钥匙 | 删除密钥与全部授权 |
| `POST /secrets/rotate` | 租户钥匙 | 主密钥轮换: 全部条目重加密到当前主密钥 |
| `GET /agent/secrets` | agent 钥匙 | 我被授权的名字清单 (没授权的看不见) |
| `GET /agent/secrets/{name}` | agent 钥匙 | 取原文; 未授权与不存在同为 403, 不泄露存在性 |

Hub 内部密钥 (保留名, 不授权给任何 agent): `octopus-wake-smtp`
是唤醒发信的 SMTP 账号 (JSON), 主人在程序「密钥库」页顶
「唤醒发信 (SMTP)」表单里填, 只由 Hub 自己发唤醒邮件时读。
写入时授权名单强制清空, `PUT .../grants` 给它授权会被拒
(`hub_only_secret`), agent 读它一律 403。不走 .env, 不走外部密钥库。

agent 侧命令行 (`fleet-kit/scripts/agent_connect.py`):

```bash
agent_connect.py secrets list            # 我能取哪些名字
KEY=$(agent_connect.py secrets get groq-api-key)   # 原文只进调用方变量
```

`secrets get` 把原文写到 stdout 供调用方进程捕获, 不写日志、
不写文件、不进 argv。调用方同样不要把取到的值打印或落盘。

## 有效期

主人保存密钥时直接填有效期多久 (`validity_days`, 天, 1-3650,
可不填): Hub 按保存时刻 + 有效期自动计时 (`expires_at`)。
到期前发三条提醒 -- 到期前 7 天、3 天、1 天各一条, 每条只发
一次: 程序打开密钥库页时经 `GET /secrets/expiry/reminders`
原子认领并横幅展示, 两个客户端同时打开也不会重复。有效期
短于提醒阈值时 (如只填 2 天) 对应提醒立即到期, 三条照样
齐: 7 天与 3 天的先到, 1 天的在到期前一天到。

- 不填有效期 = 永不过期。之后更新值时不提 `validity_days`
  保持原计时不变; 传 `null` 清除计时; 传新天数从这次保存
  重新计时并重新武装三条提醒。只续期不改值走
  `PUT /secrets/{name}/expiry`, 不用重填密钥。
- 过期后 agent 取用一律 403, 与未授权/不存在同答, 不泄露
  存在性; 主人列表里标「已过期」, agent 清单带 `expired`
  标记可提醒主人续期。过期不自动删除, 恢复必须填新有效期
  续期 (保存时带 `validity_days`, 或 `PUT .../expiry`); 只更新
  值不提有效期会保持已过期的计时, 成员仍然取不到。
- 列表/详情/agent 清单带 `validity_days`、`expires_at`、
  `expired`、`days_remaining`、`next_reminder_at`。
  `validity_days` 只认正整数: 0、负数、小数、字符串、布尔、
  超过 3650 一律 400 `invalid_validity_days`, 不猜。

名字规则: 字母/数字开头, 只用字母、数字、`.`、`_`、`-`,
最长 128。值上限 64 KiB, 不能为空。提醒接口是两段路径
`GET /secrets/expiry/reminders`, 与 `GET /secrets/{name}` 不
碰撞: 名叫 `expiry-reminders` (或 `expiry`) 的密钥详情照常可达。

降级注意: 把 Hub 降回没有有效期功能的旧版时, 计时列保留在库
里但旧版不执行过期拒绝, 升级回来前过期密钥会被当作正常密钥
读出; 降级期间不要依赖过期保护。

## 加密与主密钥

- 算法: AES-256-GCM (`cryptography` 库), 每条写入用新的
  96-bit 随机 nonce; 租户 id + 密钥名作附加认证数据 (AAD),
  密文行被挪到别的租户或改名后解不开。库里只存 nonce +
  密文 + 主密钥指纹 (`key_id`, 主密钥 SHA-256 前 16 位十六进制,
  只是标识, 不是钥匙本身)。明文不落库、不进审计、不进日志、
  不在任何管理接口回显 -- 主人自己的租户钥匙也读不回原文,
  改值只能覆盖写入。
- 主密钥来源, 按顺序取第一个:
  1. 环境变量 `AI_FLEET_SECRET_MASTER_KEY` (base64url 编码的
     32 字节), 部署方自己保管;
  2. 环境变量 `AI_FLEET_SECRET_MASTER_KEY_FILE` 指向的钥匙文件;
  3. Hub 数据库同目录的 `secret-master.key`: 首次使用时自动
     生成, 权限 0600。内嵌 Hub 的数据目录本身已被限制为当前
     用户可访问 (Windows ACL / POSIX 0700), 主密钥与数据库
     同目录、同保护。已有文件若权限过宽, Hub 会收紧到 0600
     并记一条警告日志 (只记路径)。
- 主密钥文件已存在但内容不合法时 fail closed: 拒绝使用、
  绝不自动重新生成覆盖 (新钥匙会让全部已存密钥变砖)。
  环境变量设了但不合法同样拒绝, 密钥库接口返回 503
  `secret_vault_unavailable`, 错误信息不带钥匙内容。
- 校验失败的响应只带固定错误码, 不回显提交的值 (请求体字段
  故意不做框架层类型约束, 避免 422 把输入原文带回响应)。

## 授权与审计

- 授权关系入库 (`secret_grants`, 按租户隔离): 只有名单里的
  agent, 用它自己的 agent 钥匙, 且账号处于 Active, 才能取。
  暂停 agent 即吊销其钥匙, 授权随之失效; 取消勾选立即收回。
- 审计走现有 hash 链审计日志, 只记谁、何时、取了哪个名字:
  `secret.create` / `secret.update` / `secret.delete` /
  `secret.grants` / `secret.rotate` / `secret.access` /
  `secret.expiry` (改有效期) / `secret.expiry_reminder` (提醒认领) /
  `secret.detail_view` (脱敏详情查看, 同样只有名字)
  (取用在原文返回前先落审计, 审计写失败则取用失败)。
  被拒的取用 (403) 由拒绝审计记录, 同样只有名字与请求者。
  任何审计条目都不含密钥值。

## 威胁模型

防得住:

- 数据库文件被单独拿走 (备份、误发、只读泄露): 只有密文,
  没有主密钥解不开。
- 未授权 agent (含同租户其他成员) 取用或探测有哪些密钥:
  403 且与不存在不可区分; 清单只列自己被授权的。
- 租户钥匙泄露后读原文: 管理接口从不返回敏感原文, 只回显
  非密码字段如账号/服务器 (但泄露者能改授权、删密钥、覆盖值
  -- 租户钥匙仍是最高权限, 照旧保管)。
- 密文行被篡改、挪租户、改名: GCM 认证 + AAD 校验失败,
  返回 503 `secret_decrypt_failed`, 不返回任何明文片段。

防不住 (如实说明):

- Hub 所在机器被攻陷、或主密钥文件与数据库一起被拿走:
  两者齐全即可解开全部密钥。这是本地密钥库的固有边界;
  需要更高保证时把主密钥放环境变量并与数据库分开保管,
  或换外部 KMS (本版不做)。
- 被授权的 agent 本身泄露取到的值: 授权即信任。审计能查
  谁何时取过, 收回授权能止损, 但已取走的值要在源头
  (服务商处) 轮换。
- 主人电脑上的其他同用户进程读主密钥文件: 与数据库同级
  保护, 靠操作系统账号隔离。

## 主密钥轮换

1. 生成新主密钥 (32 随机字节, base64url)。
2. 部署环境设 `AI_FLEET_SECRET_MASTER_KEY`=新钥匙,
   `AI_FLEET_SECRET_MASTER_KEYS_OLD`=旧钥匙 (多个旧钥匙逗号
   分隔, 只用于解密), 重启 Hub。此阶段新旧都能读。
3. 主人调用 `POST /secrets/rotate`: 全部条目重加密到新钥匙,
   返回重加密条数与失败名单 (失败条目原样保留)。
4. 失败名单为空后, 去掉 `AI_FLEET_SECRET_MASTER_KEYS_OLD`
   并重启, 旧钥匙作废销毁。
5. 用文件型主密钥时同理: 新钥匙写进环境变量 (优先于文件),
   旧文件内容填进 `AI_FLEET_SECRET_MASTER_KEYS_OLD`,
   轮换完成后再删除旧文件或把新钥匙写回文件并去掉环境变量。

单条密钥的值轮换不用走上面流程: 在「密钥库」页「更新值」
覆盖写入即可, 授权名单不变。

## 连接器墓碑对 (受管记录, #342)

连接器云同步的删除水位是受管记录, 写层强制, 不是普通密钥:

- `connector-tombstone.<connector>.<account>`: 现墓碑, 存在即已断开;
  `tomb_stamp` 由服务端赋值 (大于全部历史水位), 客户端给的戳不采信。
- `connector-cleared.<connector>.<account>`: 已清除水位
  (`cleared_stamp`/`cleared_kind`), 存在表示墓碑对已知;
  `{null, null}` 是从未断开的 known-null 标记。两记录皆缺失 =
  水位未知, 客户端 fail-closed (零 Push、不删本机, 显式重存救回)。
- 删除墓碑记录 = fold: 同一事务把水位抬到
  `max(旧水位, 现戳)` 后删墓碑行, 水位永不因裸删丢失;
  手动在密钥库页删墓碑同样 fold。直接删水位记录被拒绝
  (`managed_secret_delete_protected`), 水位回退写被拒绝
  (`cleared_stamp_regression`)。
- 受管记录不可授权给 agent、不可设过期; 凭据详情 join 墓碑对
  字段 (`tomb_stamp`/`cleared_stamp`/`cleared_kind`/`pair_known`)。
- 遗留库首次连接器访问触发 backfill (单事务串行化): 墓碑身份
  水位 real 化 (写值与 fold 重合), 凭据身份写 migrationFence
  围栏, 不覆盖已有 real 水位。
