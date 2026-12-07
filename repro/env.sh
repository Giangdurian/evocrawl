# Shared settings for the scripts in repro/.
# Load with:  source repro/env.sh      (bash or zsh, from evocrawl/). Installs nothing.

if [ -n "${ZSH_VERSION:-}" ]; then _evo_src="${(%):-%x}"; else _evo_src="${BASH_SOURCE[0]}"; fi
export EVO_ROOT="$(cd "$(dirname "$_evo_src")/.." && pwd)"   # evocrawl/
unset _evo_src

# ---- Pinned versions ----
export NODE_VERSION=12.22.12            # artifact appendix (with npm 6.14.16)
export PM2_VERSION=5.4.3                # last 5.x, still supports Node 12 (7.x needs Node >= 18)
export CHROME_VERSION=131.0.6778.264    # Chrome for Testing; last version with the old headless mode
export KAFKA_VERSION=2.8.1              # README
export JRE_VERSION=11.0.33.1+1          # Temurin JRE 11, only for Kafka
# BlackWidow: SecuringWeb/BlackWidow, last commit (2021-04-26); the repository has no dependency list
export BW_COMMIT=19d813ceb3c0d84116ba50633b657c95a8fbef5f
export BW_PYTHON_VERSION=3.9.24         # CPython standalone (astral-sh/python-build-standalone)
export BW_PYTHON_BUILD=20251014         #   last build with 3.9
export SELENIUM_VERSION=3.141.0         # the code uses find_element_by_*, switch_to_alert, chrome_options= (removed in 4)
                                        # other packages: repro/bw/requirements.txt (urllib3 < 2)
                                        # ChromeDriver: same version as Chrome for Testing

# ---- Tool directories (under home) ----
export EVO_TOOLS="$HOME/opt/evocrawl"
export NODE_DIR="$EVO_TOOLS/node-v$NODE_VERSION-linux-x64"
export JRE_DIR="$EVO_TOOLS/jre-11"
export CHROME_DIR="$EVO_TOOLS/chrome-$CHROME_VERSION"
export KAFKA_DIR="$EVO_ROOT/kafka_2.13-$KAFKA_VERSION"  # start_process.sh runs `cd kafka*/` from evocrawl/
export CHROMEDRIVER_DIR="$EVO_TOOLS/chromedriver-$CHROME_VERSION"
export BW_PY_DIR="$EVO_TOOLS/python-$BW_PYTHON_VERSION"
export BW_VENV="$EVO_TOOLS/bw-venv"
export BW_SRC="$EVO_TOOLS/blackwidow-src"   # unmodified clone
export BW_HOME="$EVO_TOOLS/blackwidow"      # patched copy, copied again for each process
export BW_RUNS="$EVO_ROOT/bw-runs"          # one directory per run; bw-runs/current is the latest
export BW_NPROC=${BW_NPROC:-2}              # paper, Section V.A: 2 parallel processes
export EVO_RUNS="$EVO_ROOT/evo-runs"        # EvoCrawl runs: run.json, snapshots, state log; evo-runs/current is the latest
export RESULTS_DIR="$EVO_ROOT/results"      # archives: results/<app>-<config>-r<N>-<date>/
export SNAPSHOT_INTERVAL=${SNAPSHOT_INTERVAL:-300}   # seconds between snapshot rows
# Extra Chrome flags for BlackWidow (the original opens a visible window; cloud hosts have no display).
# Ubuntu 22.04 does not need --no-sandbox; Ubuntu 24.04 restricts user namespaces and may.
export BW_CHROME_ARGS="--headless=new --window-size=1920,1080"

# ---- App and Docker ----
export APP=kanboard
export KANBOARD_PORT=8300
export DOCKER_NET=evonet                # Kanboard reaches MySQL by name
export MYSQL_CONT=mysql-test            # fixed name, used by inputs_detection/c_insert.sh
export MYSQL_VOLUME=evo-mysql-data
export MYSQL_DIGEST=sha256:0821f3a5b3ecda79885d8bd40ec353f3d2cc1bc23586f9c367dfc76493737163  # mysql:5.7-debian
export KANBOARD_IMAGE=kanboard_cov_image
export KANBOARD_CONT=kanboard_ins

# ---- PATH: Node 12, pm2, google-chrome (symlink to Chrome for Testing) ----
case ":$PATH:" in
  *":$NODE_DIR/bin:"*) ;;
  *) export PATH="$EVO_TOOLS/bin:$NODE_DIR/bin:$PATH" ;;
esac
export JAVA_HOME="$JRE_DIR"             # used by the Kafka scripts; the system java is untouched
export NODE_OPTIONS="--max-old-space-size=5120"

# True if Kanboard serves its login page (#form-username, as used by login.js).
# The page is read in full first: with pipefail, `curl | grep -q` fails when grep exits early and curl gets SIGPIPE.
kanboard_up() {
  local page
  page=$(curl -fsL "http://localhost:$KANBOARD_PORT/" 2>/dev/null) || return 1
  [[ "$page" == *form-username* ]]
}
