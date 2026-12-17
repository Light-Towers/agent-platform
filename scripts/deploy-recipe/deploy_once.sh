#!/usr/bin/env bash
# deploy_once.sh — 单次生产发布入口（preflight → build → distribute → rollout → verify）
#
# 用法（在 241 构建机执行）：
#   bash scripts/deploy-recipe/deploy_once.sh <REV> --preflight-only
#   MODE=full APPLY=1 bash scripts/deploy-recipe/deploy_once.sh <REV>
#   MODE=incremental BASE_IMAGE=agent-platform:<old-rev> BASE_REV=<old-rev> \
#     DELTA_DIR=/tmp/ap-delta APPLY=1 bash scripts/deploy-recipe/deploy_once.sh <REV>
#
# 设计目标：把"构建慢、分发慢、看不到进度、重复进程、基础镜像污染"全部收口到一处。
# - flock：同一构建机只允许一个发布流程；
# - preflight：git rev / 磁盘 / python 基础镜像干净 / registry / kubectl / 重复进程；
# - full：调用 deploy/k8s/scripts/build.sh；
# - incremental：从 BASE_IMAGE 打增量层，DELTA_DIR 必须含 Dockerfile.delta；
# - distribute：复用 distribute_registry_fast.sh（同 digest 跳过 import + 节点并行）；
# - rollout：只在 APPLY=1 时执行，默认 dry-run；
# - verify：GIT_REV / Pod Ready / health / ui / openapi。
set -euo pipefail

REV="${1:?用法: deploy_once.sh <REV> [--preflight-only]}"
PREFLIGHT_ONLY=false
[ "${2:-}" = "--preflight-only" ] && PREFLIGHT_ONLY=true

SRC_DIR="${SRC_DIR:-/opt/agent-platform}"
IMAGE="${IMAGE:-agent-platform:dev}"
MODE="${MODE:-full}"
APPLY="${APPLY:-0}"
# 基建坐标必须由部署环境显式注入；公开镜像不携带任何内网默认值。
REGISTRY="${REGISTRY:?REGISTRY 必填，形如 <registry-host>:5000}"
KUBECTL_HOST="${KUBECTL_HOST:?KUBECTL_HOST 必填}"
WORKERS="${WORKERS:?WORKERS 必填，空格分隔的可调度节点}"
PARALLEL="${PARALLEL:-2}"
MIN_FREE_KB="${MIN_FREE_KB:-15728640}"
MAX_BASE_SIZE="${MAX_BASE_SIZE:-314572800}"
BUILD_SCRIPT="${BUILD_SCRIPT:-deploy/k8s/scripts/build.sh}"
DIST_SCRIPT="${DIST_SCRIPT:-scripts/deploy-recipe/distribute_registry_fast.sh}"
LOCK_FILE="${LOCK_FILE:-/tmp/agent-platform-deploy.lock}"
START_TS=$(date +%s)

log() { printf '[deploy_once] %s\n' "$*"; }
die() { printf '[deploy_once] FAIL: %s\n' "$*" >&2; exit 1; }
elapsed() {
  local now
  now=$(date +%s)
  printf '%ss' "$((now - START_TS))"
}

exec 9>"$LOCK_FILE"
flock -n 9 || die "已有部署流程持有 $LOCK_FILE（拒绝并发构建/分发）"

log "start rev=$REV mode=$MODE apply=$APPLY elapsed=$(elapsed)"

# ---------- preflight ----------
cd "$SRC_DIR"
ACTUAL_REV=$(git rev-parse HEAD)
[ "$ACTUAL_REV" = "$REV" ] || die "checkout=$ACTUAL_REV != expected=$REV"

FREE_KB=$(df --output=avail "$SRC_DIR" | tail -1 | tr -d ' ')
[ "$FREE_KB" -ge "$MIN_FREE_KB" ] || die "磁盘可用 $((FREE_KB/1024/1024))GiB < 门限 $((MIN_FREE_KB/1024/1024))GiB"

