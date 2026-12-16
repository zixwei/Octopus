# fleet-kit 部署指南

## 这是什么

fleet-kit 是 Octopus Hub 的一键自托管部署方式：只运行一个 FastAPI
服务（`api`），数据保存在 SQLite 文件中。

镜像基于 Python 3.12.3，服务监听 `0.0.0.0:8000`，健康检查为
`GET /health`。

Hub 同时内置 Skillpedia 技能索引 (`GET /skills/status|search|{slug}`),
agent 连上即可搜/读/装技能, 无需额外部署; 配置与用法见
[docs/skillpedia-connect.md](../docs/skillpedia-connect.md)。

## 前置条件

- Docker Engine 29.9.3+
- Docker Compose v2
- 本仓库的 `fleet-kit/` 目录

## 快速开始

```bash
cd fleet-kit
cp .env.example .env
python3 scripts/gen_keys.py demo --shell
```

把上面命令输出的 `AI_FLEET_TENANT_API_KEYS` 和
`AI_FLEET_AGENT_API_KEYS` 填入 `.env`（也可以用
`python3 scripts/gen_keys.py demo --env-file .env` 直接写入）。

```bash
docker compose --env-file .env up -d --build
curl http://127.0.0.1:8000/health
```

健康时应返回：

```json
{"status": "ok", "service": "agent-fleet-hub", "version": "1.0.0-fleet-kit"}
```

## 数据如何持久化

- 服务使用 `AI_FLEET_DB=sqlite:////data/fleet.db`（注意是四个斜杠：
  config 会去掉 `sqlite:///` 前缀，绝对路径必须写成 `sqlite://` +
  `/data/fleet.db`，写三个斜杠会变成相对路径 `data/fleet.db`，落在
  容器的工作目录里，重启就丢——这个坑已在 CI 里实测踩过）。
- `/data` 挂载到命名卷 `fleet-data`。
- `docker compose down` 和 `docker compose up` 不会删除数据。
- 只有 `docker compose down -v` 会删除该卷及其中的数据库。
- **不要改部署目录名，不要改 compose project 名**
  （`COMPOSE_PROJECT_NAME` / `-p`）。真实卷名是
  `<project>_fleet-data`，project 名默认取部署目录名；改名等于
  挂一个新空卷，Hub 起来像全新安装，和数据丢了看起来完全一样。
  真发生了先别慌：旧卷还在（`docker volume ls`），把目录名/
  project 名改回去再 `up -d` 即可，不要在新空卷上继续用。

## 日常命令

```bash
# 查看日志
docker compose logs -f api

# 停止服务（保留数据）
docker compose down

# 启动服务
docker compose up -d

# 拉取新代码后重建
docker compose up -d --build

# 彻底清理，包括删除数据卷
docker compose down -v
```

## 云端更新: 原地滚动, 不要 Reset VM

云端 Hub 更新**不要**靠 Reset 实例触发 startup script: 那条路每次
开机都跑 apt-get + 全量 build, Funnel 后端整段 502 (2026-12-15
实测 20 分钟), 全队断连。成员 key 本身不失效 (DB 在 `fleet-data`
卷里), 断的只是通道, 所以更新窗口越短越好。

在 Hub 机器上跑原地滚动更新 (先 build 新镜像、旧容器继续服务,
再只重建 api 容器, 门禁不过自动回滚旧镜像):

```bash
bash fleet-kit/scripts/hub_update.sh          # 真更新
bash fleet-kit/scripts/hub_update.sh --dry-run # 只看步骤
```

脚本依次做四件保护, 任一失败都响亮中止/回滚, 不静默跳过:

1. **本地 diff 备份**: `git checkout` 丢弃宿主机本地改动之前,
   已跟踪文件的 diff 存到备份目录 `local-diff-<时间戳>.patch`
   (0600, 无 diff 不生成)。未跟踪文件只警告列名, 不自动复制。
2. **数据备份**: build 成功后、`up` 之前, 把 `/data` 打包到
   备份目录 `hub-data-<时间戳>.tar.gz` (0600, 附 `.sha256`)。
   DB 用 sqlite backup API 做一致性快照, 主密钥
   `secret-master.key` 与 `shared-files/` 一并入包;
   `AI_FLEET_FILES_DIR` 或主密钥文件在 `/data` 外时也一并入包
   (`external-files/`, `external/secret-master.key`)。
   备份失败或校验不过就中止升级, 旧容器未动。没有运行中的
   api 容器时也中止; 首次部署/确认无数据才设
   `HUB_UPDATE_SKIP_BACKUP=1` 跳过。
3. **强门禁**: `/health` 只证明进程活着。脚本再查 DB 可读
   (quick_check + 关键表 + 计数)、密钥库解密抽查 (取一行
   secrets 走 vault 解密, 明文永不打印; 无行则验主密钥往返)、
   鉴权抽查 (无 key 请求 `/agents` 必须 401/403; 设了
   `HUB_GATE_API_KEY` 时带 key 必须 200)。任一不过回滚旧镜像。
4. **回滚只回镜像不回数据**: 新版若已迁移 DB 又门禁失败, 旧
   镜像可能读不了新 DB。这时用第 2 步的备份人工恢复 (见下),
   脚本不会自动恢复, 避免把升级后新写入的数据一并抹掉。

