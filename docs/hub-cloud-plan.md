# Hub 上云方案 (待主人拍板, 未执行)

现状: Windows 版内嵌 Hub 已零配置可用。Hub 上云解决的是多设备/
多成员不在同一台电脑时共用一个 Hub (4-Muse 测试 #waiddq 也卡在这)。

## 选项

| 选项 | 做法 | 月成本量级 | 适合 |
|---|---|---|---|
| A. 小 VPS + Docker Compose | 现有 fleet-kit Dockerfile 直接跑, Caddy 自动 HTTPS, SQLite 卷持久化 | 约 $5-10 | 先跑通, 单租户/小团队 |
| B. PaaS 容器 (Fly.io/Render 类) | 推镜像, 挂持久卷, 平台给域名+HTTPS | 约 $5-25 | 不想管服务器 |
| C. 暂不上云 | 只用内嵌 Hub, 多设备各自本地 | $0 | 现在够用就先这样 |

推荐 A: 镜像和部署文档已现成 (fleet-kit/DEPLOY.md), 迁移成本最低;
写并发在 Stage 2 实测里是 SQLite 串行化, 单租户够用, 多租户再换
Postgres (storage 层需改造, 单独排期)。

## 需要主人定的 (定了我再动手, 涉及花钱/账号)
1. 选 A / B / C
2. 服务商与区域 (影响延迟; 成员主要在中国大陆+美国)
3. 域名 (用自己的还是平台子域名)
4. 预算上限

## 上云后验收
- HTTPS 健康检查 /health 200
- Windows 版高级设置切远程 Hub, 登录后成员/任务/群聊全通
- 4 个 Muse 直连同一 Hub, 实时推送 + 异步派发实测 (#waiddq)
- 备份: SQLite 卷每日快照, 恢复演练一次
- 密钥: 租户/成员 key 只存服务器环境变量 (哈希), 不进 git
