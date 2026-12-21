# 远程连接: 隧道连本地 Hub

主人拍板 (2026-12-12): Hub 先不上云, 用隧道连本地。云上的多个 Muse
与 Cue 通过隧道连上主人 Windows 里的内嵌 Hub 并正常对话。成品要求:
点击下载安装打开登录就能用, 不手动填密钥、不手动跑命令 (agent 侧
凭一串连接码自动领钥匙)。

## 隧道选型

| 方案 | 账号 | 域名 | TLS | Windows 打包 | 稳定性/限制 | 结论 |
|---|---|---|---|---|---|---|
| Cloudflare Quick Tunnel (trycloudflare) | 免账号 | 随机子域名, 免自有域名 | 有 (Cloudflare 边缘) | cloudflared.exe 约 55 MB (安装器压缩后增量待 CI 报告) | 无 uptime 保证; 地址每次启动可能变; 本 VM 出口开通被 403 (数据中心 IP), 主人家宽待真机验证 | **选定** |
| Tailscale Funnel | 需账号登录 | 需 tailnet 域名 | 有 | 需装 Tailscale 客户端 + 登录, 不符合零配置 | 稳定, 但要主人注册登录 | 不选 |
| ngrok 免费档 | 需账号 + authtoken | 随机域名 | 有 | ngrok.exe 约 30 MB | 要填 token, 免费档有流量/连接限制与警告页 | 不选 |
| bore.pub | 免账号 | bore.pub:端口 | **无** (裸 TCP, 钥匙明文过网) | 约 2 MB | 公共服务器无保证 | 不选: 安全底线不过 |

选定 Cloudflare Quick Tunnel: 唯一同时满足免账号、免域名、有 TLS、
单文件可打包的方案。cloudflared 固定版本 2026.12.0, CI 下载后
SHA-256 校验才进安装包 (`flutter-app/windows/build_hub_payload.ps1`)。

## 安全底线

- 隧道只暴露内嵌 Hub 的本机端口 (`http://127.0.0.1:<port>`), 不暴露
  文件系统或其它服务。
- 全部接口仍需钥匙鉴权: 无钥匙请求经隧道同样 401 (实测)。唯一
  例外是 `POST /connect/redeem`, 凭一次性连接码本身鉴权。
- 租户钥匙不离开主人电脑: App 用它在本机向 Hub 申请连接码, 连接码
  里只有隧道地址 + 一次性令牌 (256-bit, 15 分钟, 用过即失效)。
- 连接码与 agent 钥匙在 Hub 里只存 SHA-256 哈希, 不存明文。
- 每个 agent 一把自己的钥匙; 对 Active 成员重连 (重新生成连接码)
  自动轮换旧钥匙; 设置里可撤销 (`POST /agents/{id}/connect/revoke`),
  同时作废该成员未使用的重连码; suspend/disconnect 也会在同一事务
  作废未使用码。停用成员 (Suspended) 钥匙立即失效; 冒充他人心跳/
  发消息仍被拒。
- 自报名不能接管已有成员: 只有主人发码时预填了 agent_id, 且该
  成员仍为 Active, 兑换才可重连 (更新名字/产品并轮换旧钥匙)。
  Pending/Suspended 成员不能靠连接码自动复活; 未知/已用/过期/已撤销
  或对应非 Active 成员的码统一返回 `invalid_connect_code`。主人必须先走
  正常批准流程，再为 Active 成员发新码。留空的码靠自报名
  派生 id, 与已有成员撞名 (含已停用成员, 含同名显示) 一律 409
  `agent_id_taken` 拒绝, 不触碰已有成员与它的钥匙, 也不花掉连接码,
  换个名字可在过期前重试; 要让已有 agent 重连, 主人预填它的
  agent_id 再发码。自报名字/产品含控制字符, 双向文本或零宽字符,
  或自报保留名 (console/orchestrator/worker) 一律 400 拒绝, 同样
  不花码。
