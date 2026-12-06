#!/usr/bin/env bash
# Chuyển archive từ máy chạy về laptop rồi kiểm tổng kiểm (kế hoạch 5.3 bước 4). Với mỗi archive:
#   1. kiểm bản ở nguồn là archive hoàn chỉnh (có SHA256SUMS + metadata.json, không phải thư mục .partial)
#   2. rsync về <đích>/<tên>/ (đứt mạng thì chạy lại lệnh: rsync chép tiếp phần còn thiếu)
#   3. sha256sum -c SHA256SUMS trên bản đã chép; khớp thì ghi dấu <đích>/.fetched/<tên>
#   4. chỉ khi có --delete-remote: kiểm lại bản đã chép, so SHA256SUMS hai bên giống hệt, rồi mới xóa bản ở nguồn
# Dùng:  bash repro/fetch_results.sh <nguồn> <tên>... [--dest DIR] [--delete-remote]
#        bash repro/fetch_results.sh <nguồn> --all  [--dest DIR] [--delete-remote]
#   nguồn: máy:đường_dẫn_results (ssh, vd. evoa:evocrawl/results) hoặc thư mục cục bộ
#   tên  : vd. kanboard-evocrawl-r1-20261207
#   --all: mọi archive hoàn chỉnh ở nguồn; archive đã lấy và kiểm rồi (dấu .fetched khớp SHA256SUMS ở nguồn) thì bỏ qua
#   --dest mặc định $RESULTS_DIR của máy này
# Một archive lỗi không chặn các archive khác; mã thoát 1 nếu có archive lỗi.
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
[ -n "$src" ] && { [ "$all" = 1 ] || [ ${#names[@]} -gt 0 ]; } || { sed -n '7,12p' "$0"; exit 1; }
[ "$all" = 1 ] && [ ${#names[@]} -gt 0 ] && { echo "Dùng --all hoặc liệt kê tên, không dùng cả hai"; exit 1; }
src=${src%/}

if [[ "$src" == *:* ]]; then
  host=${src%%:*}; base=${src#*:}
  on_src() { ssh "$host" "$1"; }
  rsrc() { echo "$host:$base/$1/"; }
else
  [ -d "$src" ] || { echo "Không thấy thư mục $src"; exit 1; }
  src=$(readlink -f "$src"); base=$src
  on_src() { bash -c "$1"; }
  rsrc() { echo "$base/$1/"; }
  [ "$(readlink -f "$dest")" != "$base" ] || { echo "Nguồn và đích trùng nhau"; exit 1; }
fi
# Đường dẫn được ghép thẳng vào lệnh shell ở nguồn (ssh) -> chỉ cho phép ký tự an toàn
[[ "$base" =~ $SAFE_RE ]] || { echo "Đường dẫn ở nguồn chỉ được chứa chữ, số, ~ _ . / -: $base"; exit 1; }
mkdir -p "$dest/.fetched"

if [ "$all" = 1 ]; then
  # thư mục có SHA256SUMS = archive.sh đã viết xong (.partial chưa có, và không khớp mẫu tên)
  mapfile -t names < <(on_src "cd $base 2>/dev/null && ls -1d -- */SHA256SUMS 2>/dev/null" | sed 's#/SHA256SUMS$##' | grep -E "$NAME_RE" || true)
  [ ${#names[@]} -gt 0 ] || { echo "Không có archive hoàn chỉnh nào ở $src"; exit 0; }
  echo ">> ${#names[@]} archive ở nguồn: ${names[*]}"
fi

verify() { (cd "$dest/$1" && sha256sum -c --quiet SHA256SUMS); }
prog=(); [ -t 1 ] && prog=(--info=progress2)   # thanh tiến độ chỉ khi chạy trong terminal

fetch_one() {
  local name=$1 sp="$base/$1" rsum
  [[ "$name" =~ $NAME_RE ]] || { echo "Tên archive không đúng mẫu <app>-<cấu hình>-r<lần>-<ngày>: $name"; return 1; }
  echo "== $name"
  on_src "test -f $sp/SHA256SUMS && test -f $sp/metadata.json" \
    || { echo "Nguồn chưa phải archive hoàn chỉnh (thiếu SHA256SUMS/metadata.json; còn .partial?)"; return 1; }
  rsum=$(on_src "sha256sum < $sp/SHA256SUMS" | cut -d' ' -f1)
  [ -n "$rsum" ] || { echo "Không đọc được SHA256SUMS ở nguồn"; return 1; }
  if [ "$all" = 1 ] && [ "$(cat "$dest/.fetched/$name" 2>/dev/null)" = "$rsum" ] && [ -f "$dest/$name/SHA256SUMS" ]; then
    echo "Đã lấy và kiểm trước đó: bỏ qua"
    if [ "$del" = 1 ]; then verify "$name" || { echo "Bản ở laptop không còn khớp SHA256SUMS -> không xóa nguồn"; return 1; }; fi
  else
    on_src "du -sh $sp" || true
    rsync -a --partial "${prog[@]}" "$(rsrc "$name")" "$dest/$name/"
    if ! verify "$name"; then
      # rsync mặc định so kích thước + giờ sửa: file hỏng mà giữ nguyên hai thứ đó sẽ bị bỏ qua -> chép lại theo nội dung
      echo ">> Có file sai: chép lại theo nội dung (rsync --checksum)"
      rsync -a --checksum --partial "$(rsrc "$name")" "$dest/$name/"
      verify "$name" || { echo "SAI tổng kiểm sau khi chép lại: bản ở nguồn có thể đã hỏng; KHÔNG xóa bản ở nguồn"; return 1; }
    fi
    echo "$rsum" > "$dest/.fetched/$name"
    echo "OK: $(wc -l < "$dest/$name/SHA256SUMS") file khớp SHA256SUMS ($(du -sh "$dest/$name" | cut -f1))"
  fi
  if [ "$del" = 1 ]; then
    if on_src "cat $sp/SHA256SUMS" | cmp -s - "$dest/$name/SHA256SUMS"; then
      on_src "rm -rf -- $sp" && echo ">> Đã xóa bản ở nguồn: $src/$name"
    else
      echo "SHA256SUMS ở nguồn khác bản đã chép -> không xóa"; return 1
    fi
  fi
}

fail=()
for n in "${names[@]}"; do fetch_one "$n" || fail+=("$n"); done
[ "$del" = 1 ] || echo "Bản ở nguồn giữ nguyên (thêm --delete-remote để xóa sau khi đã kiểm)"
if [ ${#fail[@]} -gt 0 ]; then echo "!! Lỗi: ${fail[*]}"; exit 1; fi
echo "Xong ${#names[@]} archive -> $dest"
