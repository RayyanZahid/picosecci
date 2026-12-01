#!/usr/bin/env bash
# Tampers with a verified-build-cache entry in every way we know of and checks that the next use
# fails with a clear message and restores nothing. Then checks that a clean entry still restores.
#
# It runs verified-build-cache.sh directly, with the VBC_* variables action.yml would set, in a
# throwaway tool cache. It needs a Linux runner where sudo works without a password (for mknod), such
# as a GitHub-hosted ubuntu runner. Don't run it on a laptop.
set -uo pipefail

here=$(cd "$(dirname "$0")" && pwd)
action="$here/verified-build-cache.sh"
T=$(mktemp -d)
work="$T/work"
failed=()

# The fixture build: a folder with a plain file, an executable and a binary file in a subfolder.
fixture_build='mkdir -p out/sub
printf "one\n" >out/a.txt
printf "#!/bin/sh\necho hi\n" >out/run.sh
chmod +x out/run.sh
head -c 4096 /dev/urandom >out/sub/b.bin'

# run_action <restore> <build script>: runs the action in $work and sets rc, leaving its log in $T/log.
run_action() {
  : >"$T/github_output"
  (cd "$work" && RUNNER_TOOL_CACHE="$T/cache" GITHUB_OUTPUT="$T/github_output" \
    VBC_NAME=fixture VBC_KEY=fixture-key VBC_OUTPUTS=out VBC_RESTORE="$1" VBC_BUILD="$2" \
    VBC_MANIFEST_SHA256="${pin:-}" bash "$action") >"$T/log" 2>&1
  rc=$?
}

# fresh <case>: an empty tool cache and workspace, a clean cache entry built from the fixture, and
# the workspace's copy of the outputs removed, so only a restore can bring them back.
# Sets files (the entry's files/ folder) and entry (the entry's folder).
fresh() {
  name=$1
  pin=
  sudo rm -rf "$T/cache" "$work"
  mkdir -p "$work"
  run_action true "$fixture_build"
  if [ "$rc" != 0 ]; then
    cat "$T/log"
    echo "the clean build failed"
    exit 1
  fi
  files=$(sed -n 's/^path=//p' "$T/github_output")
  entry=$(dirname "$files")
  rm -rf "$T/orig"
  cp -a "$work/out" "$T/orig"
  rm -rf "$work/out"
}

# refused <words the message must hold>: uses the tampered entry and checks it failed, said why and
# left nothing in the workspace.
refused() {
  run_action true 'echo "must not build"; exit 1'
  echo "::group::$name (exit $rc)"
  cat "$T/log"
  echo "::endgroup::"
  local bad=()
  [ "$rc" != 0 ] || bad+=("the check passed")
  if [ -e "$work/out" ] || [ -L "$work/out" ]; then
    bad+=("restored: $(cd "$work" && find out \( -type l -printf '%p -> %l (symlink)\n' \) -o \( ! -type f ! -type d -printf '%p (%y)\n' \) | tr '\n' ' ')")
  fi
  if compgen -G "$work/.verified-build-cache.*" >/dev/null; then bad+=("left a staging folder"); fi
  grep -qF -- "$1" "$T/log" || bad+=("the message does not say \"$1\"")
  if [ "${#bad[@]}" = 0 ]; then
    echo "ok    $name"
  else
    echo "FAIL  $name: ${bad[*]}"
    failed+=("$name")
  fi
}

fresh "symlink to a file outside the workspace, added"
ln -s /etc/hostname "$files/out/extra.txt"
refused 'is a symlink to "/etc/hostname"'

fresh "symlinked node_modules folder pointing outside, added (the issue's case)"
mkdir -p "$T/planted/zod"
echo '{"name":"zod","main":"index.js"}' >"$T/planted/zod/package.json"
ln -s "$T/planted" "$files/out/node_modules"
refused 'is a symlink to'

fresh "relative symlink that climbs out with .., added"
ln -s ../../../../../../etc "$files/out/sub/up"
refused 'is a symlink to "../../../../../../etc"'