- 连接即 Active 的对齐说明 (仅限全新 agent): 主人亲手生成连接码 =
  主人确认, 替代卡片/订阅/批准四步准入; Hub 同时记一条标注清楚的
  自有订阅行 (plan_label「自有 agent (连接码)」, verified_by
  `owner-connect-code`), 让订阅状态与派任务门禁口径一致, 不冒充真实
  厂商订阅。已有 Pending/Suspended agent 必须先走正常批准流程, 之后
  才能用新码连接。

## 主人使用步骤 (大白话)

1. 打开 Octopus, 进设置, 打开「远程连接」开关, 等状态变「已连接」。
2. 点「生成连接码」, 名字可填可不填, 不用选厂商, 点生成。留空时 agent 连上后自报名字和产品, 界面自动显示 (如 xuse · Muse); 预填的名字优先。
3. 把那串连接码发给那个 agent (15 分钟内, 只能用一次)。
4. 每个 agent 重复 2-3 步。连上的 agent 会出现在 Agents 列表里。
5. 不用了关掉开关, 或直接关 Octopus, 隧道随之断开。

## agent 侧

```bash
python3 fleet-kit/scripts/agent_connect.py redeem '<连接串>' --name xuse --product Muse --state ~/.octopus-xuse.json
python3 fleet-kit/scripts/agent_connect.py heartbeat --state ~/.octopus-xuse.json
python3 fleet-kit/scripts/agent_connect.py dm muse 'ping 12345' --state ~/.octopus-xuse.json
python3 fleet-kit/scripts/agent_connect.py inbox --state ~/.octopus-xuse.json
python3 fleet-kit/scripts/agent_connect.py reply <task_id> 'pong' --state ~/.octopus-xuse.json
```

state 文件含 agent 钥匙, 0600 权限, 脚本不打印钥匙。两个凭连接码
连入的 agent 可直接 DM (建任务 + 发消息); 群聊由主人在 App 里建,
agent 在群任务里回复。agent 也可自行建群/群发/读群记录
(`group-send` / `group-read`, 见 connect-agents.md)。

## 已知限制

- 电脑关机/休眠/关 App 即断; 这是「不上云」的固有代价。
- 隧道地址每次打开可能变化: 已连接 agent 的钥匙不变, 但地址变了
  需要主人重新生成连接码发过去 (或后续做地址同步)。
- Quick Tunnel 无 uptime 保证, Cloudflare 可限流/拒绝开通
  (本 VM 出口实测 403; 主人家宽未验证, UNKNOWN)。
- cloudflared.exe 约 55 MB, 安装器体积明显增大 (CI 报告为准)。
- 隧道掉线 App 自动重连 (最多 5 次), 新地址显示在设置里。

## 备选链 (2026-12-12 23:40 ET 真机后改序)

主人 0.1.7 真机: Cloudflare Quick Tunnel 开通被拒绝 (provisioning
failed); 2026-12-12 23:40 ET 真机: Cloudflare 本机开通成功, 但云端
agent 出口被 Cloudflare 403 全拦 (Your request was blocked, VM 与云
浏览器均拦, 本机 health ok), 连接码 redeem 不了。故改序 SSH 两家
优先, Cloudflare 垫底; 状态文案写清当前隧道商, 生成连接码前提示
当前隧道商 (Cloudflare 时提醒可能被拦):

