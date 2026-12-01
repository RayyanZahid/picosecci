#!/usr/bin/env bash
# Keeps a project's node_modules on a self-hosted runner between jobs, keyed to everything that decides
# its contents, so a job whose dependencies didn't change skips the install.
#
#   node-modules-cached.sh restore   compute the key; move a complete cached node_modules into place, or
#                                    run the install and mark the result complete
#   node-modules-cached.sh save      move node_modules back into the cache, only if it is complete and the
#                                    key still matches; run it as the job's last step, under if: always()
#
# Settings come from the environment (action.yml sets them from its inputs):
#   NMC_INSTALL     the install command, for example "pnpm install --frozen-lockfile"
#   NMC_KEY_FILES   files whose contents decide node_modules, separated by spaces; missing ones count as missing
#   NMC_EXTRA       any other text to put in the key
#   NMC_KEEP        how many cache entries to keep for this project (default 2)
#   NMC_NAME        names this project's cache folder (default: repository and working directory)
#
# A cache entry is a node_modules folder plus a marker file inside it, .picosecci-node-modules, that holds
# the key. The marker is written only after the install command succeeded, and restore and save both
# refuse a folder whose marker is missing or holds another key. So an install that failed or was killed
# halfway, or a node_modules a job changed under a different lockfile, is never reused.
set -euo pipefail
mode=${1:?usage: node-modules-cached.sh restore|save}
: "${NMC_INSTALL:?set NMC_INSTALL}" "${NMC_KEY_FILES:?set NMC_KEY_FILES}"
NMC_EXTRA=${NMC_EXTRA:-}
NMC_KEEP=${NMC_KEEP:-2}
[[ "$NMC_KEEP" =~ ^[1-9][0-9]*$ ]] || { echo "keep must be a whole number of at least 1"; exit 1; }
MARKER=.picosecci-node-modules

compute_key() {
  local tool f
  tool=${NMC_INSTALL%% *}
  {
    # node_modules holds absolute paths (pnpm's .bin shims, some packages' build output), so the key
    # includes where the project sits. On a runner that path is the same in every job.
    echo "dir=$PWD"
    echo "arch=$(uname -sm)"
    echo "node=$(node --version)"
    echo "tool=$tool $("$tool" --version 2>/dev/null | head -1)"
    echo "install=$NMC_INSTALL"
    echo "extra=$NMC_EXTRA"
    for f in $NMC_KEY_FILES; do
      if [ -f "$f" ]; then echo "file=$f $(sha256sum <"$f" | cut -c1-64)"; else echo "file=$f missing"; fi
    done
  } | sha256sum | cut -c1-32
}

marker_of() { cat "$1/$MARKER" 2>/dev/null || true; }

name=${NMC_NAME:-}
[ -n "$name" ] || name="${GITHUB_REPOSITORY:-local}/$(realpath --relative-to="${GITHUB_WORKSPACE:-$PWD}" "$PWD")"
name=$(printf '%s' "$name" | tr -c 'A-Za-z0-9.-' '_' | cut -c1-120)
root="${RUNNER_TOOL_CACHE:?RUNNER_TOOL_CACHE is not set}/picosecci-node-modules/$name"
mkdir -p "$root"
# A rename keeps hard links to the package store and takes no time, but only inside one filesystem.
same_fs=true
[ "$(stat -c %d "$root")" = "$(stat -c %d .)" ] || same_fs=false
# One restore or save at a time per project, in case several runners share a tool cache.
exec 9>"$root/.lock"
flock 9
key=$(compute_key)
entry="$root/$key"

case "$mode" in
restore)
  hit=false
  if [ -e node_modules ] || [ -L node_modules ]; then
    if [ -d node_modules ] && [ ! -L node_modules ] && [ "$(marker_of node_modules)" = "$key" ]; then
      echo "node_modules in the checkout is complete for this key; using it"
      hit=true
    else
      echo "node_modules in the checkout is not marked for this key; removing it"
      rm -rf node_modules
    fi
  fi
  if [ "$hit" = false ] && [ -d "$entry/node_modules" ]; then
    if [ "$same_fs" = true ] && [ "$(marker_of "$entry/node_modules")" = "$key" ]; then
      mv "$entry/node_modules" node_modules
      touch "$entry"
      echo "restored node_modules from $entry"
      hit=true
    else
      echo "cache entry $entry is incomplete or on another filesystem; deleting it"
      rm -rf "$entry"
    fi
  fi
  if [ "$hit" = false ]; then
    echo "no complete node_modules for key $key; installing"
    rm -f node_modules/"$MARKER" 2>/dev/null || true
    bash -c "$NMC_INSTALL"
    printf '%s\n' "$key" >node_modules/"$MARKER"
  fi
  {
    echo "hit=$hit"
    echo "key=$key"
  } >>"$GITHUB_OUTPUT"
  echo "PICOSECCI_NM_KEY=$key" >>"$GITHUB_ENV"
  echo "node_modules: hit=$hit key=$key"
  ;;
save)
  saved=false
  if [ "${PICOSECCI_NM_KEY:-}" != "$key" ]; then
    echo "the key changed during the job (${PICOSECCI_NM_KEY:-none} -> $key); not saving"
  elif [ ! -d node_modules ] || [ -L node_modules ] || [ "$(marker_of node_modules)" != "$key" ]; then
    echo "node_modules is missing or not marked complete for $key; not saving"
  elif [ "$same_fs" = false ]; then
    echo "the tool cache is on another filesystem than the checkout; not saving"
  else
    rm -rf "$entry"
    mkdir -p "$entry"
    mv node_modules "$entry/node_modules"
    touch "$entry"
    saved=true
    echo "saved node_modules to $entry"
    # Keep the newest NMC_KEEP entries for this project.
    find "$root" -mindepth 1 -maxdepth 1 -type d -printf '%T@ %p\n' | sort -rn | tail -n +"$((NMC_KEEP + 1))" \
      | cut -d' ' -f2- | while read -r old; do echo "pruning $old"; rm -rf "$old"; done
  fi
  echo "saved=$saved" >>"$GITHUB_OUTPUT"
  ;;
*)
  echo "mode must be restore or save"; exit 1 ;;
esac
