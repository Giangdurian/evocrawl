#!/usr/bin/env bash
# Copies archives from the run machine and verifies their checksums. For each archive:
#   1. the source must be complete (SHA256SUMS and metadata.json, not a .partial directory)
#   2. rsync to <dest>/<name>/ (after a network failure, re-run to resume)
#   3. sha256sum -c SHA256SUMS on the copy; on success write the marker <dest>/.fetched/<name>
#      (refuses to write into an existing <dest>/<name> that came from a different archive)
#   4. only with --delete-remote: re-verify the copy, compare both SHA256SUMS, then delete the source
# Usage:  bash repro/fetch_results.sh <source> <name>... [--dest DIR] [--delete-remote]
#         bash repro/fetch_results.sh <source> --all  [--dest DIR] [--delete-remote]
#   source: host:path (ssh, e.g. evoa:evocrawl/results) or a local directory
#   name  : e.g. kanboard-evocrawl-r1-20261207
#   --all : every complete archive at the source, skipping those already fetched and verified
#   --dest: default $RESULTS_DIR
# A failed archive does not stop the others; the exit code is 1 if any failed.
set -euo pipefail
source "$(dirname "$0")/env.sh"

NAME_RE='^[a-z0-9]+-[a-z0-9]+-r[0-9]+-[0-9]{8}$'
SAFE_RE='^[~A-Za-z0-9_./-]+$'
src=""; names=(); dest="$RESULTS_DIR"; del=0; all=0
while [ $# -gt 0 ]; do
  case "$1" in
    --dest) dest=$2; shift 2 ;;
    --delete-remote) del=1; shift ;;
    --all) all=1; shift ;;
    -h|--help) sed -n '2,14p' "$0"; exit 0 ;;
    *) if [ -z "$src" ]; then src=$1; else names+=("$1"); fi; shift ;;
  esac
done
[ -n "$src" ] && { [ "$all" = 1 ] || [ ${#names[@]} -gt 0 ]; } || { sed -n '8,13p' "$0"; exit 1; }
[ "$all" = 1 ] && [ ${#names[@]} -gt 0 ] && { echo "Use --all or list names, not both"; exit 1; }
src=${src%/}

if [[ "$src" == *:* ]]; then
  host=${src%%:*}; base=${src#*:}
  on_src() { ssh "$host" "$1"; }
  rsrc() { echo "$host:$base/$1/"; }
else
  [ -d "$src" ] || { echo "Directory not found: $src"; exit 1; }
  src=$(readlink -f "$src"); base=$src
  on_src() { bash -c "$1"; }
  rsrc() { echo "$base/$1/"; }
  [ "$(readlink -f "$dest")" != "$base" ] || { echo "Source and destination are the same"; exit 1; }
fi
# The path is pasted into a remote shell command, so only safe characters are allowed
[[ "$base" =~ $SAFE_RE ]] || { echo "Source path may only contain letters, digits and ~ _ . / -: $base"; exit 1; }
mkdir -p "$dest/.fetched" "$dest/.fetching"

if [ "$all" = 1 ]; then
  # SHA256SUMS present = archive.sh finished (.partial directories have none and do not match the name pattern)
  mapfile -t names < <(on_src "cd $base 2>/dev/null && ls -1d -- */SHA256SUMS 2>/dev/null" | sed 's#/SHA256SUMS$##' | grep -E "$NAME_RE" || true)
  [ ${#names[@]} -gt 0 ] || { echo "No complete archive in $src"; exit 0; }
  echo ">> ${#names[@]} archives at the source: ${names[*]}"
fi

verify() { (cd "$dest/$1" && sha256sum -c --quiet SHA256SUMS); }
prog=(); [ -t 1 ] && prog=(--info=progress2)   # progress bar only on a terminal

fetch_one() {
  local name=$1 sp="$base/$1" rsum
  [[ "$name" =~ $NAME_RE ]] || { echo "Archive name does not match <app>-<config>-r<N>-<date>: $name"; return 1; }
  echo "== $name"
  on_src "test -f $sp/SHA256SUMS && test -f $sp/metadata.json" \
    || { echo "Source is not a complete archive (no SHA256SUMS/metadata.json; still .partial?)"; return 1; }
  rsum=$(on_src "sha256sum < $sp/SHA256SUMS" | cut -d' ' -f1)
  [ -n "$rsum" ] || { echo "Cannot read SHA256SUMS at the source"; return 1; }
  if [ "$all" = 1 ] && [ "$(cat "$dest/.fetched/$name" 2>/dev/null)" = "$rsum" ] && [ -f "$dest/$name/SHA256SUMS" ]; then
    echo "Already fetched and verified: skipped"
    if [ "$del" = 1 ]; then verify "$name" || { echo "Local copy no longer matches SHA256SUMS: source not deleted"; return 1; }; fi
  else
    # An existing copy must be this same archive (finished or interrupted fetch), never another one
    if [ -e "$dest/$name" ] && [ "$(cat "$dest/.fetched/$name" 2>/dev/null)" != "$rsum" ] \
       && [ "$(cat "$dest/.fetching/$name" 2>/dev/null)" != "$rsum" ]; then
      echo "$dest/$name exists and is not a copy of this archive: not overwritten (use another --dest)"; return 1
    fi
    echo "$rsum" > "$dest/.fetching/$name"
    on_src "du -sh $sp" || true
    rsync -a --partial "${prog[@]}" "$(rsrc "$name")" "$dest/$name/"
    if ! verify "$name"; then
      # rsync compares size and mtime by default and would skip a corrupt file with both unchanged
      echo ">> Checksum mismatch: copying again by content (rsync --checksum)"
      rsync -a --checksum --partial "$(rsrc "$name")" "$dest/$name/"
      verify "$name" || { echo "Checksum mismatch after re-copy: the source may be corrupt; source NOT deleted"; return 1; }
    fi
    echo "$rsum" > "$dest/.fetched/$name"; rm -f "$dest/.fetching/$name"
    echo "OK: $(wc -l < "$dest/$name/SHA256SUMS") files match SHA256SUMS ($(du -sh "$dest/$name" | cut -f1))"
  fi
  if [ "$del" = 1 ]; then
    if on_src "cat $sp/SHA256SUMS" | cmp -s - "$dest/$name/SHA256SUMS"; then
      on_src "rm -rf -- $sp" && echo ">> Deleted source: $src/$name"
    else
      echo "SHA256SUMS differs between source and copy: not deleted"; return 1
    fi
  fi
}

fail=()
for n in "${names[@]}"; do fetch_one "$n" || fail+=("$n"); done
[ "$del" = 1 ] || echo "Source kept (use --delete-remote to delete after verification)"
if [ ${#fail[@]} -gt 0 ]; then echo "!! Failed: ${fail[*]}"; exit 1; fi
echo "Done: ${#names[@]} archives -> $dest"
