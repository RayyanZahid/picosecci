#!/usr/bin/env bash
# Typecheck with TypeScript's native compiler (TypeScript 7, written in Go) and keep the project's own tsc
# as the reference.
#
#   fast     run the native compiler. When it finds no error, the step passes. When it reports anything,
#            the reference command runs and its verdict decides, so a native false alarm never fails a job.
#   parity   run both. The reference decides the step. The two sets of diagnostics are compared by file,
#            line, column and error code, and every difference is printed. Use it on pushes to the default
#            branch, so a native miss shows up there.
#
# Settings come from the environment (action.yml sets them from its inputs):
#   TN_MODE       fast or parity
#   TN_PROJECT    the tsconfig, relative to the working directory
#   TN_PACKAGE    the npm package and exact version of the native compiler, such as typescript@7.0.2
#   TN_BIN        the binary inside that package (tsc for typescript@7, tsgo for @typescript/native-preview)
#   TN_REFERENCE  the command that runs the project's own tsc, such as "npx --no-install tsc --noEmit -p tsconfig.json"
#   TN_ARGS       extra arguments for the native compiler
#   TN_FAIL_ON_MISMATCH  true to fail a parity run whose diagnostics differ (default false)
set -euo pipefail
: "${TN_MODE:?}" "${TN_PROJECT:?}" "${TN_PACKAGE:?}" "${TN_BIN:?}" "${TN_REFERENCE:?}"
TN_ARGS=${TN_ARGS:-}
TN_FAIL_ON_MISMATCH=${TN_FAIL_ON_MISMATCH:-false}
case "$TN_MODE" in fast|parity) ;; *) echo "mode must be fast or parity"; exit 1 ;; esac
[[ "$TN_PACKAGE" =~ ^(@[a-z0-9._-]+/)?[a-z0-9._-]+@[0-9A-Za-z.+-]+$ ]] || { echo "package must be name@exact-version"; exit 1; }
[ -f "$TN_PROJECT" ] || { echo "no tsconfig at $PWD/$TN_PROJECT"; exit 1; }
tmp=$(mktemp -d "${RUNNER_TEMP:-/tmp}/typecheck-native.XXXXXX")
trap 'rm -rf "$tmp"' EXIT

# ---- the native compiler, once per runner
name=$(printf '%s' "$TN_PACKAGE" | tr -c 'A-Za-z0-9.-' '_')
prefix="${RUNNER_TOOL_CACHE:?RUNNER_TOOL_CACHE is not set}/picosecci-typecheck-native/$name"
mkdir -p "$prefix"
exec 9>"$prefix.lock"
flock 9
if [ ! -f "$prefix/.complete" ]; then
  rm -rf "$prefix" && mkdir -p "$prefix"
  # npm checks each tarball against the integrity hash the registry publishes for that exact version.
  npm install --prefix "$prefix" --no-save --no-audit --no-fund --ignore-scripts "$TN_PACKAGE" >/dev/null
  touch "$prefix/.complete"
fi
flock -u 9
native="$prefix/node_modules/.bin/$TN_BIN"
[ -x "$native" ] || { echo "no $TN_BIN in $TN_PACKAGE"; exit 1; }
echo "native compiler: $("$native" --version) from $TN_PACKAGE"

# file(line,col): error TS1234: text  ->  file:line:col:TS1234.  An error with no location keeps its code.
normalize() {
  sed -E 's/\x1b\[[0-9;]*m//g' "$1" |
    sed -nE 's/^(.+)\(([0-9]+),([0-9]+)\): error (TS[0-9]+):.*/\1:\2:\3:\4/p; s/^error (TS[0-9]+):.*/-:\1/p' |
    sort -u
}

run_native() {
  local start rc
  start=$(date +%s.%N)
  set +e
  # shellcheck disable=SC2086
  "$native" --noEmit --pretty false -p "$TN_PROJECT" $TN_ARGS >"$tmp/native.out" 2>&1
  rc=$?
  set -e
  native_rc=$rc
  native_s=$(awk -v a="$start" -v b="$(date +%s.%N)" 'BEGIN { printf "%.1f", b - a }')
}

run_reference() {
  local start rc
  start=$(date +%s.%N)
  set +e
  bash -c "$TN_REFERENCE --pretty false" >"$tmp/reference.out" 2>&1
  rc=$?
  set -e
  reference_rc=$rc
  reference_s=$(awk -v a="$start" -v b="$(date +%s.%N)" 'BEGIN { printf "%.1f", b - a }')
}

native_rc=0 native_s=0 reference_rc=0 reference_s=0 ran_reference=false parity=unknown
run_native
native_n=$(normalize "$tmp/native.out" | wc -l)
echo "native: exit $native_rc, $native_n errors, ${native_s}s"

if [ "$TN_MODE" = fast ] && [ "$native_rc" -eq 0 ]; then
  verdict=0
else
  [ "$TN_MODE" = fast ] && echo "the native compiler reported errors; the reference tsc decides"
  run_reference
  ran_reference=true
  reference_n=$(normalize "$tmp/reference.out" | wc -l)
  echo "reference: exit $reference_rc, $reference_n errors, ${reference_s}s"
  verdict=$reference_rc
  if diff <(normalize "$tmp/native.out") <(normalize "$tmp/reference.out") >"$tmp/diff"; then
    parity=true
    echo "parity: same diagnostics"
  else
    parity=false
    echo "::warning::the native compiler and the reference tsc disagree; the reference decides. < native only, > reference only:"
    sed -n '1,200p' "$tmp/diff"
  fi
  echo "---- reference output"
  sed -n '1,200p' "$tmp/reference.out"
fi
if [ "$verdict" -ne 0 ] || [ "$ran_reference" = false ] || [ "$parity" = false ]; then
  # Indented, so a tsc problem matcher (setup-node registers one) doesn't turn native lines into
  # annotations. Only the output that decides the step, the reference's, should annotate the code.
  echo "---- native output (indented)"
  sed -n '1,200p' "$tmp/native.out" | sed 's/^/    /'
fi

{
  echo "native-seconds=$native_s"
  echo "native-errors=$native_n"
  echo "reference-ran=$ran_reference"
  echo "reference-seconds=$reference_s"
  echo "parity=$parity"
} >>"$GITHUB_OUTPUT"
if [ "$parity" = false ] && [ "$TN_FAIL_ON_MISMATCH" = true ]; then
  echo "fail-on-mismatch is set and the diagnostics differ"
  exit 1
fi
exit "$verdict"
