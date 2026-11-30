#!/usr/bin/env bash
# The verified-build-cache action's step. Settings come from the VBC_* variables action.yml sets.
#
# The cache folder is $RUNNER_TOOL_CACHE/picosecci-build/<name>/<sha256 of the key>. Inside it:
#   files/      the outputs, at their paths relative to the working directory
#   SHA256SUMS  one line per file under files/, written when the build finished
#   key         the key text, for a person reading the folder
# A folder appears only complete: the build fills <folder>.tmp and renames it at the end.
set -euo pipefail

[[ "$VBC_NAME" =~ ^[A-Za-z0-9._-]+$ ]] || { echo "name \"$VBC_NAME\" may hold only letters, digits, dot, dash and underscore"; exit 1; }
[ -n "$VBC_KEY" ] || { echo "key is empty"; exit 1; }

mapfile -t outputs < <(printf '%s\n' "$VBC_OUTPUTS" | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' | grep -v '^$' || true)
[ "${#outputs[@]}" -gt 0 ] || { echo "outputs lists no path"; exit 1; }
for p in "${outputs[@]}"; do
  case "/$p/" in
    //* | */../*) echo "output \"$p\" must be a relative path inside the working directory"; exit 1 ;;
  esac
done

keyhash=$(printf '%s' "$VBC_KEY" | sha256sum | cut -c1-32)
base="${RUNNER_TOOL_CACHE:?RUNNER_TOOL_CACHE is not set}/picosecci-build/$VBC_NAME"
dir="$base/$keyhash"
mkdir -p "$base"

# One build per key at a time, in case several runners on one machine share this tool cache.
exec 9>"$dir.lock"
flock 9

# The sorted list of files under $1, relative to it.
# File names must not hold a newline or a backslash, which sha256sum would escape.
files_in() { (cd "$1" && find . -type f | sed 's|^\./||' | LC_ALL=C sort); }

hit=true
if [ ! -f "$dir/SHA256SUMS" ]; then
  hit=false
  rm -rf "$dir" "$dir.tmp"
  echo "No cached build for this key, so building it."
  bash -eo pipefail -c "$VBC_BUILD"
  mkdir -p "$dir.tmp/files"
  for p in "${outputs[@]}"; do
    [ -e "$p" ] || { echo "the build finished but did not leave \"$p\""; rm -rf "$dir.tmp"; exit 1; }
    mkdir -p "$dir.tmp/files/$(dirname "$p")"
    cp -a "$p" "$dir.tmp/files/$p"
  done
  (cd "$dir.tmp/files" && files_in . | while IFS= read -r f; do sha256sum -- "$f"; done) >"$dir.tmp/SHA256SUMS"
  printf '%s\n' "$VBC_KEY" >"$dir.tmp/key"
  mv -T "$dir.tmp" "$dir"
fi

# Every use, including the run that built it, checks the files against the record. A file changed,
# added or removed in the cache afterwards fails the job.
if ! (cd "$dir/files" && sha256sum --quiet --strict -c ../SHA256SUMS); then
  echo "The cached build in $dir no longer matches the sha256 record written when it was built. Delete the folder to build it again."
  exit 1
fi
if [ "$(files_in "$dir/files")" != "$(sed 's/^[0-9a-f]*  //' "$dir/SHA256SUMS")" ]; then
  echo "The cached build in $dir holds files that its sha256 record does not list. Delete the folder to build it again."
  exit 1
fi
echo "The cached build matches its sha256 record ($(wc -l <"$dir/SHA256SUMS") files)."

if [ "$hit" = true ] && [ "$VBC_RESTORE" = true ]; then
  for p in "${outputs[@]}"; do
    mkdir -p "$(dirname "$p")"
    rm -rf "$p"
    cp -a "$dir/files/$p" "$p"
  done
fi
flock -u 9
{
  echo "hit=$hit"
  echo "path=$dir/files"
} >>"$GITHUB_OUTPUT"