BASE_USER=$(docker image inspect python:3.11-slim --format '{{json .Config.User}}' | tr -d '"')
BASE_SIZE=$(docker image inspect python:3.11-slim --format '{{.Size}}')
if [ -n "$BASE_USER" ] && [ "$BASE_USER" != "root" ]; then
  die "python:3.11-slim 被污染：User=$BASE_USER（必须 root）"
fi
if [ "$BASE_SIZE" -gt "$MAX_BASE_SIZE" ]; then
  die "python:3.11-slim 体积=${BASE_SIZE}B > ${MAX_BASE_SIZE}B（疑似业务镜像）"
fi

ACTIVE=$(ps -eo cmd | grep -E 'docker build --network=host|distribute_registry_fast.sh' | grep -v grep || true)
[ -z "$ACTIVE" ] || die "已有构建/分发进程：$ACTIVE"

CODE=$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "http://${REGISTRY}/v2/" || echo 000)
[ "$CODE" = "200" ] || die "registry 不可达：${REGISTRY}/v2/ HTTP=$CODE"

ssh -o BatchMode=yes -o ConnectTimeout=10 "root@${KUBECTL_HOST}" \
  "kubectl version --request-timeout=5s >/dev/null 2>&1" \
  || die "kubectl host ${KUBECTL_HOST} 不可达"

log "preflight OK: rev=$REV disk=$((FREE_KB/1024/1024))GiB base_user=${BASE_USER:-root} base_size=${BASE_SIZE}B elapsed=$(elapsed)"
if [ "$PREFLIGHT_ONLY" = "true" ]; then
  log "preflight-only done elapsed=$(elapsed)"
  exit 0
fi

# ---------- build ----------
case "$MODE" in
  full)
    log "build full: $IMAGE <- $BUILD_SCRIPT elapsed=$(elapsed)"
    IMAGES="$IMAGE" bash "$BUILD_SCRIPT" "$REV"
    ;;
  incremental)
    BASE_IMAGE="${BASE_IMAGE:?incremental 模式必须给 BASE_IMAGE}"
    BASE_REV="${BASE_REV:?incremental 模式必须给 BASE_REV}"
    DELTA_DIR="${DELTA_DIR:?incremental 模式必须给 DELTA_DIR}"
    [ -f "$DELTA_DIR/Dockerfile.delta" ] || die "缺 $DELTA_DIR/Dockerfile.delta"
    EMBEDDED_BASE=$(docker run --rm "$BASE_IMAGE" cat /srv/agent-platform/GIT_REV)
    [ "$EMBEDDED_BASE" = "$BASE_REV" ] || die "BASE_IMAGE rev=$EMBEDDED_BASE != BASE_REV=$BASE_REV"
    log "build incremental: $BASE_IMAGE -> $IMAGE elapsed=$(elapsed)"
    # 增量底座自带 ENV GIT_REV=<old-rev>；用独立 BUILD_GIT_REV 避免 ENV 覆盖同名 ARG。
    # 同时传 GIT_REV 保持与旧 Dockerfile.delta 模板兼容。
    docker build --network=host -f "$DELTA_DIR/Dockerfile.delta" \
      --build-arg BUILD_GIT_REV="$REV" \
      --build-arg GIT_REV="$REV" \
      -t "$IMAGE" "$DELTA_DIR"
    ;;
  *)
    die "未知 MODE=$MODE（full|incremental）"
    ;;
esac

EMBEDDED=$(docker run --rm "$IMAGE" cat /srv/agent-platform/GIT_REV)
[ "$EMBEDDED" = "$REV" ] || die "镜像 GIT_REV=$EMBEDDED != $REV"

# 前端 HTML 引用的 hash 资源必须真实存在。Docker COPY 是叠加语义，旧 dist 残留
# 会制造「index.html 是新版、JS 仍是旧版」，浏览器因此白屏/404；发布前硬闸拦住。
log "check web assets elapsed=$(elapsed)"
docker run --rm -i "$IMAGE" python - <<'PY'
import pathlib
import re
import sys

