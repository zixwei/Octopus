#!/usr/bin/env bash
# Octopus Hub 原地滚动更新: 不用 Reset VM, 全队断连从分钟级降到秒级。
#
# 为什么不用 Reset: GCP startup script 每次开机都跑 apt-get +
# docker-compose up --build, Funnel 后端整段不可达 (2026-12-15 实测
# 20 分钟 502)。成员 key 本身不失效 (DB 在 fleet-data 卷里), 断的
# 是通道; 更新越短, 全队感知越小。
#
# 流程: git pull -> 先 build 新镜像 (旧容器继续服务) -> up -d 只
# 重建 api 容器 (秒级) -> 健康门禁 -> 失败自动回滚旧镜像。
#
# 用法 (在 Hub 机器上, 仓库任意位置):
#   bash fleet-kit/scripts/hub_update.sh [--dry-run]
# 环境变量:
#   OCTOPUS_REPO   仓库根目录 (默认: 脚本上两级)
#   HUB_HEALTH_URL 健康检查地址 (默认 http://127.0.0.1:8000/health)
set -euo pipefail

DRY_RUN=0
[ "${1:-}" = "--dry-run" ] && DRY_RUN=1

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="${OCTOPUS_REPO:-$(cd "$SCRIPT_DIR/../.." && pwd)}"
HEALTH_URL="${HUB_HEALTH_URL:-http://127.0.0.1:8000/health}"
cd "$REPO/fleet-kit"

# VM 上是 docker-compose v1, 新机器是 compose v2 插件, 都认。
if [ "$DRY_RUN" = 1 ]; then
  COMPOSE=(docker compose)
elif docker compose version >/dev/null 2>&1; then
  COMPOSE=(docker compose)
elif command -v docker-compose >/dev/null 2>&1; then
  COMPOSE=(docker-compose)
else
  echo "hub_update: 找不到 docker compose" >&2; exit 1
fi

run() {
  echo "+ $*"
  [ "$DRY_RUN" = 1 ] || "$@"
}

wait_healthy() {
  local tries="${1:-30}"
  for _ in $(seq 1 "$tries"); do
    if curl -fsS -m 3 "$HEALTH_URL" >/dev/null 2>&1; then
      echo "hub_update: health OK ($HEALTH_URL)"; return 0
    fi
    sleep 2
  done
  echo "hub_update: health 60s 未恢复" >&2; return 1
}

# 记下当前镜像, 回滚用。容器不在跑时为空, 跳过回滚。
OLD_IMAGE=""
if [ "$DRY_RUN" = 0 ]; then
  CID="$("${COMPOSE[@]}" ps -q api 2>/dev/null || true)"
  [ -n "$CID" ] && OLD_IMAGE="$(docker inspect -f '{{.Image}}' "$CID" 2>/dev/null || true)"
fi
echo "hub_update: repo=$REPO old_image=${OLD_IMAGE:-none}"

cd "$REPO"
# 本地 compose 改动是部署机自己的 sed (绑 127.0.0.1 等), pull 前
# 先丢弃, pull 后由下面两条 sed 重打, 避免冲突被吞。
run git checkout -- fleet-kit/docker-compose.yml
run git pull --ff-only
cd fleet-kit
run sed -i 's/- "8000:8000"/- "127.0.0.1:8000:8000"/' docker-compose.yml

# 先 build: 这一步旧容器还在服务, 全队无感。
run "${COMPOSE[@]}" build api
# 再 up -d: 只重建 api 容器, 断连窗口 = 容器重启的几秒。
run "${COMPOSE[@]}" up -d api

if [ "$DRY_RUN" = 1 ]; then
  echo "hub_update: dry-run 结束, 未执行任何变更"; exit 0
fi

if wait_healthy 30; then
  echo "hub_update: 更新完成, $(git -C "$REPO" rev-parse --short HEAD)"
  exit 0
fi

# 健康门禁没过: 回滚旧镜像, 别让全队陪着等排查。
if [ -n "$OLD_IMAGE" ]; then
  echo "hub_update: 回滚到旧镜像 $OLD_IMAGE" >&2
  IMAGE_NAME="$("${COMPOSE[@]}" config --images 2>/dev/null | head -1 || true)"
  if [ -n "$IMAGE_NAME" ]; then
    docker tag "$OLD_IMAGE" "$IMAGE_NAME"
    "${COMPOSE[@]}" up -d api
    wait_healthy 30 || echo "hub_update: 回滚后仍不健康, 查 docker compose logs api" >&2
  fi
fi
exit 1
