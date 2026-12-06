#!/usr/bin/env bash
# Cài BlackWidow vào $EVO_TOOLS (= ~/opt/evocrawl). KHÔNG cần sudo. Chạy lại được nhiều lần.
#   - CPython 3.9 standalone + venv $BW_VENV với các gói trong repro/bw/requirements.txt
#   - ChromeDriver đúng bản Chrome for Testing đang dùng ($CHROME_VERSION) + symlink bin/chromedriver
#   - mã gốc BlackWidow ở commit $BW_COMMIT ($BW_SRC, không sửa) và bản đã vá ($BW_HOME)
# Bản vá: repro/bw/blackwidow.patch (đăng nhập, từ khóa chặn, tắt bộ dò lỗ hổng, Chrome headless). Xem repro/README.md.
set -euo pipefail
source "$(dirname "$0")/env.sh"

DL="$EVO_TOOLS/downloads"
mkdir -p "$DL" "$EVO_TOOLS/bin"
dl() {  # dl URL FILE : tải nếu chưa có
  if [ ! -s "$2" ]; then
    curl -fsSL --retry 3 -o "$2.part" "$1"
    mv "$2.part" "$2"
  fi
}

# ---- CPython 3.9 standalone (không phụ thuộc python3-venv của hệ thống) ----
if [ ! -x "$BW_PY_DIR/bin/python3" ]; then
  echo ">> CPython $BW_PYTHON_VERSION"
  name="cpython-$BW_PYTHON_VERSION+$BW_PYTHON_BUILD-x86_64-unknown-linux-gnu-install_only.tar.gz"
  f="$DL/$name"
  dl "https://github.com/astral-sh/python-build-standalone/releases/download/$BW_PYTHON_BUILD/${name//+/%2B}" "$f"
  echo "866745efbee219a3f9b9d54ee1477ebf92542bb9ff9f6591a7e5a3643a0d4214  $f" | sha256sum -c -
  rm -rf "$BW_PY_DIR.tmp" && mkdir -p "$BW_PY_DIR.tmp"
  tar -xzf "$f" -C "$BW_PY_DIR.tmp"
  mv "$BW_PY_DIR.tmp/python" "$BW_PY_DIR" && rmdir "$BW_PY_DIR.tmp"
fi

# ---- venv + thư viện ----
if [ ! -x "$BW_VENV/bin/python" ]; then
  echo ">> venv $BW_VENV"
  "$BW_PY_DIR/bin/python3" -m venv "$BW_VENV"
fi
"$BW_VENV/bin/pip" install -q --disable-pip-version-check --no-input -r "$EVO_ROOT/repro/bw/requirements.txt"

# ---- ChromeDriver khớp Chrome for Testing ----
if [ ! -x "$CHROMEDRIVER_DIR/chromedriver" ]; then
  echo ">> ChromeDriver $CHROME_VERSION"
  f="$DL/chromedriver-linux64-$CHROME_VERSION.zip"
  dl "https://storage.googleapis.com/chrome-for-testing-public/$CHROME_VERSION/linux64/chromedriver-linux64.zip" "$f"
  rm -rf "$CHROMEDRIVER_DIR.tmp" && mkdir -p "$CHROMEDRIVER_DIR.tmp"
  unzip -q "$f" -d "$CHROMEDRIVER_DIR.tmp"
  mv "$CHROMEDRIVER_DIR.tmp/chromedriver-linux64" "$CHROMEDRIVER_DIR" && rmdir "$CHROMEDRIVER_DIR.tmp"
fi
ln -sfn "$CHROMEDRIVER_DIR/chromedriver" "$EVO_TOOLS/bin/chromedriver"   # BlackWidow tìm chromedriver trong PATH

# ---- Mã nguồn BlackWidow: bản gốc (không sửa) + bản đã vá ----
if [ ! -d "$BW_SRC/.git" ]; then
  echo ">> git clone BlackWidow"
  git clone -q https://github.com/SecuringWeb/BlackWidow.git "$BW_SRC"
fi
git -C "$BW_SRC" cat-file -e "$BW_COMMIT^{commit}"
echo ">> Dựng $BW_HOME (commit ${BW_COMMIT:0:7} + repro/bw/blackwidow.patch)"
rm -rf "$BW_HOME" && mkdir -p "$BW_HOME"
git -C "$BW_SRC" archive "$BW_COMMIT" | tar -x -C "$BW_HOME"
patch -s -p1 -d "$BW_HOME" < "$EVO_ROOT/repro/bw/blackwidow.patch"
( cd "$BW_HOME" && "$BW_VENV/bin/python" -m py_compile crawl.py Classes.py Functions.py extractors/*.py )

# ---- Kiểm tra ----
echo "== Kết quả"
echo "python     $("$BW_VENV/bin/python" --version)  ($BW_VENV)"
"$BW_VENV/bin/pip" freeze --disable-pip-version-check | tr '\n' ' '; echo
echo "driver     $(chromedriver --version)"
echo "chrome     $(google-chrome --version)"
missing=$(ldd "$CHROMEDRIVER_DIR/chromedriver" | grep 'not found' || true)
[ -z "$missing" ] || { echo "ChromeDriver THIẾU thư viện:"; echo "$missing"; }
cv=$(google-chrome --version | grep -oE '[0-9]+(\.[0-9]+){3}'); dv=$(chromedriver --version | grep -oE '[0-9]+(\.[0-9]+){3}' | head -1)
[ "$cv" = "$dv" ] && echo "Chrome và ChromeDriver cùng bản $cv" || { echo "LỆCH bản: chrome $cv, driver $dv"; exit 1; }
echo "blackwidow $BW_HOME (commit ${BW_COMMIT:0:7}, đã vá)"
