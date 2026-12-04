#!/usr/bin/env bash
# Smoke-test the Docker image: the upload UI and the interactive HTML report.
#
#   docker build -t esxtop-analyzer:dev .
#   scripts/docker_smoke.sh esxtop-analyzer:dev tests/fixtures/standard_us.csv
#
# CSV needs VMDK or physical disk counters. The image must exist locally; it is
# never pulled. Needs docker and curl. Docker picks the host ports, on 127.0.0.1
# only. Exits non-zero, with the container logs on stderr, when a check fails.
# Runs on macOS bash 3.2.
set -euo pipefail

START_LIMIT=60   # seconds for a container to answer /health, or to finish `html`
STOP_TIMEOUT=10  # seconds before `docker stop` kills the container
STOP_LIMIT=5     # seconds in which the report server has to stop

if [[ $# -ne 2 ]]; then
  echo "Usage: $0 IMAGE CSV" >&2
  exit 2
fi
image=$1
csv=$2
if [[ ! -f "$csv" || ! -r "$csv" ]]; then
  echo "Error: cannot read the capture '$csv'" >&2
  exit 2
fi

work=$(mktemp -d "${TMPDIR:-/tmp}/esxtop-smoke.XXXXXX")
# Cleanup finds the containers by this label, so it also removes one that was
# created but failed to start, or whose id was never read.
label="esxtop-smoke=$(basename "$work")"

cleanup() {
  local status=$? id
  trap - EXIT
  for id in $(docker ps -aq --filter "label=$label"); do
    if [[ $status -ne 0 ]]; then
      echo "--- logs of $(docker inspect -f '{{.Config.Cmd}}' "$id" || true)" >&2
      docker logs "$id" >&2 || true
    fi
    docker rm -f -v "$id" >/dev/null || true
  done
  rm -rf "$work"
  exit "$status"
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

fail() {
  echo "FAIL: $*" >&2
  exit 1
}

start() { # [docker options] IMAGE [command]; prints the container id
  docker run -d --pull=never --label "$label" "$@"
}

state() { # CONTAINER FIELD
  docker inspect -f "{{.State.$2}}" "$1"
}

get() { # URL; the body goes to $work/body, the status code to stdout
  curl -sS --noproxy '*' --max-time 10 -o "$work/body" -w '%{http_code}' "$1"
}

expect_body() { # WHAT TEXT
  grep -qF -- "$2" "$work/body" || fail "$1 does not contain: $2"
}

expect_page() { # URL TEXT
  local code
  code=$(get "$1") || fail "GET $1 failed"
  [[ $code == 200 ]] || fail "GET $1 answered $code, expected 200"
  expect_body "GET $1" "$2"
}

wait_healthy() { # CONTAINER; sets $url
  local address health deadline=$((SECONDS + START_LIMIT))
  address=$(docker port "$1" 5000/tcp) || fail "the container did not stay up"
  url="http://$address"
  until [[ $(get "$url/health" 2>/dev/null) == 200 ]]; do
    [[ $(state "$1" Running) == true ]] \
      || fail "the container exited with code $(state "$1" ExitCode)"
    [[ $SECONDS -lt $deadline ]] || fail "no answer on /health within ${START_LIMIT} s"
    sleep 0.5
  done
  health=$(tr -d ' \n' <"$work/body")  # the two servers format the JSON differently
  [[ $health == '{"status":"healthy"}' ]] || fail "unexpected answer on /health: $health"
}

# The container runs as uid 10001. This copy is readable for it whatever the
# mode of the original; mktemp keeps other users of this machine out.
cp "$csv" "$work/capture.csv"
chmod 644 "$work/capture.csv"
mount=(-v "$work/capture.csv:/data/capture.csv:ro")
publish=(-p 127.0.0.1::5000)
report_block='<script id="report-data" type="application/json">{'

echo "== esxtop-viz html writes the report"
id=$(start "${mount[@]}" "$image" esxtop-viz html /data/capture.csv /tmp/report)
deadline=$((SECONDS + START_LIMIT))
while [[ $(state "$id" Running) == true ]]; do
  [[ $SECONDS -lt $deadline ]] || fail "esxtop-viz html did not finish within ${START_LIMIT} s"
  sleep 0.5
done
code=$(state "$id" ExitCode)
[[ $code == 0 ]] || fail "esxtop-viz html exited with code $code"
docker cp "$id:/tmp/report/report.html" "$work/body" >/dev/null || fail "there is no report.html"
expect_body report.html "$report_block"

echo "== esxtop-viz serve serves the report, and nothing else"
id=$(start "${mount[@]}" "${publish[@]}" "$image" \
  esxtop-viz serve /data/capture.csv /tmp/report --host 0.0.0.0 --port 5000)
wait_healthy "$id"
expect_page "$url/" "$report_block"
code=$(get "$url/data/capture.csv") || fail "GET /data/capture.csv failed"
[[ $code == 404 ]] || fail "GET /data/capture.csv answered $code, expected 404"

echo "== docker stop ends esxtop-viz serve cleanly"
began=$SECONDS
docker stop -t "$STOP_TIMEOUT" "$id" >/dev/null
took=$((SECONDS - began))
code=$(state "$id" ExitCode)  # 137 when docker had to kill it
[[ $code == 0 ]] || fail "esxtop-viz serve exited with code $code after docker stop"
[[ $took -le $STOP_LIMIT ]] || fail "docker stop took $took s, expected at most $STOP_LIMIT s"

echo "== the default command serves the upload UI"
id=$(start "${publish[@]}" "$image")
wait_healthy "$id"
expect_page "$url/" 'id="fileInput"'

echo "OK: all checks passed for $image"