dist = pathlib.Path("/srv/agent-platform/web/dist")
index = dist / "index.html"
if not index.exists():
    print("web dist missing: index.html", file=sys.stderr)
    raise SystemExit(1)
html = index.read_text(encoding="utf-8")
refs = sorted(set(re.findall(r"assets/([^\" ]+)", html)))
missing = [ref for ref in refs if not (dist / "assets" / ref).exists()]
print("web refs:", refs)
print("web missing:", missing)
raise SystemExit(1 if not refs or missing else 0)
PY

log "build OK elapsed=$(elapsed)"

# ---------- distribute ----------
[ -f "$DIST_SCRIPT" ] || die "缺分发脚本 $DIST_SCRIPT"
log "distribute start workers=[$WORKERS] parallel=$PARALLEL elapsed=$(elapsed)"
IMAGE="$IMAGE" REGISTRY="$REGISTRY" WORKERS="$WORKERS" PARALLEL="$PARALLEL" bash "$DIST_SCRIPT"
log "distribute OK elapsed=$(elapsed)"

if [ "$APPLY" != "1" ]; then
  log "dry-run done（未 rollout）elapsed=$(elapsed)"
  exit 0
fi

# ---------- rollout ----------
log "rollout start elapsed=$(elapsed)"
ssh -o BatchMode=yes -o ConnectTimeout=10 "root@${KUBECTL_HOST}" \
  "kubectl -n agent-platform rollout restart deploy/agent-platform && kubectl -n agent-platform rollout status deploy/agent-platform --timeout=300s"
log "rollout OK elapsed=$(elapsed)"

# ---------- verify ----------
# rollout status 返回后容器可能仍在切换；必须等到 Running 且 ready=true 再 exec，
# 否则会偶发 "container not found" 误报（已在 2026-12-13 发布中实测）。
POD=""
REMOTE_REV=""
for _i in $(seq 1 30); do
  PODS=$(ssh -o BatchMode=yes -o ConnectTimeout=10 "root@${KUBECTL_HOST}" \
    "kubectl -n agent-platform get pods -l app=agent-platform --field-selector=status.phase=Running -o jsonpath='{.items[*].metadata.name}'" 2>/dev/null || true)
  for candidate in $PODS; do
    READY=$(ssh -o BatchMode=yes -o ConnectTimeout=10 "root@${KUBECTL_HOST}" \
      "kubectl -n agent-platform get pod $candidate -o jsonpath='{.status.containerStatuses[0].ready}'" 2>/dev/null || true)
    [ "$READY" = "true" ] || continue
    CANDIDATE_REV=$(ssh -o BatchMode=yes -o ConnectTimeout=10 "root@${KUBECTL_HOST}" \
      "kubectl -n agent-platform exec $candidate -- cat /srv/agent-platform/GIT_REV" 2>/dev/null || true)
    if [ "$CANDIDATE_REV" = "$REV" ]; then
      POD="$candidate"
      REMOTE_REV="$CANDIDATE_REV"
      break 2
    fi
  done
  sleep 5
done
[ -n "$POD" ] || die "没有 Running/ready 且 GIT_REV=$REV 的 agent-platform Pod"
cat > /tmp/deploy-once-health.py <<'PY'
import urllib.request

for path in ("/health", "/ui/"):
    print(path, urllib.request.urlopen(f"http://127.0.0.1:8000{path}", timeout=10).status)
PY
ssh -o BatchMode=yes -o ConnectTimeout=10 "root@${KUBECTL_HOST}" \
  "cat > /tmp/deploy-once-health.py" < /tmp/deploy-once-health.py
ssh -o BatchMode=yes -o ConnectTimeout=10 "root@${KUBECTL_HOST}" \
  "kubectl -n agent-platform cp /tmp/deploy-once-health.py $POD:/tmp/deploy-once-health.py && kubectl -n agent-platform exec $POD -- python /tmp/deploy-once-health.py"
log "verify OK elapsed=$(elapsed)"
log "DONE rev=$REV elapsed=$(elapsed)"
