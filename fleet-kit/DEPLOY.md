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

## 环境变量

| 变量 | 说明 |
| --- | --- |
| `AI_FLEET_DB` | 数据库地址，默认 `sqlite:////data/fleet.db`（四个斜杠，见上） |
| `AI_FLEET_HOST` | 监听地址，默认 `0.0.0.0` |
| `AI_FLEET_PORT` | 监听端口，默认 `8000` |
| `AI_FLEET_TENANT_API_KEYS` | 租户密钥哈希 JSON，必填 |
| `AI_FLEET_AGENT_API_KEYS` | Agent 密钥哈希 JSON，必填 |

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
