#!/usr/bin/env bash
# distribute_registry_fast.sh — 并行版本地 registry 分发。
#
# 与 deploy/k8s/scripts/distribute_registry.sh 的区别：
#   1. 本机 CRI 已有同 digest 镜像时跳过 docker save | ctr import（省 ~2min）；
#   2. 每节点只开一次 SSH，完成 pull / tag / pin / verify（原来 4 次 SSH）；
#   3. 节点并行拉取，默认并发 3；
#   4. WORKERS 可只传可调度节点，避免给 control-plane 等不会跑 Pod 的节点拉镜像。
#
# 用法：
#   REGISTRY=<registry-host>:5000 WORKERS="<node-a> <node-b>" \
#     IMAGES="agent-platform:dev" bash scripts/deploy-recipe/distribute_registry_fast.sh
set -euo pipefail

IMAGES="${IMAGE:-${IMAGES:-agent-platform:dev}}"
WORKERS="${WORKERS:-$*}"
[ -n "$WORKERS" ] || { echo "FAIL: WORKERS 必填（或把节点作为参数传入）" >&2; exit 2; }
WORKER_USER="${WORKER_USER:-root}"
CTR_SOCK="${CTR_SOCK:-/run/containerd-k8s/containerd.sock}"
REGISTRY="${REGISTRY:?REGISTRY 必填，形如 <registry-host>:5000}"
PARALLEL="${PARALLEL:-3}"

echo "=== registry 自检 ==="
CODE="$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "http://${REGISTRY}/v2/" || echo 000)"
if [ "$CODE" != "200" ]; then
  echo "FAIL: registry ${REGISTRY}/v2/ 不可达（HTTP=$CODE）"
  exit 1
fi
echo "registry=${REGISTRY} OK；workers=${WORKERS}；并行=${PARALLEL}"

FAIL=0
for IMAGE in $IMAGES; do
  NAME="${IMAGE%:*}"
  TAG="${IMAGE##*:}"
  REMOTE="${REGISTRY}/${NAME}:${TAG}"
  LOCAL="docker.io/library/${NAME}:${TAG}"
  echo "### distribute_fast $IMAGE -> ${REMOTE}"

  DOCKER_ID="$(docker inspect -f '{{.Id}}' "$IMAGE" | sed 's/^sha256://' | cut -c1-12)"
  CRI_ID="$(sudo crictl --runtime-endpoint "unix://$CTR_SOCK" images \
    | awk -v want="$LOCAL" -v tag="$TAG" '$1 == want && $2 == tag {print substr($3,1,12); exit}')"

  if [ -n "$CRI_ID" ] && [ "$CRI_ID" = "$DOCKER_ID" ]; then
    echo "-- skip local import: CRI already has $CRI_ID"
  else
    echo "-- import into CRI ($DOCKER_ID; old=${CRI_ID:-none}) --"
    docker save "$IMAGE" | sudo ctr --address "$CTR_SOCK" -n k8s.io images import - >/dev/null 2>&1 \
      || { echo "FAIL: 本机 import"; FAIL=1; continue; }
  fi

  echo "-- push to registry --"
  sudo ctr --address "$CTR_SOCK" -n k8s.io images push --plain-http "$REMOTE" "$LOCAL" 2>&1 | tail -2 \
    || { echo "FAIL: push"; FAIL=1; continue; }

  LOG_DIR="$(mktemp -d)"
  PIDS=()
  HOSTS=()
  for host in $WORKERS; do
    HOSTS+=("$host")
    log="$LOG_DIR/${host//./_}.log"
    (
      ssh "$WORKER_USER@$host" bash -s <<REMOTE >"$log" 2>&1
set -euo pipefail
CTR_SOCK="${CTR_SOCK}"
sudo ctr --address "$CTR_SOCK" -n k8s.io images pull --plain-http "$REMOTE"
sudo ctr --address "$CTR_SOCK" -n k8s.io images tag "$REMOTE" "$LOCAL"
sudo ctr --address "$CTR_SOCK" -n k8s.io images label "$LOCAL" io.cri-containerd.pinned=pinned >/dev/null
sudo crictl --runtime-endpoint "unix://$CTR_SOCK" images | grep -E '${NAME}[[:space:]]+${TAG}'
REMOTE
    ) &
    PIDS+=("$!")

    while [ "$(jobs -rp | wc -l)" -ge "$PARALLEL" ]; do
      sleep 1
    done
  done

  for i in "${!PIDS[@]}"; do
    host="${HOSTS[$i]}"
    log="$LOG_DIR/${host//./_}.log"
    if wait "${PIDS[$i]}"; then
      echo "OK: $host"
    else
      echo "FAIL: $host"
      tail -20 "$log" || true
      FAIL=1
    fi
  done
  rm -rf "$LOG_DIR"
  echo "OK: distribute_fast done for $IMAGE"
done

[ "$FAIL" -eq 0 ] || { echo "RESULT: 存在不达标环节"; exit 1; }
echo "OK: distribute_fast 全部通过"
