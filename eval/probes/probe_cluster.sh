#!/usr/bin/env bash
# 现场依赖基线探针：在控制面（126）执行，只读，不打印密钥。
# 用法：NAMESPACE=agent-platform bash eval/probes/probe_cluster.sh

set -uo pipefail
NS="${NAMESPACE:-agent-platform}"

if ! command -v kubectl >/dev/null 2>&1; then
  echo "FAIL: kubectl 不可用；请在控制面 126 执行"
  exit 2
fi

echo "=== pods [$NS] ==="
kubectl -n "$NS" get pods -o custom-columns=NAME:.metadata.name,READY:.status.containerStatuses[0].ready,STATUS:.status.phase,RESTART:.status.containerStatuses[0].restartCount,NODE:.spec.nodeName

echo "=== knowledge-service-web endpointslice ==="
kubectl -n "$NS" get endpointslice -l kubernetes.io/service-name=knowledge-service-web \
  -o jsonpath='{range .items[*].endpoints[*]}{.addresses[0]}{"\tready="}{.conditions.ready}{"\tserving="}{.conditions.serving}{"\n"}{end}'

echo "=== evaluation deployment ==="
kubectl -n "$NS" get deploy agent-platform \
  -o custom-columns=NAME:.metadata.name,READY:.status.readyReplicas,DESIRED:.spec.replicas,IMAGE:.spec.template.spec.containers[0].image

echo "=== skill_live host (optional) ==="
TARGET="${SKILL_LIVE_HOST:-192.168.100.9}"
PORT="${SKILL_LIVE_PORT:-80}"
if timeout 5 bash -c "cat < /dev/null > /dev/tcp/$TARGET/$PORT" 2>/dev/null; then
  echo "SKILL_LIVE_REACHABLE $TARGET:$PORT"
else
  echo "SKILL_LIVE_UNREACHABLE $TARGET:$PORT (相关 live 测试应保持失败，不改测试)"
fi
