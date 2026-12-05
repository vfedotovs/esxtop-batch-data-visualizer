#!/usr/bin/env bash
# Smoke-test the Docker image: the upload UI, the web upload flow and the
# interactive HTML report.
#
#   docker build -t esxtop-analyzer:dev .
#   scripts/docker_smoke.sh esxtop-analyzer:dev tests/fixtures/standard_us.csv
#
# CSV needs VMDK or physical disk counters. The image must exist locally; it is
# never pulled. Needs docker and curl; the JSON answers are read by python3
# inside the container. Docker picks the host ports, on 127.0.0.1 only. Exits
# non-zero, with the container logs on stderr, when a check fails. Runs on
# macOS bash 3.2.
#
# SMOKE_UPLOAD_REPORT=0 skips the checks of the HTML report of an upload
# (html_report, report_url, /report/...), for images that predate it. The
# upload and the download are checked either way.
set -euo pipefail

START_LIMIT=60    # seconds for a container to answer /health, or to finish `html`
STOP_TIMEOUT=10   # seconds before `docker stop` kills the container
STOP_LIMIT=5      # seconds in which the report server has to stop
UPLOAD_LIMIT=300  # seconds for POST /upload to analyse the capture

if [[ $# -ne 2 ]]; then
  echo "Usage: $0 IMAGE CSV" >&2
  exit 2
fi
upload_report=${SMOKE_UPLOAD_REPORT:-1}
if [[ $upload_report != 0 && $upload_report != 1 ]]; then
  echo "Error: SMOKE_UPLOAD_REPORT must be 0 or 1, not '$upload_report'" >&2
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

get() { # URL; the body goes to $work/body, the headers to $work/headers,
        # the status code to stdout
  curl -sS --noproxy '*' --max-time 10 -D "$work/headers" -o "$work/body" \
    -w '%{http_code}' "$1"
}

upload() { # [curl options]; POSTs the capture to $url/upload, like get
  # The quotes let the path hold a comma or a semicolon.
  curl -sS --noproxy '*' --max-time "$UPLOAD_LIMIT" -D "$work/headers" \
    -o "$work/body" -w '%{http_code}' \
    -F "file=@\"$work/capture.csv\";filename=capture.csv;type=text/csv" \
    "$@" "$url/upload"
}

expect_body() { # WHAT TEXT
  grep -qF -- "$2" "$work/body" || fail "$1 does not contain: $2"
}

expect_header() { # WHAT NAME VALUE; VALUE is a case-insensitive extended regex
  grep -qiE "^$2:.*$3" "$work/headers" || fail "$1 has no '$2' header matching '$3'"
}

json() { # CONTAINER KEY [KEY...]: a value of the JSON object in $work/body,
         # strings bare and anything else as JSON, or <absent>
  docker exec -i "$1" python3 -c '
import json, sys
value = json.load(sys.stdin)
for key in sys.argv[1:]:
    try:
        value = value[int(key) if isinstance(value, list) else key]
    except (LookupError, TypeError, ValueError):
        print("<absent>")
        sys.exit()
print(value if isinstance(value, str) else json.dumps(value))
' "${@:2}" <"$work/body"
}

expect_upload() { # CONTAINER WHAT; checks the answer of POST /upload, sets $output_dir
  local success
  success=$(json "$1" success) \
    || fail "$2 did not answer JSON: $(head -c 500 "$work/body")"
  [[ $success == true ]] || fail "$2 did not succeed: success is $success, errors are $(json "$1" errors)"
  output_dir=$(json "$1" output_dir)
  [[ -n $output_dir && $output_dir != '<absent>' ]] || fail "$2 returned no output_dir"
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

echo "== an upload with html_report=1 is analysed, and its files download"
code=$(upload --form-string analysis_type=both --form-string html_report=1) \
  || fail "POST /upload failed"
[[ $code == 200 ]] || fail "POST /upload answered $code, expected 200: $(head -c 500 "$work/body")"
expect_upload "$id" "POST /upload"
file=$(json "$id" files 0)
[[ $file != '<absent>' ]] || fail "POST /upload listed no files: $(json "$id" files)"
report_url=$(json "$id" report_url)
if [[ $upload_report == 1 ]]; then
  [[ $report_url == "/report/$output_dir" ]] \
    || fail "POST /upload with html_report=1 returned no report_url (got $report_url, expected /report/$output_dir)"
fi
# Percent-encoded, as a name may hold a space; the slashes stay.
path=$(docker exec "$id" python3 -c \
  'import sys, urllib.parse; print(urllib.parse.quote(sys.argv[1]))' "$output_dir/$file") \
  || fail "could not quote the path $output_dir/$file"
code=$(get "$url/download/$path") || fail "GET /download/$path failed"
[[ $code == 200 ]] || fail "GET /download/$path answered $code, expected 200"
expect_header "GET /download/$path" Content-Disposition attachment

if [[ $upload_report == 1 ]]; then
  echo "== the HTML report of the upload is served inline, sandboxed"
  expect_page "$url$report_url" "$report_block"
  expect_header "GET $report_url" Content-Type 'text/html'
  expect_header "GET $report_url" Content-Security-Policy sandbox
  ! grep -qiE '^Content-Disposition:.*attachment' "$work/headers" \
    || fail "GET $report_url is an attachment, expected it inline"
  code=$(get "$url/report/esxtop-smoke-no-such-run") || fail "GET /report/esxtop-smoke-no-such-run failed"
  [[ $code == 404 ]] || fail "GET /report/esxtop-smoke-no-such-run answered $code, expected 404"

  echo "== an upload without html_report has no report"
  code=$(upload --form-string analysis_type=describe) || fail "POST /upload failed"
  [[ $code == 200 ]] || fail "POST /upload answered $code, expected 200: $(head -c 500 "$work/body")"
  expect_upload "$id" "POST /upload without html_report"
  report_url=$(json "$id" report_url)
  [[ $report_url == null ]] \
    || fail "POST /upload without html_report returned report_url $report_url, expected null"
else
  echo "== SKIPPED: the HTML report of an upload (SMOKE_UPLOAD_REPORT=0)"
fi

echo "OK: all checks passed for $image"
