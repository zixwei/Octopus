#!/usr/bin/env bash
# Octopus Hub 原地滚动更新: 不用 Reset VM, 全队断连从分钟级降到秒级。
#
# 为什么不用 Reset: GCP startup script 每次开机都跑 apt-get +
# docker-compose up --build, Funnel 后端整段不可达 (2026-12-15 实测
# 20 分钟 502)。成员 key 本身不失效 (DB 在 fleet-data 卷里), 断的
# 是通道; 更新越短, 全队感知越小。
#
# 流程: 备份宿主机本地 diff -> git pull -> 先 build 新镜像 (旧容器
# 继续服务) -> 备份 /data (DB+主密钥+shared-files) -> up -d 只重建
# api 容器 (秒级) -> 健康门禁 (/health + DB 可读 + 密钥库解密抽查 +
# 鉴权抽查) -> up 失败或门禁失败都回滚旧镜像。备份失败在 up 之前
# 中止, 旧容器未动。回滚只回镜像不回数据: 新版若已迁移 DB, 靠
# 升级前备份人工恢复 (见 fleet-kit/DEPLOY.md 恢复一节)。
#
# 警告: 不要改部署目录名, 不要改 compose project 名
# (COMPOSE_PROJECT_NAME / -p)。数据卷名是 <project>_fleet-data,
# 改名等于挂一个新空卷, 看起来和数据丢了完全一样。
#
# 用法 (在 Hub 机器上, 仓库任意位置):
#   bash fleet-kit/scripts/hub_update.sh [--dry-run]
# 环境变量:
#   OCTOPUS_REPO   仓库根目录 (默认: 脚本上两级)
#   HUB_HEALTH_URL 健康检查地址 (默认 http://127.0.0.1:8000/health)
#   HUB_BACKUP_DIR 备份目录 (默认: 仓库同级 hub-backups/, 0700)。
#                  备份含 DB+主密钥, 等于能解开整个密钥库, 不要
#                  上传/同步到任何地方, 定期人工清理旧备份。
#   HUB_GATE_API_KEY 可选: 明文租户/agent key, 门禁带它请求
#                  /agents 必须 200。不设则只查无 key 必须被拒。
#                  只从环境读, 不打印, 不落盘。
#   HUB_UPDATE_SKIP_BACKUP=1 跳过 /data 备份 (首次部署/无数据时)。
#                  正常升级不要设: 没备份就不该动容器。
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

# HUB_GATE_API_KEY 走 curl -K 配置 stdin: 含 CR/LF/双引号可注入
# 额外 curl 配置行 (如 output= 落文件), 开工前拒绝, 不等门禁阶段。
case "${HUB_GATE_API_KEY:-}" in
  *$'\n'*|*$'\r'*|*'"'*)
    echo "hub_update: HUB_GATE_API_KEY 含换行/回车/双引号, 拒绝执行" >&2; exit 2 ;;
esac

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="${OCTOPUS_REPO:-$(cd "$SCRIPT_DIR/../.." && pwd)}"
HEALTH_URL="${HUB_HEALTH_URL:-http://127.0.0.1:8000/health}"
BACKUP_DIR="${HUB_BACKUP_DIR:-$REPO/../hub-backups}"
TIMESTAMP="$(date +%Y%m%d-%H%M%S)"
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
  # Optional expected commit: when set, /health must report exactly
  # that commit, otherwise the new container is not proven to be the
  # deployed HEAD (old container still answering, stale image, ...)
  # and we keep retrying until the caller rolls back.
  local expected_commit="${2:-}"
  local body
  for _ in $(seq 1 "$tries"); do
    if body="$(curl -fsS -m 3 "$HEALTH_URL" 2>/dev/null)"; then
      if [ -z "$expected_commit" ]; then
        echo "hub_update: health OK ($HEALTH_URL)"; return 0
      fi
      case "$body" in
        *"$expected_commit"*)
          echo "hub_update: health OK ($HEALTH_URL) commit=$expected_commit"
          return 0 ;;
        *)
          echo "hub_update: health commit 不匹配 (期望 $expected_commit), 继续重试" >&2 ;;
      esac
    fi
    sleep 2
  done
  echo "hub_update: health $tries 次重试未恢复" >&2; return 1
}