fresh "listed file replaced by a symlink to a file with the same content"
cp "$files/out/a.txt" "$T/same.txt"
rm "$files/out/a.txt"
ln -s "$T/same.txt" "$files/out/a.txt"
refused 'is a symlink to'

fresh "listed file replaced by a hard link to a file with the same content"
cp "$files/out/a.txt" "$T/same.txt"
ln -f "$T/same.txt" "$files/out/a.txt"
refused 'hard links'

fresh "hard link to a listed file, added"
ln "$files/out/a.txt" "$files/out/a2.txt"
refused 'hard links'

fresh "fifo, added"
mkfifo "$files/out/pipe"
refused 'is a fifo'

fresh "character device, added"
sudo mknod "$files/out/null" c 1 3
refused 'is a character special file'

fresh "empty folder, added"
mkdir "$files/out/newdir"
refused 'does not match the record'

fresh "listed file replaced by a folder"
rm "$files/out/a.txt"
mkdir "$files/out/a.txt"
refused 'does not match the record'

fresh "listed file made executable"
chmod +x "$files/out/a.txt"
refused 'does not match the record'

fresh "listed file changed"
printf 'x' >>"$files/out/sub/b.bin"
refused 'does not match the record'

fresh "files folder replaced by a symlink to a copy of itself"
mv "$files" "$T/files-copy"
ln -s "$T/files-copy" "$files"
refused 'is a symlink'

fresh "manifest changed without its sha256"
echo "d 755 - out/extra" >>"$entry/MANIFEST"
refused 'no longer matches MANIFEST.sha256'

fresh "manifest line with a .. path, sha256 rewritten to match"
echo "d 755 - out/../../escape" >>"$entry/MANIFEST"
sha256sum <"$entry/MANIFEST" | cut -c1-64 >"$entry/MANIFEST.sha256"
refused 'a path with . or ..'

fresh "file, manifest and sha256 all rewritten, with manifest-sha256 pinned"
good=$(cat "$entry/MANIFEST.sha256")
echo planted >"$files/out/a.txt"
sum=$(sha256sum <"$files/out/a.txt" | cut -c1-64)
sed -i -E "s|^f ([0-7]+) [0-9a-f]{64} out/a.txt\$|f \\1 $sum out/a.txt|" "$entry/MANIFEST"
sha256sum <"$entry/MANIFEST" | cut -c1-64 >"$entry/MANIFEST.sha256"
pin=$good
refused 'does not match the pinned manifest-sha256'

fresh "the build leaves a symlink"
sudo rm -rf "$T/cache"
run_action true "$fixture_build"$'\nln -s /etc/hostname out/link'
echo "::group::$name (exit $rc)"
cat "$T/log"
echo "::endgroup::"
if [ "$rc" != 0 ] && grep -qF 'is a symlink to "/etc/hostname"' "$T/log" && [ ! -e "$entry" ] && [ ! -e "$entry.tmp" ]; then
  echo "ok    $name"
else
  echo "FAIL  $name: exit $rc, entry left: $(ls -d "$entry" "$entry.tmp" 2>/dev/null)"
  failed+=("$name")
fi

fresh "a clean entry, with manifest-sha256 pinned"
pin=$(cat "$entry/MANIFEST.sha256")
run_action true 'echo "must not build"; exit 1'
echo "::group::$name (exit $rc)"
cat "$T/log"
echo "::endgroup::"
if [ "$rc" = 0 ] && grep -qx 'hit=true' "$T/github_output" && grep -qx "manifest-sha256=$pin" "$T/github_output" && diff -r "$T/orig" "$work/out" &&
  [ -x "$work/out/run.sh" ] && [ -z "$(find "$work/out" ! -type f ! -type d)" ] &&
  ! compgen -G "$work/.verified-build-cache.*" >/dev/null; then
  echo "ok    $name restores and verifies"
else
  echo "FAIL  $name did not restore cleanly"
  failed+=("$name")
fi

echo
if [ "${#failed[@]}" = 0 ]; then
  echo "Every tamper case failed with a clear message and restored nothing, and the clean entry restored."
else
  echo "${#failed[@]} case(s) went wrong:"
  printf '  %s\n' "${failed[@]}"
  exit 1
fi
