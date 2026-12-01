#!/usr/bin/env bash
# ci-pg.sh start [USER] [DB]   starts an empty Postgres for this job and prints its URL
# ci-pg.sh stop                stops it and deletes its files
#
# Copy this into your repository. It works the same on GitHub-hosted ubuntu-24.04, which ships the
# PostgreSQL 16 server binaries without running them, and on the runners from scripts/runner-host.
# It uses the newest /usr/lib/postgresql/*/bin, or PG_BIN when set.
#
# The data, the log and the socket live in $RUNNER_TEMP, which the runner empties after every job. The
# port is $CI_PG_PORT when the runner sets one, else 5432. Postgres keeps its dynamic shared memory in
# files inside the data folder (dynamic_shared_memory_type=mmap) instead of /dev/shm, so nothing outside
# the job's own folder can delete it while tests run.
set -euo pipefail
B=${PG_BIN:-$(ls -d /usr/lib/postgresql/*/bin 2>/dev/null | sort -V | tail -1)}
[ -x "$B/initdb" ] || { echo "no Postgres server binaries found; set PG_BIN" >&2; exit 1; }
PORT=${CI_PG_PORT:-5432}
D=${RUNNER_TEMP:-${TMPDIR:-/tmp}}/ci-pg
case "${1:-}" in
  start)
    u=${2:-postgres}; db=${3:-test}
    "$B/pg_ctl" -D "$D/data" stop -m immediate >/dev/null 2>&1 || true
    rm -rf "$D"
    mkdir -p "$D"
    "$B/initdb" -D "$D/data" -U "$u" --auth=trust >/dev/null
    "$B/pg_ctl" -D "$D/data" -w -l "$D/log" \
      -o "-p $PORT -k $D -c listen_addresses=127.0.0.1 -c dynamic_shared_memory_type=mmap -c fsync=off -c synchronous_commit=off -c full_page_writes=off" \
      start >/dev/null || { cat "$D/log" >&2; exit 1; }
    "$B/createdb" -h 127.0.0.1 -p "$PORT" -U "$u" "$db"
    echo "postgresql://$u:x@127.0.0.1:$PORT/$db" ;;
  stop)
    "$B/pg_ctl" -D "$D/data" stop -m immediate >/dev/null 2>&1 || true
    rm -rf "$D" ;;
  *) echo "usage: ci-pg.sh start [USER] [DB] | stop" >&2; exit 2 ;;
esac
