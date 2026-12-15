#!/usr/bin/env bash
# Octopus Hub 原地滚动更新: 不用 Reset VM, 全队断连从分钟级降到秒级。
#
# 为什么不用 Reset: GCP startup script 每次开机都跑 apt-get +
# docker-compose up --build, Funnel 后端整段不可达 (2026-12-15 实测
# 20 分钟 502)。成员 key 本身不失效 (DB 在 fleet-data 卷里), 断的
# 是通道; 更新越短, 全队感知越小。
#
# 流程: git pull -> 先 build 新镜像 (旧容器继续服务) -> up -d 只
# 重建 api 容器 (秒级) -> 健康门禁 -> up 失败或门禁失败都回滚旧镜像。
#
# 用法 (在 Hub 机器上, 仓库任意位置):
#   bash fleet-kit/scripts/hub_update.sh [--dry-run]
# 环境变量:
#   OCTOPUS_REPO   仓库根目录 (默认: 脚本上两级)
#   HUB_HEALTH_URL 健康检查地址 (默认 http://127.0.0.1:8000/health)
set -euo pipefail

DRY_RUN=0
case "$#" in
  0) ;;
  1)
    if [ "$1" = "--dry-run" ]; then
      DRY_RUN=1
    else
      echo "usage: hub_update.sh [--dry-run]" >&2; exit 2
    fi
    ;;
  *)
    echo "usage: hub_update.sh [--dry-run]" >&2; exit 2
    ;;
esac

# 并发锁: 两个更新同时跑会互相踩镜像 tag。dry-run 不占锁。
if [ "$DRY_RUN" = 0 ] && command -v flock >/dev/null 2>&1; then
  exec 9>"${TMPDIR:-/tmp}/hub_update.lock"
  if ! flock -n 9; then
    echo "hub_update: 已有更新在跑, 退出" >&2; exit 1
  fi
fi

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
  echo "hub_update: health $tries 次重试未恢复" >&2; return 1
}

# 更新前记下旧镜像 id 和镜像名, 回滚用。镜像名从运行容器 inspect
# 取, 不靠 compose config 插值 (插值失败时回滚会静默失效)。
OLD_IMAGE=""
IMAGE_NAME=""
if [ "$DRY_RUN" = 0 ]; then
  CID="$("${COMPOSE[@]}" ps -q api 2>/dev/null || true)"
  if [ -n "$CID" ]; then
    OLD_IMAGE="$(docker inspect -f '{{.Image}}' "$CID" 2>/dev/null || true)"
    IMAGE_NAME="$(docker inspect -f '{{.Config.Image}}' "$CID" 2>/dev/null || true)"
  fi
fi
echo "hub_update: repo=$REPO old_image=${OLD_IMAGE:-none} image_name=${IMAGE_NAME:-none}"

# 回滚: 任一步失败都响亮打印, 不静默跳过。返回非零表示回滚未完成。
rollback() {
  if [ -z "$OLD_IMAGE" ] || [ -z "$IMAGE_NAME" ]; then
    echo "hub_update: 无法回滚: 更新前没取到旧镜像 (old_image=${OLD_IMAGE:-空} image_name=${IMAGE_NAME:-空}), Hub 可能处于 down 状态, 需人工处理" >&2
    return 1
  fi
  echo "hub_update: 回滚到旧镜像 $OLD_IMAGE (tag $IMAGE_NAME)" >&2
  if ! docker tag "$OLD_IMAGE" "$IMAGE_NAME"; then
    echo "hub_update: 回滚失败: docker tag $OLD_IMAGE $IMAGE_NAME 失败, Hub 可能处于 down 状态, 需人工处理" >&2
    return 1
  fi
  if ! "${COMPOSE[@]}" up -d api; then
    echo "hub_update: 回滚失败: 回滚 up -d api 失败, Hub 可能处于 down 状态, 需人工处理" >&2
    return 1
  fi
  if ! wait_healthy 30; then
    echo "hub_update: 回滚后仍不健康, 查 docker compose logs api" >&2
    return 1
  fi
  echo "hub_update: 回滚完成, 已恢复旧镜像" >&2
  return 0
}

apply_loopback_sed() {
  run sed -i 's/- "8000:8000"/- "127.0.0.1:8000:8000"/' docker-compose.yml
  if [ "$DRY_RUN" = 0 ] && ! grep -q '127\.0\.0\.1:8000:8000' docker-compose.yml; then
    echo "hub_update: compose 未绑 127.0.0.1 (sed 无命中), 停在 build 前, 旧容器未动" >&2
    return 1
  fi
}

cd "$REPO"
# 本地 compose 改动是部署机自己的 sed (绑 127.0.0.1), pull 前先
# 丢弃, pull 后由下面一条 sed 重打, 避免冲突被吞。pull 失败时
# 立刻重打 sed 恢复本地绑定, 不留 8000 对外暴露的 compose。
run git checkout -- fleet-kit/docker-compose.yml
if ! run git pull --ff-only; then
  echo "hub_update: git pull 失败, 恢复本地 compose 绑定后退出, 旧容器未动" >&2
  cd fleet-kit
  apply_loopback_sed || true
  exit 1
fi
cd fleet-kit
apply_loopback_sed

# 先 build: 这一步旧容器还在服务, 全队无感。build 失败旧容器安全。
run "${COMPOSE[@]}" build api
# 再 up -d: 只重建 api 容器, 断连窗口 = 容器重启的几秒。
# up 失败 (recreate 中途旧容器已停/已删) 与健康门禁失败走同一回滚。
if ! run "${COMPOSE[@]}" up -d api; then
  echo "hub_update: up -d api 失败, 执行回滚" >&2
  rollback || true
  exit 1
fi

if [ "$DRY_RUN" = 1 ]; then
  echo "hub_update: dry-run 结束, 未执行任何变更"; exit 0
fi

if wait_healthy 30; then
  echo "hub_update: 更新完成, $(git -C "$REPO" rev-parse --short HEAD)"
  exit 0
fi

# 健康门禁没过: 回滚旧镜像, 别让全队陪着等排查。
echo "hub_update: 健康门禁未过, 执行回滚" >&2
rollback || true
exit 1