# /health commit 注入: pull 后、build/up 前把部署 HEAD 导出给
# compose 透传 (docker-compose.yml OCTOPUS_COMMIT)。不是 40 位
# hex 就中止, 此时旧容器未动。dry-run 只打印这一步。
EXPECTED_COMMIT=""
inject_commit() {
  if [ "$DRY_RUN" = 1 ]; then
    echo "+ export OCTOPUS_COMMIT=\$(git -C \"$REPO\" rev-parse HEAD)  # /health commit 版本证明, 校验 40 位 hex, 不合规中止"
    return 0
  fi
  local head
  if ! head="$(git -C "$REPO" rev-parse HEAD 2>/dev/null)" \
      || ! [[ "$head" =~ ^[0-9a-f]{40}$ ]]; then
    echo "hub_update: OCTOPUS_COMMIT 注入失败: git rev-parse HEAD 不是 40 位 hex, 中止升级, 旧容器未动" >&2
    return 1
  fi
  export OCTOPUS_COMMIT="$head"
  EXPECTED_COMMIT="$head"
  echo "hub_update: OCTOPUS_COMMIT=$head (/health commit 版本证明)"
  return 0
}

# 备份目录: 含主密钥, 权限收紧到 0700, 产物 0600。目录在仓库外,
# 避免被 git 误提交; 运维自设 HUB_BACKUP_DIR 也会被收紧。
# 注意: 本函数经 backup_local_diff/backup_data 以 `if ! fn` 调用,
# bash 在该上下文抑制函数内 set -e, 每步必须显式 || return 1,
# 不能靠 set -e 兜底 (wuse F1: 目录建失败曾 fail-open, 备份 tar
# 落进 git 工作树且升级照常)。
ensure_backup_dir() {
  if [ -z "${BACKUP_DIR:-}" ]; then
    echo "hub_update: 备份目录为空, 中止升级, 旧容器未动" >&2
    return 1
  fi
  if ! mkdir -p "$BACKUP_DIR"; then
    echo "hub_update: 备份目录创建失败: $BACKUP_DIR, 中止升级, 旧容器未动" >&2
    return 1
  fi
  if ! chmod 700 "$BACKUP_DIR"; then
    echo "hub_update: 备份目录 chmod 700 失败: $BACKUP_DIR, 中止升级, 旧容器未动" >&2
    return 1
  fi
  local resolved
  if ! resolved="$(cd "$BACKUP_DIR" 2>/dev/null && pwd -P)" || [ -z "$resolved" ]; then
    echo "hub_update: 备份目录无法解析为绝对路径: $BACKUP_DIR, 中止升级, 旧容器未动" >&2
    return 1
  fi
  BACKUP_DIR="$resolved"
  case "$BACKUP_DIR" in
    /*) ;;
    *)
      echo "hub_update: 备份目录不是绝对路径: $BACKUP_DIR, 中止升级, 旧容器未动" >&2
      return 1 ;;
  esac
  if [ ! -d "$BACKUP_DIR" ]; then
    echo "hub_update: 备份目录不是目录: $BACKUP_DIR, 中止升级, 旧容器未动" >&2
    return 1
  fi
  # 备份含 DB+主密钥, 不许落在 git 工作树内 (相对路径/误配同拦)。
  local repo_resolved
  repo_resolved="$(cd "$REPO" 2>/dev/null && pwd -P)" || repo_resolved=""
  if [ -n "$repo_resolved" ]; then
    case "$BACKUP_DIR/" in
      "$repo_resolved"/*)
        echo "hub_update: 备份目录在仓库工作树内: $BACKUP_DIR (含主密钥, 须放仓库外), 中止升级, 旧容器未动" >&2
        return 1 ;;
    esac
  fi
  return 0
}

# F3: checkout 丢弃本地改动之前, 先把已跟踪文件的本地 diff 存
# 带时间戳 .patch。无 diff 不生成文件。未跟踪文件不在 diff 里,
# 只警告列名, 不备份内容 (可能含 .env 类文件, 不自动复制)。
# diff 备份失败就中止: 宁可不升级, 不可无声丢宿主机改动。
backup_local_diff() {
  if [ "$DRY_RUN" = 1 ]; then
    echo "+ git diff --binary HEAD > $BACKUP_DIR/local-diff-$TIMESTAMP.patch (有本地 diff 时)"
    return 0
  fi
  if ! ensure_backup_dir; then
    return 1
  fi
  local patch="$BACKUP_DIR/local-diff-$TIMESTAMP.patch"
  local tmp="$BACKUP_DIR/.local-diff-$TIMESTAMP.patch.tmp.$$"
  if ! ( umask 077; git -C "$REPO" diff --binary HEAD > "$tmp" ); then
    rm -f "$tmp"
    echo "hub_update: 本地 diff 备份失败 (git diff --binary HEAD), 中止升级, 旧容器未动" >&2
    return 1
  fi
  if [ -s "$tmp" ]; then
    if ! chmod 600 "$tmp"; then
      rm -f "$tmp"
      echo "hub_update: 本地 diff 备份 chmod 600 失败, 中止升级, 旧容器未动" >&2
      return 1
    fi
    if ! mv "$tmp" "$patch"; then
      rm -f "$tmp"
      echo "hub_update: 本地 diff 备份落盘失败 (mv), 中止升级, 旧容器未动" >&2
      return 1
    fi
    echo "hub_update: 本地 diff 已备份 $patch (checkout/pull 后如需恢复: git apply)"
  else
    rm -f "$tmp"
    echo "hub_update: 无本地 diff, 不生成 patch"
  fi
  local untracked
  untracked="$(git -C "$REPO" status --porcelain --untracked-files=normal 2>/dev/null | grep '^??' || true)"
  if [ -n "$untracked" ]; then
    echo "hub_update: 警告: 有未跟踪文件 (不在 diff 备份里, pull 一般不动它们):" >&2
    echo "$untracked" | head -20 >&2
  fi
  return 0
}

# F1: up 之前备份 /data。容器内 python 流式 tar.gz 到宿主机:
# DB 用 sqlite backup API 做一致性快照 (WAL 下直接 tar 原文件
# 可能拿到半截), 以 data/fleet.db 入包; /data 其余文件 (主密钥
# secret-master.key, shared-files/) 原样入包。shared-files 是
# 备份时刻的近似快照, 备份期间上传的文件可能不完整。
# AI_FLEET_FILES_DIR / 主密钥文件在 /data 外时一并入包
# (external-files/ 与 external/secret-master.key), 设了却读不到
# 就失败中止, 不静默漏备。符号链接一律解引用归档目标内容
# (主密钥/shared-files 链接到 /data 外也入包), 断链/环/特殊
# 文件 fail-closed 中止, 包内不许有链接条目 (F4)。用 env 主
# 密钥时密钥不在包里, 须另行
# 保管宿主机 env。任一步失败/产物校验不过 -> 中止, 旧容器未动。
backup_data() {
  if [ "${HUB_UPDATE_SKIP_BACKUP:-0}" = 1 ]; then
    echo "hub_update: 警告: HUB_UPDATE_SKIP_BACKUP=1, 跳过 /data 备份" >&2
    return 0
  fi
  if [ "$DRY_RUN" = 1 ]; then
    echo "+ docker compose exec -T api python3 - (tar /data) > $BACKUP_DIR/hub-data-$TIMESTAMP.tar.gz"
    return 0
  fi
  if [ -z "${CID:-}" ]; then
    echo "hub_update: 没有运行中的 api 容器, 无法备份 /data, 中止升级 (首次部署/确认无数据时设 HUB_UPDATE_SKIP_BACKUP=1)" >&2
    return 1
  fi
  if ! ensure_backup_dir; then
    return 1
  fi
  local final="$BACKUP_DIR/hub-data-$TIMESTAMP.tar.gz"
  local tmp="$BACKUP_DIR/.hub-data-$TIMESTAMP.tar.gz.tmp.$$"
  echo "hub_update: 备份 /data -> $final"
  if ! ( umask 077; "${COMPOSE[@]}" exec -T api python3 - > "$tmp" <<'PYEOF'
# hub-backup: stream a tar.gz of the Hub data dir to stdout.
# DB goes through the sqlite backup API (consistent under WAL);
# everything else in the data dir (master key, shared-files) is
# archived as-is. Warnings to stderr only; stdout is the archive.
import os
import shutil
import sqlite3
import sys
import tarfile
from pathlib import Path

sys.path.insert(0, "/srv")
from app import config

db_path = Path(config.DATABASE_PATH)
data_dir = db_path.parent
if not db_path.is_file():
    print(f"hub-backup: database not found: {db_path}", file=sys.stderr)
    sys.exit(1)

tmp_dir = data_dir / ".hub-backup-tmp"
shutil.rmtree(tmp_dir, ignore_errors=True)
tmp_dir.mkdir(mode=0o700)
try:
    snap = tmp_dir / db_path.name
    src = sqlite3.connect(str(db_path), timeout=30)
    src.execute("PRAGMA busy_timeout=30000")
    dst = sqlite3.connect(str(snap))
    with dst:
        src.backup(dst)
    dst.close()
    src.close()
    chk = sqlite3.connect(f"file:{snap}?mode=ro", uri=True)
    verdict = chk.execute("PRAGMA quick_check(1)").fetchone()[0]
    chk.close()
    if verdict != "ok":
        print(f"hub-backup: snapshot quick_check={verdict}", file=sys.stderr)
        sys.exit(1)

    exclude = {db_path.name, db_path.name + "-wal",
               db_path.name + "-shm", db_path.name + "-journal",
               tmp_dir.name}

    def outside(path):
        try:
            return not Path(path).resolve().is_relative_to(
                data_dir.resolve())
        except (OSError, RuntimeError):
            return True

    def add_dereferenced(tar, root, root_arcname):
        # F4: tarfile defaults to storing symlink entries only, so a
        # master key / shared-files / FILES_DIR symlinked outside
        # /data would back up as a dangling link and the content
        # would be silently missing on restore. Archive the target
        # content under the logical arcname instead. Broken links,
        # directory cycles and special files fail closed: a backup
        # that cannot contain the content must abort the upgrade.
        # Iterative (M5): a legitimately deep tree must not die on
        # RecursionError. Ancestry stack per pending entry keeps
        # cycle detection exact without recursion.
        pending = [(Path(root), root_arcname, ())]
        while pending:
            path, arcname, stack = pending.pop()
            if not path.exists():
                print(f"hub-backup: {path} is a broken symlink or "
                      "missing; refusing incomplete backup",
                      file=sys.stderr)
                sys.exit(1)
            real = path.resolve()
            if real.is_dir():
                if real in stack:
                    print(f"hub-backup: symlink cycle at {path} -> "
                          f"{real}; refusing incomplete backup",
                          file=sys.stderr)
                    sys.exit(1)
                tar.add(real, arcname=arcname, recursive=False)
                for entry in reversed(sorted(real.iterdir())):
                    pending.append(
                        (entry, f"{arcname}/{entry.name}",
                         stack + (real,)))
            elif real.is_file():
                # M3: tarfile turns a second hard link to an inode
                # it already archived into an LNKTYPE entry, which
                # the host-side check then rejects and blocks the
                # upgrade. Forget seen inodes so every file is a
                # plain regular-file copy with its bytes in the archive.
                tar.inodes.clear()
                tar.add(real, arcname=arcname, recursive=False)
            else:
                print(f"hub-backup: {path} is not a regular file or "
                      "directory; refusing incomplete backup",
                      file=sys.stderr)
                sys.exit(1)

    with tarfile.open(fileobj=sys.stdout.buffer, mode="w:gz") as tar:
        tar.add(snap, arcname=f"data/{db_path.name}")
        for child in sorted(data_dir.iterdir()):
            if child.name in exclude:
                continue
            add_dereferenced(tar, child, f"data/{child.name}")
        files_dir = os.environ.get("AI_FLEET_FILES_DIR", "").strip()
        # F5: do NOT expanduser() here. The app (config.FILES_DIR /
        # shared_files.files_root) never expands "~" for FILES_DIR,
        # so "~/files" is a literal relative directory under the
        # container WORKDIR; this snippet runs in that same
        # container and must archive exactly the directory the app
        # uses. Expanding here silently backed up $HOME/files
        # instead. (The master-key file below is the opposite: the
        # app expanduser()s it, so the snippet does too.)
        if files_dir and outside(files_dir):
            fd = Path(files_dir)
            if not fd.is_dir():
                print(f"hub-backup: AI_FLEET_FILES_DIR={files_dir} "
                      "is set but not a directory in the container",
                      file=sys.stderr)
                sys.exit(1)
            print(f"hub-backup: AI_FLEET_FILES_DIR={files_dir} is "
                  "outside the data dir; archiving as external-files/",
                  file=sys.stderr)
            add_dereferenced(tar, fd, "external-files")
        key_file = os.environ.get(
            "AI_FLEET_SECRET_MASTER_KEY_FILE", "").strip()
        if key_file:
            # M1: match the app, which expanduser()s this path.
            key_file = str(Path(key_file).expanduser())
        if key_file and outside(key_file):
            kf = Path(key_file)
            if not kf.is_file():
                print("hub-backup: AI_FLEET_SECRET_MASTER_KEY_FILE "
                      "is set but not a file in the container",
                      file=sys.stderr)
                sys.exit(1)
            print("hub-backup: master key file is outside the data "
                  "dir; archiving as external/secret-master.key",
                  file=sys.stderr)
            add_dereferenced(tar, kf, "external/secret-master.key")
finally:
    shutil.rmtree(tmp_dir, ignore_errors=True)
PYEOF
  ); then
    rm -f "$tmp"
    echo "hub_update: /data 备份失败, 中止升级, 旧容器未动" >&2
    return 1
  fi
  # 产物校验: 非空不够, 必须真能打开且含 DB 快照。
  if ! python3 - "$tmp" <<'PYEOF'
import sys
import tarfile

path = sys.argv[1]
try:
    with tarfile.open(path, "r:gz") as tar:
        members = tar.getmembers()
except Exception as exc:
    print(f"hub_update: 备份包打不开: {exc}", file=sys.stderr)
    sys.exit(1)
by_name = {m.name.rstrip("/"): m for m in members}
db_member = by_name.get("data/fleet.db")
if db_member is None or not db_member.isfile() or db_member.size <= 0:
    print("hub_update: 备份包缺非空普通文件 data/fleet.db, "
          f"内容: {sorted(by_name)}", file=sys.stderr)
    sys.exit(1)
# F4/M4: member whitelist. Only regular files and directories
# under the three fixed prefixes may survive into the archive:
# a link member means its target content is not in the backup,
# and FIFO/device members or absolute/".." names can only come
# from a raced or hand-made archive, never from the snippet.
bad = []
for m in members:
    name = m.name.rstrip("/")
    parts = name.split("/") if name else []
    if (not parts or "" in parts or ".." in parts
            or parts[0] not in ("data", "external", "external-files")
            or not (m.isfile() or m.isdir())):
        bad.append(m.name)
if bad:
    print(f"hub_update: 备份包含非法条目 (链接/特殊文件/越界路径, "
          f"目标内容不在包里): {bad}", file=sys.stderr)
    sys.exit(1)
for key_name in ("data/secret-master.key",
                 "external/secret-master.key"):
    key_member = by_name.get(key_name)
    if key_member is not None and (
            not key_member.isfile() or key_member.size <= 0):
        print(f"hub_update: 备份包 {key_name} 不是非空普通文件",
              file=sys.stderr)
        sys.exit(1)
PYEOF
  then
    rm -f "$tmp"
    echo "hub_update: /data 备份校验失败, 中止升级, 旧容器未动" >&2
    return 1
  fi
  if ! chmod 600 "$tmp"; then
    rm -f "$tmp"
    echo "hub_update: /data 备份 chmod 600 失败, 中止升级, 旧容器未动" >&2
    return 1
  fi
  if ! mv "$tmp" "$final"; then
    rm -f "$tmp"
    echo "hub_update: /data 备份落盘失败 (mv), 中止升级, 旧容器未动" >&2
    return 1
  fi
  if [ ! -s "$final" ]; then
    rm -f "$final"
    echo "hub_update: /data 备份落盘后为空/缺失, 中止升级, 旧容器未动" >&2
    return 1
  fi
  if command -v sha256sum >/dev/null 2>&1; then
    local sha_tmp="$BACKUP_DIR/.$(basename "$final").sha256.tmp.$$"
    if ! ( umask 077; cd "$BACKUP_DIR" && sha256sum "$(basename "$final")" > "$sha_tmp" ) \
        || ! chmod 600 "$sha_tmp" \
        || ! mv "$sha_tmp" "$final.sha256"; then
      rm -f "$sha_tmp" "$final" "$final.sha256"
      echo "hub_update: /data 备份 sha256 写入失败, 中止升级, 旧容器未动" >&2
      return 1
    fi
  fi
  echo "hub_update: 备份完成 $final ($(wc -c < "$final") bytes)"
  return 0
}

# F1 门禁: /health 只证明进程活着, 不查 DB。这里补三项抽查:
# (a) DB 可读: quick_check + 关键表在 + 计数 (只报数, 不因
#     agents=0 判失败, 首次部署合法);
# (b) 密钥库解密抽查: 有 secrets 行就取一行走现有 vault 代码
#     解密 (结果丢弃, 明文/密钥永不打印), 无行则验证主密钥
#     可加载且加解密往返;
# (c) 鉴权抽查: 无 key 请求 /agents 必须 401/403; 设了
#     HUB_GATE_API_KEY 时带 key 必须 200。
# exec 抽查重试几次再判失败, 避免 schema 初始化未完误报回滚。
gate_checks() {
  local gate_ok=0 i
  for i in 1 2 3 4 5; do
    if "${COMPOSE[@]}" exec -T api python3 - <<'PYEOF'
# hub-gate: DB readable + vault decrypt sample. Prints counts only;
# secret plaintext and key material are never printed.
import os
import sqlite3
import sys

sys.path.insert(0, "/srv")
from app import config

conn = sqlite3.connect(config.DATABASE_PATH, timeout=10)
conn.execute("PRAGMA busy_timeout=10000")
conn.execute("PRAGMA query_only=ON")
verdict = conn.execute("PRAGMA quick_check(1)").fetchone()[0]
if verdict != "ok":
    print(f"hub-gate: db quick_check={verdict}", file=sys.stderr)
    sys.exit(1)
tables = {r[0] for r in conn.execute(
    "SELECT name FROM sqlite_master WHERE type='table'")}
missing = {"agents", "secrets"} - tables
if missing:
    print(f"hub-gate: missing tables {sorted(missing)} "
          "(empty volume? wrong project name?)", file=sys.stderr)
    sys.exit(1)
agents = conn.execute("SELECT COUNT(*) FROM agents").fetchone()[0]
secrets_n = conn.execute("SELECT COUNT(*) FROM secrets").fetchone()[0]
row = conn.execute(
    "SELECT tenant_id, name FROM secrets ORDER BY created_at LIMIT 1"
).fetchone()
conn.close()

from app import secret_vault

if row:
    # Decrypts one stored secret via the vault (current + old keys);
    # the redacted result is discarded, nothing is printed.
    secret_vault.get_detail(row[0], row[1])
    print(f"hub-gate: db=ok agents={agents} "
          f"vault=decrypt-ok secrets={secrets_n}")
else:
    key = secret_vault.current_master_key()
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    nonce = os.urandom(12)
    cipher = AESGCM(key).encrypt(nonce, b"hub-gate", None)
    assert AESGCM(key).decrypt(nonce, cipher, None) == b"hub-gate"
    print(f"hub-gate: db=ok agents={agents} vault=key-ok secrets=0")
PYEOF
    then
      gate_ok=1; break
    fi
    echo "hub_update: 门禁 DB/密钥库抽查第 $i 次未过, 重试" >&2
    sleep 2
  done
  if [ "$gate_ok" != 1 ]; then
    echo "hub_update: 门禁 DB/密钥库抽查失败" >&2
    return 1
  fi

  local base="${HEALTH_URL%/health}"
  if [ "$base" = "$HEALTH_URL" ]; then
    echo "hub_update: 警告: HUB_HEALTH_URL 不以 /health 结尾, 跳过鉴权抽查" >&2
    return 0
  fi
  local code
  code="$(curl -sS -m 5 -o /dev/null -w '%{http_code}' "$base/agents" 2>/dev/null || echo 000)"
  case "$code" in
    401|403) echo "hub_update: 门禁鉴权抽查 OK (无 key -> $code)" ;;
    *)
      echo "hub_update: 门禁鉴权抽查失败: 无 key 请求 /agents 返回 $code (应 401/403)" >&2
      return 1
      ;;
  esac
  if [ -n "${HUB_GATE_API_KEY:-}" ]; then
    # key 走 curl 配置 stdin, 不进 argv (ps 可见), 不打印。
    code="$(printf 'header = "X-API-Key: %s"\n' "$HUB_GATE_API_KEY" \
      | curl -sS -m 5 -K - -o /dev/null -w '%{http_code}' "$base/agents" 2>/dev/null || echo 000)"
    if [ "$code" != 200 ]; then
      echo "hub_update: 门禁鉴权抽查失败: 带 HUB_GATE_API_KEY 请求 /agents 返回 $code (应 200; key 本身写错也会这样)" >&2
      return 1
    fi
    echo "hub_update: 门禁鉴权抽查 OK (带 key -> 200)"
  fi
  return 0
}

# 更新前记下旧镜像 id 和镜像名, 回滚用。镜像名从运行容器 inspect
# 取, 不靠 compose config 插值 (插值失败时回滚会静默失效)。
OLD_IMAGE=""
IMAGE_NAME=""
CID=""
if [ "$DRY_RUN" = 0 ]; then
  CID="$("${COMPOSE[@]}" ps -q api 2>/dev/null || true)"
  if [ -n "$CID" ]; then
    OLD_IMAGE="$(docker inspect -f '{{.Image}}' "$CID" 2>/dev/null || true)"
    IMAGE_NAME="$(docker inspect -f '{{.Config.Image}}' "$CID" 2>/dev/null || true)"
  fi
fi
echo "hub_update: repo=$REPO old_image=${OLD_IMAGE:-none} image_name=${IMAGE_NAME:-none}"

# 回滚: 任一步失败都响亮打印, 不静默跳过。返回非零表示回滚未完成。
# 只回镜像不回数据; 数据恢复走升级前备份 (DEPLOY.md)。
rollback() {
  if [ -z "$OLD_IMAGE" ] || [ -z "$IMAGE_NAME" ]; then
    echo "hub_update: 无法回滚: 更新前没取到旧镜像 (old_image=${OLD_IMAGE:-空} image_name=${IMAGE_NAME:-空}), Hub 可能处于 down 状态, 需人工处理" >&2
    return 1
  fi
  echo "hub_update: 回滚到旧镜像 $OLD_IMAGE (tag $IMAGE_NAME)" >&2
  # 回滚 up 前清空注入: 旧镜像 /health 报 unknown, 不冒充新版。
  export OCTOPUS_COMMIT=""
  EXPECTED_COMMIT=""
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
  echo "hub_update: 回滚完成, 已恢复旧镜像 (数据未回滚, 如需恢复用升级前备份)" >&2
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
# F3: 先备份本地 diff, 再丢弃本地 compose 改动 (部署机自己的
# sed 绑 127.0.0.1), pull 后由下面一条 sed 重打, 避免冲突被吞。
# pull 失败时立刻重打 sed 恢复本地绑定, 不留 8000 对外暴露。
if ! backup_local_diff; then
  exit 1
fi
run git checkout -- fleet-kit/docker-compose.yml
if ! run git pull --ff-only; then
  echo "hub_update: git pull 失败, 恢复本地 compose 绑定后退出, 旧容器未动" >&2
  cd fleet-kit
  apply_loopback_sed || true
  exit 1
fi
cd fleet-kit
apply_loopback_sed

# pull 后、build/up 前注入部署 HEAD 供 /health commit 证明。
if ! inject_commit; then
  exit 1
fi

# 先 build: 这一步旧容器还在服务, 全队无感。build 失败旧容器安全。
run "${COMPOSE[@]}" build api
# F1: build 成功后、up 之前备份 /data。备份失败中止, 旧容器未动。
if ! backup_data; then
  exit 1
fi
# 再 up -d: 只重建 api 容器, 断连窗口 = 容器重启的几秒。
# up 失败 (recreate 中途旧容器已停/已删) 与门禁失败走同一回滚。
if ! run "${COMPOSE[@]}" up -d api; then
  echo "hub_update: up -d api 失败, 执行回滚" >&2
  rollback || true
  exit 1
fi

if [ "$DRY_RUN" = 1 ]; then
  echo "+ curl $HEALTH_URL (health 门禁, 含 commit 与部署 HEAD 核对)"
  echo "+ docker compose exec -T api python3 - (门禁: DB 可读 + 密钥库解密抽查)"
  echo "+ curl ${HEALTH_URL%/health}/agents (门禁: 鉴权抽查, 无 key 应 401/403)"
  echo "hub_update: dry-run 结束, 未执行任何变更"; exit 0
fi

if ! wait_healthy 30 "$EXPECTED_COMMIT"; then
  echo "hub_update: 健康门禁未过, 执行回滚" >&2
  rollback || true
  exit 1
fi
if ! gate_checks; then
  echo "hub_update: 强门禁未过 (DB/密钥库/鉴权), 执行回滚" >&2
  rollback || true
  exit 1
fi

echo "hub_update: 更新完成, $(git -C "$REPO" rev-parse --short HEAD)"
exit 0
