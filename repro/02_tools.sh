#!/usr/bin/env bash
# Bước 2: cài công cụ vào $EVO_TOOLS (= ~/opt/evocrawl). KHÔNG cần sudo, không sửa file cấu hình shell.
#   - Node 12.22.12 (kèm npm 6.14.16) + pm2 (global, nằm trong thư mục Node)
#   - JRE 11 (chỉ dùng cho Kafka)
#   - Chrome for Testing bản cố định + symlink tên `google-chrome` (TestCafe tìm trình duyệt theo tên này)
#   - Kafka 2.8.1, giải nén vào evocrawl/
# Chạy lại được nhiều lần: thứ gì đã có thì bỏ qua.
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

# ---- Node 12 ----
if [ ! -x "$NODE_DIR/bin/node" ]; then
  echo ">> Node $NODE_VERSION"
  f="$DL/node-v$NODE_VERSION-linux-x64.tar.xz"
  base="https://nodejs.org/dist/v$NODE_VERSION"
  dl "$base/node-v$NODE_VERSION-linux-x64.tar.xz" "$f"
  sum=$(curl -fsSL "$base/SHASUMS256.txt" | awk -v n="node-v$NODE_VERSION-linux-x64.tar.xz" '$2==n{print $1}')
  echo "$sum  $f" | sha256sum -c -
  tar -xJf "$f" -C "$EVO_TOOLS"
fi

# ---- pm2 (Crawler.sh và monit.py gọi lệnh `pm2` trực tiếp nên phải cài global) ----
if [ ! -x "$NODE_DIR/bin/pm2" ]; then
  echo ">> pm2 $PM2_VERSION"
  npm install -g --no-fund --no-audit "pm2@$PM2_VERSION"
fi

# ---- JRE 11 cho Kafka ----
if [ ! -x "$JRE_DIR/bin/java" ]; then
  echo ">> JRE $JRE_VERSION"
  f="$DL/OpenJDK11U-jre_x64_linux_hotspot_11.0.33.1_1.tar.gz"
  dl "https://github.com/adoptium/temurin11-binaries/releases/download/jdk-11.0.33.1%2B1/OpenJDK11U-jre_x64_linux_hotspot_11.0.33.1_1.tar.gz" "$f"
  echo "e32167b352a56497b0ac401409321c00948e0a4131d9d1f92abf0f901e7bf62d  $f" | sha256sum -c -
  mkdir -p "$JRE_DIR"
  tar -xzf "$f" -C "$JRE_DIR" --strip-components=1
fi

# ---- Chrome for Testing ----
if [ ! -x "$CHROME_DIR/chrome" ]; then
  echo ">> Chrome for Testing $CHROME_VERSION"
  f="$DL/chrome-linux64-$CHROME_VERSION.zip"
  dl "https://storage.googleapis.com/chrome-for-testing-public/$CHROME_VERSION/linux64/chrome-linux64.zip" "$f"
  rm -rf "$CHROME_DIR.tmp" && mkdir -p "$CHROME_DIR.tmp"
  unzip -q "$f" -d "$CHROME_DIR.tmp"
  mv "$CHROME_DIR.tmp/chrome-linux64" "$CHROME_DIR" && rmdir "$CHROME_DIR.tmp"
fi
ln -sfn "$CHROME_DIR/chrome" "$EVO_TOOLS/bin/google-chrome"

# ---- Kafka 2.8.1 ----
if [ ! -x "$KAFKA_DIR/bin/kafka-server-start.sh" ]; then
  echo ">> Kafka $KAFKA_VERSION"
  url="https://archive.apache.org/dist/kafka/$KAFKA_VERSION/kafka_2.13-$KAFKA_VERSION.tgz"
  f="$DL/kafka_2.13-$KAFKA_VERSION.tgz"
  dl "$url" "$f"
  # File .sha512 của Apache có dạng "tên: HEX HEX ..." (nhiều dòng, chữ hoa)
  want=$(curl -fsSL "$url.sha512" | tr -d ' \r\n' | cut -d: -f2 | tr 'A-F' 'a-f')
  got=$(sha512sum "$f" | cut -d' ' -f1)
  [ "$want" = "$got" ] || { echo "SAI SHA512 của Kafka"; exit 1; }
  tar -xzf "$f" -C "$EVO_ROOT"
fi

# ---- Kiểm tra ----
echo "== Kết quả"
echo "node   $(node -v)   npm $(npm -v)   pm2 $(pm2 -v 2>/dev/null | tail -1)"
echo "java   $("$JAVA_HOME/bin/java" -version 2>&1 | head -1)"
missing=$(ldd "$CHROME_DIR/chrome" | grep 'not found' || true)
[ -z "$missing" ] && echo "chrome $(google-chrome --version)" || { echo "Chrome THIẾU thư viện:"; echo "$missing"; }
echo "kafka  $(ls -d "$KAFKA_DIR")"
