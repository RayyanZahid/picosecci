#!/usr/bin/env bash
# The verified-build-cache action's step. Settings come from the VBC_* variables action.yml sets.
#
# The cache folder is $RUNNER_TOOL_CACHE/picosecci-build/<name>/<sha256 of the key>. Inside it:
#   files/           the outputs, at their paths relative to the working directory
#   MANIFEST         one line per entry under files/, written when the build finished (see manifest_of)
#   MANIFEST.sha256  the sha256 of MANIFEST
#   key              the key text, for a person reading the folder
# A folder appears only complete: the build fills <folder>.tmp and renames it at the end.
# An older folder that holds SHA256SUMS instead of MANIFEST is built again.
set -euo pipefail

[[ "$VBC_NAME" =~ ^[A-Za-z0-9._-]+$ ]] || { echo "name \"$VBC_NAME\" may hold only letters, digits, dot, dash and underscore"; exit 1; }
[ -n "$VBC_KEY" ] || { echo "key is empty"; exit 1; }
pin=${VBC_MANIFEST_SHA256:-}
[[ -z "$pin" || "$pin" =~ ^[0-9a-f]{64}$ ]] || { echo "manifest-sha256 must be 64 lowercase hex characters"; exit 1; }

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

# Prints the manifest of the tree under $1: one line per entry below it, sorted by path.
#   d <mode> - <path>          a directory
#   f <mode> <sha256> <path>   a regular file with a single link
# The cache holds nothing else. A symlink, a file with more than one hard link, a fifo, a socket or
# a device makes it print why to stderr and return 1, and so does a name with a newline or a
# backslash. It never follows a link.
manifest_of() (
  set -uo pipefail
  [ -d "$1" ] && [ ! -L "$1" ] || { echo "\"$1\" is not a folder" >&2; exit 1; }
  cd "$1" || exit 1
  find . -mindepth 1 -print0 | LC_ALL=C sort -z | while IFS= read -r -d '' p; do
    p=${p#./}
    case "$p" in
      *$'\n'* | *\\*) echo "\"$p\" has a newline or a backslash in its name, which the manifest can't record." >&2; exit 1 ;;
    esac
    if [ -L "$p" ]; then
      echo "\"$p\" is a symlink to \"$(readlink -- "$p")\". The cache holds only regular files and folders." >&2
      exit 1
    elif [ -d "$p" ]; then
      mode=$(stat -c %a -- "$p") || exit 1
      echo "d $mode - $p"
    elif [ -f "$p" ]; then
      read -r links mode < <(stat -c '%h %a' -- "$p") || exit 1
      if [ "$links" != 1 ]; then
        echo "\"$p\" has $links hard links. The cache holds only files with a single link." >&2
        exit 1
      fi
      sum=$(sha256sum -- "$p") || exit 1
      echo "f $mode ${sum%% *} $p"
    else
      echo "\"$p\" is a $(stat -c %F -- "$p"). The cache holds only regular files and folders." >&2
      exit 1
    fi
  done
)

# Checks the tree under $1 against the manifest in $recorded. Prints why and returns 1 on any
# difference: an entry added or removed, a type, mode or content changed, or an entry refused above.
verify() {
  local now
  if ! now=$(manifest_of "$1"); then
    echo "The cached build in $dir holds an entry its manifest can't describe (above). Nothing was restored. Delete the folder to build it again."
    return 1
  fi
  if [ "$now" != "$recorded" ]; then
    echo "The cached build in $dir does not match the record written when it was built (- recorded, + found):"
    diff <(printf '%s\n' "$recorded") <(printf '%s\n' "$now") | grep '^[<>]' | sed -e 's/^</-/' -e 's/^>/+/' | head -n 20 || true
    echo "Nothing was restored. Delete the folder to build it again."
    return 1
  fi
}

hit=true
if [ ! -f "$dir/MANIFEST" ]; then
  hit=false
  rm -rf "$dir" "$dir.tmp"
  echo "No cached build for this key, so building it."
  bash -eo pipefail -c "$VBC_BUILD"
  mkdir -p "$dir.tmp/files"
  for p in "${outputs[@]}"; do
    [ -e "$p" ] || { echo "the build finished but did not leave \"$p\""; rm -rf "$dir.tmp"; exit 1; }
    mkdir -p "$dir.tmp/files/$(dirname "$p")"
    # -P copies a symlink as a link, so manifest_of refuses it below instead of storing what it points to.
    # Leaving out --preserve=links turns hard links inside the outputs into separate files.
    cp -R -P --preserve=mode,timestamps -- "$p" "$dir.tmp/files/$p"
  done
  if ! manifest_of "$dir.tmp/files" >"$dir.tmp/MANIFEST"; then
    echo "The build's outputs hold an entry the cache can't store (above), so nothing was cached. List the file a link points to as the output instead."
    rm -rf "$dir.tmp"
    exit 1
  fi
  sha256sum <"$dir.tmp/MANIFEST" | cut -c1-64 >"$dir.tmp/MANIFEST.sha256"
  printf '%s\n' "$VBC_KEY" >"$dir.tmp/key"
  mv -T "$dir.tmp" "$dir"
fi

# Every use, including the run that built it, checks the entry against its manifest. Any entry
# added, removed or changed in the cache afterwards fails the job, and so does a changed manifest.
for f in "$dir" "$dir/files" "$dir/MANIFEST" "$dir/MANIFEST.sha256"; do
  if [ -L "$f" ]; then
    echo "\"$f\" is a symlink. The cache entry was changed after it was built. Nothing was restored. Delete the folder to build it again."
    exit 1
  fi
done
recorded=$(cat "$dir/MANIFEST")
manifest_sha=$(sha256sum <"$dir/MANIFEST" | cut -c1-64)
if [ "$manifest_sha" != "$(cat "$dir/MANIFEST.sha256")" ]; then
  echo "$dir/MANIFEST no longer matches MANIFEST.sha256. Nothing was restored. Delete the folder to build it again."
  exit 1
fi
if [ -n "$pin" ] && [ "$manifest_sha" != "$pin" ]; then
  echo "The manifest of $dir has sha256 $manifest_sha, which does not match the pinned manifest-sha256 $pin. Nothing was restored."
  exit 1
fi
if grep -vqE '^(d [0-7]+ -|f [0-7]+ [0-9a-f]{64}) [^/]' <<<"$recorded" ||
  sed -E 's/^[df] [0-7]+ [^ ]+ //' <<<"$recorded" | grep -qE '(^|/)\.\.?(/|$)'; then
  echo "$dir/MANIFEST has a line that is not a manifest entry, or a path with . or .. in it. Nothing was restored. Delete the folder to build it again."
  exit 1
fi
verify "$dir/files"
echo "The cached build matches its manifest ($(grep -c '^f' <<<"$recorded") files, manifest sha256 $manifest_sha)."

if [ "$hit" = true ] && [ "$VBC_RESTORE" = true ]; then
  # Copy into a staging folder next to the outputs, check that copy, then move it into place. What
  # gets restored is what was checked, even if the cache changes while this runs.
  stage=$(mktemp -d ./.verified-build-cache.XXXXXX)
  trap 'rm -rf "$stage"' EXIT
  cp -R -P --preserve=mode,timestamps -- "$dir/files/." "$stage/"
  verify "$stage"
  for p in "${outputs[@]}"; do
    mkdir -p "$(dirname "$p")"
    rm -rf "$p"
    mv -T "$stage/$p" "$p"
  done
fi
flock -u 9
{
  echo "hit=$hit"
  echo "path=$dir/files"
  echo "manifest-sha256=$manifest_sha"
} >>"$GITHUB_OUTPUT"