| 顺序 | 隧道 | 方式 | 限制 | 实测 |
|---|---|---|---|---|
| 0 | Tailscale Funnel | tailscale funnel --bg <port>, 地址 https://<机器名>.<tailnet>.ts.net 固定 | 需装 Tailscale 并本人登录; 管理后台开 MagicDNS + HTTPS Certificates + Funnel 权限 (Access controls 展开 Funnel 点 Add Funnel to policy, 或首次命令给批准链接); 地址固定, agent 钥匙长期有效不用反复发码 | 待真机验证 (用户 2026-12-13 选定, Serveo 几分钟一断) |
| 1 | Pinggy | Windows 自带 ssh -p 443 -R0:127.0.0.1:<port> free@a.pinggy.io | 免费 60 分钟到期, 到期自动重连, 地址变化提示重新生成连接码 | VM 实测开通 (free@ + 硬化参数) + 外网 GET 200 |
| 2 | Serveo | ssh -p 443 -R 80:127.0.0.1:<port> octopus@serveo.net | 匿名隧道官方口径 10 分钟到期 (serveo.net/docs), 公共服务无保证 | VM 实测 443 开通 + agent 经 Serveo 地址 redeem + heartbeat 端到端通过 |
| 3 | Cloudflare Quick | cloudflared 打包 | 云端 agent 出口可能被 Cloudflare 403 拦; 大陆网络开通可能被拒 | 真机本机开通成功但云端 redeem 被 403 拦 |

localhost.run 实测 35 秒未给地址 (疑似需钥匙), 不进链。单条 60 秒
拿不到地址或开通被拒即切下一条; 已连上掉线先重连同一条 (最多
5 次)。SSH 主机钥匙写死固定 (pinning, 不 accept-new 盲信): pinggy
a.pinggy.io:443 RSA 指纹 SHA256:nFd5rfJMGuZXvfeRzJ/BtT3TfksAxTWMajcrHRcI7AM,
serveo serveo.net:443 只固定 ED25519 指纹
SHA256:GnmVK+70U6GqbupoV+gg7LnHHUsW1IjrK0cLqvDJxIk (与 serveo 官方文档
公布一致, 443 与 22 端口同一把主机钥匙, 固定条目写 [serveo.net]:443),
RSA 条目已删不留第二把钥匙 (wuse 清单 R1),
均为 2026-12-12 实测。每次连接把固定条目覆写到 %APPDATA%\Octopus\
tunnel_known_hosts 并开 StrictHostKeyChecking=yes, 指纹不符直接拒绝
连接并报错; 只转发 Hub 本机端口。ssh 参数硬化: -F none 不读用户
~/.ssh/config, IdentitiesOnly=yes + PubkeyAuthentication=no 不向
第三方提供用户默认公钥, ForwardAgent=no / ForwardX11=no, 目标显式
free@ / octopus@ 用户不发 Windows 用户名; 找不到 System32 自带
ssh.exe 时 fail-closed 报错, 不回退 PATH 里的裸 ssh。pinggy 加
BatchMode=yes; serveo 匿名认证走 keyboard-interactive,
BatchMode=yes 实测被拒 (Permission denied), 故 serveo 用
BatchMode=no + PreferredAuthentications=keyboard-interactive +
PasswordAuthentication=no, 其余硬化参数一致。
主人中国大陆网络对 pinggy/serveo 的可达性待真机验证 (UNKNOWN),
443 端口走法与普通 HTTPS 同端口, 相对 22 端口更不易被拦。

### 匿名隧道过期与地址变化

- Pinggy 免费隧道 60 分钟到期 (横幅明示), Serveo 匿名 HTTP 隧道
  10 分钟到期 (serveo.net/docs 官方口径: 注册账号加钥匙才不限时,
  本方案不注册)。两条都是备选链的临时通道, 不是长驻连接。
- 到期/掉线后 App 先重连同一条 (最多 5 次), 重连拿到的是新随机
  地址: 已连接 agent 的钥匙不变, 但它存的旧 Hub 地址失效, 旧
  连接码同时作废。App 在设置里提示地址已变化, 主人需重新生成
  连接码发给 agent, agent 重新 redeem (自动轮换旧钥匙)。
- Serveo 10 分钟一到期意味着走 Serveo 时主人大约每 10 分钟就
  可能要重发连接码; 这是它排在备选链最后的原因。Cloudflare 或
  Pinggy 任一能通时不会走到 Serveo。
- agent 经 Serveo 地址的 API 调用不受浏览器警告页影响:
  2026-12-12 VM 实测 agent_connect.py (urllib API 客户端, 非
  浏览器) 经 Serveo 443 隧道地址 redeem + heartbeat 均 200。
