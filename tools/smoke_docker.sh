#!/bin/sh
# Exercise the image entrypoint, health check, verifier and CLI without external networking.
set -eu
cd "$(dirname "$0")/.."
image=${1:-trace:local}
container=$(docker run -d --pull=never --network=none --read-only -e PORT=8181 "$image")
trap 'docker rm -f "$container" >/dev/null' EXIT
trap 'exit 1' HUP INT TERM

# Docker's first health probe may take a full interval on older engines.
for attempt in $(seq 1 45); do
    status=$(docker inspect --format '{{if .State.Running}}{{.State.Health.Status}}{{else}}stopped{{end}}' "$container")
    [ "$status" = healthy ] && break
    [ "$status" = stopped ] && break
    sleep 1
done
if [ "$status" != healthy ]; then
    docker logs "$container" >&2
    exit 1
fi

verify() {
    docker exec -i "$container" python -c '
import http.client, json, os, sys
if os.getuid() == 0:
    sys.exit("Service must run as a non-root user")
conn = http.client.HTTPConnection("127.0.0.1", 8181, timeout=5)
conn.request("POST", "/verify", sys.stdin.buffer.read(), {"Content-Type": "application/json"})
response = conn.getresponse()
if response.status != 200 or json.load(response)["pass"] is not json.loads(sys.argv[1]):
    sys.exit("Unexpected verification result")
' "$2" < "$1"
}

verify examples/nominal.json true
verify examples/cross_tenant_read.json false
docker exec "$container" traceproof benchmark --per-kind 1 >/dev/null
echo "Docker smoke test passed"