备份目录默认是仓库同级 `hub-backups/` (0700, 可用
`HUB_BACKUP_DIR` 改)。**备份含 DB+主密钥, 拿到备份就能解开
整个密钥库**: 不要上传/同步到任何地方, 定期人工清理旧备份。
用 env 主密钥 (`AI_FLEET_SECRET_MASTER_KEY`) 时密钥不在备份
包里, 宿主机 env 须另行保管, 否则恢复后密钥库解不开。

断连窗口 = api 容器重启的几秒。成员侧 `agent_connect.py watch
--loop` 对瞬态断连指数退避自动重连并补心跳, 无需手动重连、
无需重新生成连接码。Reset 只留给 VM 本身故障时用。

### 从备份恢复

```bash
cd fleet-kit
docker compose stop api
# 先确认卷名 (改过目录/project 名会挂错卷, 见上):
docker volume ls | grep fleet-data
# 把备份解回卷 (以 project 名 fleet-kit 为例, 按实际改):
docker run --rm -v fleet-kit_fleet-data:/data \
  -v "$PWD/../hub-backups:/backup:ro" \
  --entrypoint python3 fleet-kit-api -c \
  "import os, tarfile; [os.path.exists(p) and os.remove(p) for p in ('/data/fleet.db-wal', '/data/fleet.db-shm')]; tarfile.open('/backup/hub-data-<时间戳>.tar.gz').extractall('/', filter='data')"
docker compose up -d api
curl http://127.0.0.1:8000/health
```

包内路径是 `data/...`, 解到容器根目录即回到 `/data/...`。
`external-files/` 与 `external/secret-master.key` 是 `/data` 外
的共享文件目录/主密钥文件, 按原配置路径手工放回。恢复会覆盖
卷内现有 DB, 操作前先把当前卷也备份一份。

## 环境变量

| 变量 | 说明 |
| --- | --- |
| `AI_FLEET_DB` | 数据库地址，默认 `sqlite:////data/fleet.db`（四个斜杠，见上） |
| `AI_FLEET_HOST` | 监听地址，默认 `0.0.0.0` |
| `AI_FLEET_PORT` | 监听端口，默认 `8000` |
| `AI_FLEET_TENANT_API_KEYS` | 租户密钥哈希 JSON，必填 |
| `AI_FLEET_AGENT_API_KEYS` | Agent 密钥哈希 JSON，必填 |
| `AI_FLEET_SECRET_MASTER_KEY` | 密钥库主密钥 (base64url 32 字节)，可选；空 = 用 `/data/secret-master.key` |
| `AI_FLEET_SECRET_MASTER_KEY_FILE` | 主密钥文件路径 (容器内)，可选；须自己挂载该文件 |
| `AI_FLEET_SECRET_MASTER_KEYS_OLD` | 轮换期旧主密钥 (逗号分隔，只解密)，可选。代码读复数名；单数 `AI_FLEET_SECRET_MASTER_KEY_OLD` 也透传但代码不读 |
| `AI_FLEET_FILES_DIR` | 共享文件目录，可选；空 = `/data/shared-files`。指到 `/data` 外须自己挂卷 |
| `HUB_BACKUP_DIR` | hub_update.sh 备份目录，默认仓库同级 `hub-backups/` |
| `HUB_GATE_API_KEY` | hub_update.sh 门禁带 key 鉴权抽查用，可选，只从环境读 |
| `HUB_UPDATE_SKIP_BACKUP` | 设 1 跳过升级前数据备份 (首次部署才用) |

密钥变量来自 shell 环境或 `docker compose --env-file .env`。
真实密钥只保存在 `.env` 中，不要提交到仓库，也不要写进镜像。

## 冒烟测试

```bash
FLEET_HUB_URL=http://127.0.0.1:8000 \
FLEET_API_KEY="$FLEET_API_KEY" \
python3 scripts/docker_smoke.py
```

成功时输出 `SMOKE PASS`。重启后只验证持久化数据：

```bash
FLEET_HUB_URL=http://127.0.0.1:8000 \
FLEET_API_KEY="$FLEET_API_KEY" \
python3 scripts/docker_smoke.py --persist-only
```

成功时输出 `PERSIST PASS`。

## 故障排查

### 缺少密钥

如果启动时报错 `AI_FLEET_TENANT_API_KEYS is required` 或
`AI_FLEET_AGENT_API_KEYS is required`，说明 compose 的 `${VAR:?message}`
插值没有拿到值。请确认：

1. `.env` 已填写这两个变量；
2. 启动时使用了 `docker compose --env-file .env`；
3. 或者在 shell 中已 `export` 这两个变量。

### 健康检查失败

```bash
docker compose ps
docker compose logs api
curl -v http://127.0.0.1:8000/health
```

先看容器是否在运行、日志是否有启动异常，再确认端口映射
`8000:8000` 是否生效。

### 端口 8000 已被占用

先确认占用者，或改用其他宿主机端口，例如：

```yaml
ports:
  - "8001:8000"
```

改完后用 `http://127.0.0.1:8001/health` 检查。

### 数据库文件位置

数据库在命名卷 `fleet-data` 中的 `/data/fleet.db`，不在宿主机
工作目录里。如需检查卷，可用 `docker volume inspect fleet-data`。
