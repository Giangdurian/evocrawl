#!/usr/bin/env bash
# BlackWidow under $EVO_TOOLS (no sudo, safe to re-run):
#   CPython 3.9 standalone + venv with repro/bw/requirements.txt, ChromeDriver matching $CHROME_VERSION,
#   BlackWidow at $BW_COMMIT ($BW_SRC, unmodified) and a copy with repro/bw/blackwidow.patch applied ($BW_HOME).
set -euo pipefail
source "$(dirname "$0")/env.sh"

DL="$EVO_TOOLS/downloads"
mkdir -p "$DL" "$EVO_TOOLS/bin"
dl() {  # dl URL FILE: download unless present
  if [ ! -s "$2" ]; then
    curl -fsSL --retry 3 -o "$2.part" "$1"
    mv "$2.part" "$2"
  fi
}

# ---- CPython 3.9 standalone (no dependency on the system python3-venv) ----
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

# ---- venv and packages ----
if [ ! -x "$BW_VENV/bin/python" ]; then
  echo ">> venv $BW_VENV"
  "$BW_PY_DIR/bin/python3" -m venv "$BW_VENV"
fi
"$BW_VENV/bin/pip" install -q --disable-pip-version-check --no-input -r "$EVO_ROOT/repro/bw/requirements.txt"

# ---- ChromeDriver matching Chrome for Testing ----
if [ ! -x "$CHROMEDRIVER_DIR/chromedriver" ]; then
  echo ">> ChromeDriver $CHROME_VERSION"
  f="$DL/chromedriver-linux64-$CHROME_VERSION.zip"
  dl "https://storage.googleapis.com/chrome-for-testing-public/$CHROME_VERSION/linux64/chromedriver-linux64.zip" "$f"
  rm -rf "$CHROMEDRIVER_DIR.tmp" && mkdir -p "$CHROMEDRIVER_DIR.tmp"
  unzip -q "$f" -d "$CHROMEDRIVER_DIR.tmp"
  mv "$CHROMEDRIVER_DIR.tmp/chromedriver-linux64" "$CHROMEDRIVER_DIR" && rmdir "$CHROMEDRIVER_DIR.tmp"
fi
ln -sfn "$CHROMEDRIVER_DIR/chromedriver" "$EVO_TOOLS/bin/chromedriver"   # BlackWidow looks up chromedriver in PATH

# ---- BlackWidow source: original and patched copy ----
if [ ! -d "$BW_SRC/.git" ]; then
  echo ">> git clone BlackWidow"
  git clone -q https://github.com/SecuringWeb/BlackWidow.git "$BW_SRC"
fi
git -C "$BW_SRC" cat-file -e "$BW_COMMIT^{commit}"
echo ">> Building $BW_HOME (commit ${BW_COMMIT:0:7} + repro/bw/blackwidow.patch)"
rm -rf "$BW_HOME" && mkdir -p "$BW_HOME"
git -C "$BW_SRC" archive "$BW_COMMIT" | tar -x -C "$BW_HOME"
patch -s -p1 -d "$BW_HOME" < "$EVO_ROOT/repro/bw/blackwidow.patch"
( cd "$BW_HOME" && "$BW_VENV/bin/python" -m py_compile crawl.py Classes.py Functions.py extractors/*.py )

# ---- Check ----
echo "== Result"
echo "python     $("$BW_VENV/bin/python" --version)  ($BW_VENV)"
"$BW_VENV/bin/pip" freeze --disable-pip-version-check | tr '\n' ' '; echo
echo "driver     $(chromedriver --version)"
echo "chrome     $(google-chrome --version)"
missing=$(ldd "$CHROMEDRIVER_DIR/chromedriver" | grep 'not found' || true)
[ -z "$missing" ] || { echo "ChromeDriver is missing libraries:"; echo "$missing"; }
cv=$(google-chrome --version | grep -oE '[0-9]+(\.[0-9]+){3}'); dv=$(chromedriver --version | grep -oE '[0-9]+(\.[0-9]+){3}' | head -1)
[ "$cv" = "$dv" ] && echo "Chrome and ChromeDriver both $cv" || { echo "Version mismatch: chrome $cv, driver $dv"; exit 1; }
echo "blackwidow $BW_HOME (commit ${BW_COMMIT:0:7}, patched)"
