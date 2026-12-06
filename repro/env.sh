# Biến môi trường dùng chung cho các script trong repro/.
# Nạp bằng:   source repro/env.sh      (bash hoặc zsh; đứng ở thư mục evocrawl/)
# File này không cài gì, không cần sudo.

if [ -n "${ZSH_VERSION:-}" ]; then _evo_src="${(%):-%x}"; else _evo_src="${BASH_SOURCE[0]}"; fi
export EVO_ROOT="$(cd "$(dirname "$_evo_src")/.." && pwd)"   # = thư mục evocrawl/
unset _evo_src

# ---- Phiên bản cố định (để tái lập giống nhau trên laptop và cloud) ----
export NODE_VERSION=12.22.12            # theo phụ lục artifact (kèm npm 6.14.16)
export PM2_VERSION=5.4.3                # bản 5.x cuối, còn hỗ trợ Node 12 (7.x cần Node >= 18)
export CHROME_VERSION=131.0.6778.264    # Chrome for Testing; bản cuối còn chế độ headless cũ
export KAFKA_VERSION=2.8.1              # theo README
export JRE_VERSION=11.0.33.1+1          # Temurin JRE 11, chỉ dùng để chạy Kafka
# BlackWidow (cấu hình #3/#6): mã gốc SecuringWeb/BlackWidow, commit cuối (26/04/2021), không có file khai báo thư viện
export BW_COMMIT=19d813ceb3c0d84116ba50633b657c95a8fbef5f
export BW_PYTHON_VERSION=3.9.24         # CPython standalone (astral-sh/python-build-standalone)
export BW_PYTHON_BUILD=20251014         #   bản build cuối có 3.9
export SELENIUM_VERSION=3.141.0         # code dùng find_element_by_*, switch_to_alert, chrome_options= (Selenium 4 đã bỏ)
                                        # các gói còn lại khóa trong repro/bw/requirements.txt (urllib3 < 2)
                                        # ChromeDriver = đúng bản $CHROME_VERSION của Chrome for Testing

# ---- Thư mục công cụ (trong home, không đụng hệ thống) ----
export EVO_TOOLS="$HOME/opt/evocrawl"
export NODE_DIR="$EVO_TOOLS/node-v$NODE_VERSION-linux-x64"
export JRE_DIR="$EVO_TOOLS/jre-11"
export CHROME_DIR="$EVO_TOOLS/chrome-$CHROME_VERSION"
export KAFKA_DIR="$EVO_ROOT/kafka_2.13-$KAFKA_VERSION"  # start_process.sh chạy `cd kafka*/` từ evocrawl/
export CHROMEDRIVER_DIR="$EVO_TOOLS/chromedriver-$CHROME_VERSION"
export BW_PY_DIR="$EVO_TOOLS/python-$BW_PYTHON_VERSION"
export BW_VENV="$EVO_TOOLS/bw-venv"
export BW_SRC="$EVO_TOOLS/blackwidow-src"   # git clone gốc, không sửa
export BW_HOME="$EVO_TOOLS/blackwidow"      # bản đã áp repro/bw/blackwidow.patch (mẫu để chép cho mỗi tiến trình)
export BW_RUNS="$EVO_ROOT/bw-runs"          # mỗi lượt chạy một thư mục con; bw-runs/current trỏ tới lượt mới nhất
export BW_NPROC=${BW_NPROC:-2}              # paper §V.A: 2 tiến trình song song (BW_NPROC=1 để thử nhanh)
export EVO_RUNS="$EVO_ROOT/evo-runs"        # lượt EvoCrawl: run.json, snapshot, bộ ghi trạng thái; evo-runs/current = mới nhất
export RESULTS_DIR="$EVO_ROOT/results"      # archive mỗi lượt: results/<app>-<cấu hình>-r<lần>-<ngày>/
export SNAPSHOT_INTERVAL=${SNAPSHOT_INTERVAL:-300}   # giây giữa hai dòng snapshot
# Tham số Chrome thêm cho BlackWidow (bản gốc mở Chrome có giao diện; máy cloud không có màn hình).
# Ubuntu 22.04 (máy A) không cần --no-sandbox; Ubuntu 24.04 chặn user namespace nên có thể phải thêm.
export BW_CHROME_ARGS="--headless=new --window-size=1920,1080"

# ---- App và Docker ----
export APP=kanboard
export KANBOARD_PORT=8300
export DOCKER_NET=evonet                # mạng riêng: Kanboard gọi MySQL bằng tên, không cần IP 172.17.0.x
export MYSQL_CONT=mysql-test            # tên cố định: inputs_detection/c_insert.sh gọi đúng tên này
export MYSQL_VOLUME=evo-mysql-data
export MYSQL_DIGEST=sha256:0821f3a5b3ecda79885d8bd40ec353f3d2cc1bc23586f9c367dfc76493737163  # mysql:5.7-debian đã dùng trên laptop
export KANBOARD_IMAGE=kanboard_cov_image
export KANBOARD_CONT=kanboard_ins

# ---- PATH: Node 12 + pm2 + lệnh google-chrome (symlink tới Chrome for Testing) ----
case ":$PATH:" in
  *":$NODE_DIR/bin:"*) ;;
  *) export PATH="$EVO_TOOLS/bin:$NODE_DIR/bin:$PATH" ;;
esac
export JAVA_HOME="$JRE_DIR"             # script Kafka dùng $JAVA_HOME; `java` của hệ thống giữ nguyên
export NODE_OPTIONS="--max-old-space-size=5120"

# Kanboard có trả về trang đăng nhập (có #form-username, selector mà login.js dùng) không?
# Đọc hết trang rồi mới tìm: `curl | grep -q` dễ báo lỗi giả vì grep thoát sớm làm curl dính SIGPIPE (với pipefail).
kanboard_up() {
  local page
  page=$(curl -fsL "http://localhost:$KANBOARD_PORT/" 2>/dev/null) || return 1
  [[ "$page" == *form-username* ]]
}
