# repro: dựng Kanboard 1.2.22, chạy EvoCrawl (cấu hình #1) và BlackWidow (cấu hình #3)

Phần BlackWidow: xem mục [BlackWidow](#blackwidow-cấu-hình-3) ở cuối file.
Reset Kanboard trước mỗi lượt (mọi crawler): `bash repro/reset.sh` — chỉ chạy được sau khi lượt trước đã archive
(xem [Quy trình mỗi lượt](#quy-trình-mỗi-lượt-snapshot--archive--chuyển-về-laptop--phân-tích--reset)).

Cấu hình #1 trong `KE_HOACH_TAI_HIEN.md` mục 4.1: EvoCrawl đầy đủ (`Crawler.sh` giữ nguyên:
`TRACK_DEPENDENCY=1`, `INPUTS_DETECTION=1`, `MODE=0`), Kanboard 1.2.22.

**Nguyên tắc:** chỉ Docker cài vào hệ thống. Node, pm2, Java, Chrome nằm trong `~/opt/evocrawl`,
Kafka nằm trong `evocrawl/`. Phiên bản cố định trong `env.sh`. Cùng bộ script dùng cho laptop và cloud.

## Thứ tự chạy (đứng ở thư mục `evocrawl/`)

| Bước | Lệnh | sudo? | Thời gian | Trạng thái (laptop Kali) |
|---|---|---|---|---|
| 1 | `bash repro/01_docker_kali.sh` (chỉ laptop Kali) | có | 2–3 phút | xong 06/12/2026 |
| 1' | `bash repro/01_host_ubuntu.sh` (máy cloud Ubuntu 22.04, thay cho bước 1) rồi `sudo reboot` nếu script báo | có | ~5–10 phút | chưa chạy |
| 2 | `bash repro/02_tools.sh` | không | ~3 phút, tải ~300 MB | xong |
| 3 | `bash repro/03_npm.sh` | không | ~1 phút (617 gói) | xong |
| 4 | `bash repro/04_mysql_kanboard.sh` | không | build ~3 phút lần đầu | xong |
| 5 | `bash repro/05_config.sh 3` (3 = chạy thử 30 phút; 48 = 8 giờ) | không | vài giây | xong (3) |
| 6 | `bash repro/06_smoke.sh` (TestCafe + Chrome đăng nhập Kanboard) | không | ~30 giây | qua |
| 7 | `bash repro/07_run.sh` | không | ~2 phút khởi động; chạy nền ITERATIONS×10 phút, sau đó monit.py chờ thêm 30 phút | đang chạy thử 30 phút |

Theo dõi: `bash repro/status.sh` (hoặc `watch -n 60 bash repro/status.sh`): tiến trình, PM, ESM (thế hệ, DepMap,
fitness), giá trị đánh dấu vào DB, file coverage, binlog, số bản ghi trong DB, RAM.

Mở terminal mới thì `source repro/env.sh` trước khi gõ `pm2`, `node`.

Quyền cho Claude Code chạy các script này nằm ở `EvoCrawl/.claude/settings.local.json` (`Bash(bash repro/*)`).

## Quy trình mỗi lượt: snapshot → archive → chuyển về laptop → phân tích → reset

Kế hoạch mục 5.3 và 6.0. Giống nhau cho mọi cấu hình (EvoCrawl, nodt, BlackWidow).

| Bước | Lệnh | Ghi chú |
|---|---|---|
| 1 | `bash repro/reset.sh` | từ chối nếu `evo-runs/current` hoặc `bw-runs/current` chưa archive (`--force` để bỏ lượt hỏng); xóa `data/<app>`, `inputs_detection/data/*`, log pm2; ghi trạng thái đầu vào `.reset_state.json` |
| 2a | `bash repro/07_run.sh` | EvoCrawl: tạo `evo-runs/<lượt>/run.json` (cờ đọc từ `Crawler.sh`, ITERATIONS, giờ dự kiến dừng, múi giờ, phiên bản), bật `snapshot.py` + `watch_state.py` chạy nền |
| 2b | `bash repro/bw_run.sh 12` | BlackWidow: `bw-runs/<lượt>/run.json`, bật `snapshot.py`; mỗi tiến trình ghi `exit_code` nếu tự thoát |
| 3 | EvoCrawl: `bash repro/stop.sh` sau khi monit.py tự dừng crawler · BW: tự dừng đúng giờ | `stop.sh` ghi `stop_sh_epoch`, dừng snapshot/bộ ghi, Kafka, Chrome sót |
| 4 | `bash repro/archive.sh <thư_mục_lượt> --rep N [--note "sự cố"]` | → `results/<app>-<cấu hình>-r<N>-<ngày>/`, có `SHA256SUMS`; ghi `<lượt>/archived` |
| 5 | (trên laptop) `bash repro/fetch_results.sh <máy>:<…>/results <tên>... \| --all [--delete-remote]` | rsync, kiểm `sha256sum -c`; file sai thì tự chép lại theo nội dung; `--all` lấy mọi archive hoàn chỉnh, bỏ qua archive đã lấy và kiểm (dấu `results/.fetched/<tên>`); chỉ xóa bản ở máy chạy khi có `--delete-remote` và đã kiểm khớp |
| 6 | `python3 -I repro/analysis/analyze.py results/<app>-*-r[1-3]-* --marks 8h,12h` | `report.md` + CSV + `F1_duong_cong.png`, `F2_phan_tach_dong.png` (cần `source repro/env.sh` để có node cho `deduplicate.js`) |

`07_run.sh` và `bw_run.sh` từ chối chạy nếu container còn file coverage của lượt trước (chưa reset).

**Dữ liệu ghi trong lúc chạy** (không ghi thì mất vĩnh viễn, kế hoạch 6.0):
- `snapshot.py` → `snapshot.csv` + `snapshot.jsonl`, mỗi `$SNAPSHOT_INTERVAL` giây (300): file coverage, binlog,
  số bản ghi, access log (request/POST/logout/5xx), RAM/CPU container và máy, ổ đĩa; EvoCrawl: pm2
  (trạng thái, restart, RAM/CPU cả cây), monit/bộ đọc/Kafka còn sống không, PM (đã thăm, hàng đợi), ESM (thế hệ, trang,
  hàng đợi, DepMap, fitness), giá trị đánh dấu, `a_flag.json`; BW: mỗi tiến trình còn sống không, RAM/CPU, bước
  get/form/event, URL GET khác nhau, lỗi, cạnh còn lại.
  Tự thoát: EvoCrawl khi pm2 hết online (kiểm 2 lần cách 20 giây) → `crawlers_stopped_epoch`; BW khi có `end_epoch`.
- `anomaly.json`: EvoCrawl dừng trước giờ dự kiến hoặc 15 phút chưa online; tiến trình BW thoát trước giờ dừng
  ("tự kết thúc" = mã thoát 0 + `graph_mathematica.txt`, ngược lại "crash" kèm cuối `stdout.log`). **Không tự chuyển
  lượt**: lịch 12 giờ giữ nguyên, sự kiện được ghi để đưa vào báo cáo.
- `watch_state.py` (EvoCrawl) → `events.jsonl`: mỗi lần `a_flag.json` đổi `waiting`/`done` (R8 = thời gian vòng đọc
  binlog so với ngưỡng 10 giây của ESM), thế hệ, trang ESM, DepMap, fitness, trang PM; kiểm mtime mỗi 0,5 giây.

**Archive** (`archive.sh`): `server/` = `coverages.tar.gz` (giữ tên file), `access.log.gz`, `error.log.gz`,
`kanboard.sql.gz` (mysqldump), `settings.tsv`, `row_counts.tsv`, `binlog.tar.gz`, `binlog_writes.tsv.gz` (binlog rút
gọn bằng `analysis/binlog_extract.py`: mỗi hàng bị ghi kèm ảnh trước/sau, trừ bảng sessions; dòng cuối `#all_tokens`
= mọi token EvoCrawl trong toàn binlog); `client/` = `data_<app>.tar.gz`, `inputs_detection_data.tar.gz` (trừ `log.txt`,
dựng lại được từ binlog), `pm2_logs.tar.gz` hoặc `bw_run.tar.gz` (trừ hồ sơ Chrome); `run/` = file của thư mục lượt +
`git_status.txt`, `git.diff`, `reset_state.json`; `metadata.json` (giờ UTC + giờ VN, máy, phiên bản, git, sự cố,
dữ liệu thiếu). Ghi vào `<tên>.partial` rồi mới đổi tên. `--from-saved DIR`: dữ liệu server đã lưu tay; binlog giải mã
trong container dùng một lần từ image MySQL có sẵn (`--pull never --network none`).

**Phân tích** (`analysis/analyze.py` + `analysis/runs.py`): đủ R1–R11, F1, F2. Mốc tính từ request đầu tiên; lượt ngắn
hơn mốc không được tính ở mốc đó. R2 tính cả hợp các lượt lẫn theo cặp lượt; R3 Welch khi mỗi bên ≥ 2 lượt; R4 phía server
(mọi cấu hình) + cách của paper (EvoCrawl) với 2 bộ insertions; R7 dựng từ `ev.log` (có giờ) + snapshot (hoặc
`status_trace.txt` cho lượt cũ). Phần đọc coverage lưu cache trong `<archive>/analysis_cache/` (~5 giây cho 30 phút).

Đã kiểm trên hai lượt thử (06/12/2026): `results/kanboard-evocrawl-r0-20261206` (archive trực tiếp từ container, trước
mọi reset), `results/kanboard-bw-r0-20261206` (`--from-saved`), phân tích ở `results/analysis-kanboard-r0-thu30phut/`.
Ra lại đúng các số đã đếm tay (8301 / 6205 dòng; A\B 2238, A∩B 6063, B\A 142; form 7 / 6). Đã thử thêm: phát hiện
BW tự kết thúc / crash, R8 với chuỗi sự kiện giả, fetch (chép, phát hiện file hỏng, xóa nguồn), `07_run.sh` /
`bw_run.sh` từ chối khi chưa reset.

**Chạy thử trọn quy trình (06/12/2026 20:26 → 20:50, `results/smoke/`):** reset → EvoCrawl 10 phút (`05_config.sh 1`)
→ snapshot tự thoát khi pm2 dừng → `stop.sh` → archive → reset → BW 6 phút → tự dừng đúng giờ (2 tiến trình tự thoát,
mã 0, không Chrome sót) → archive → `analyze.py`: đủ R1–R11, R6 lấy giá trị đầu từ `.reset_state.json`, R7/R10 từ
snapshot, R8 từ `events.jsonl`. Ghi nhận:
- ESM chỉ nhờ đọc binlog **một lần mỗi thế hệ** (không phải mỗi chuỗi) → R8 ≈ số thế hệ (12 giờ ~140 vòng, suy luận).
  Vòng `waiting → done` đầu tiên là bộ đọc tự ghi lúc khởi động → `runs.py` bỏ các vòng trước khi ESM có trang đầu tiên.
- Bản snapshot lúc đó kiểm pm2 mỗi 5 phút nên `crawlers_stopped_epoch` trễ ~3 phút; đã sửa: kiểm nhẹ mỗi 30 giây
  (pgrep `simCrawler.sh` / `evoCrawler.sh`), áp dụng từ lượt sau. Thời lượng crawl trong phân tích lấy từ request
  đầu/cuối nên không bị ảnh hưởng.

**Chạy thử trên máy A (Azure D4s_v4, 06/12/2026 14:48 → 15:10 UTC; trên laptop ở `results/smoke-a/`):** cùng quy trình
(reset → EvoCrawl 10 phút → stop → archive → reset → BW 6 phút → archive), chạy liền bằng một script tạm ngoài repo;
`fetch_results.sh evoa:evocrawl/results/smoke --all` OK; phân tích với múi giờ +0000 ra đúng giờ VN. Ghi nhận:
- EvoCrawl 6185 / BW 5133 dòng ở phút 5 (laptop 6176 / 5412). Máy A gửi ít request hơn laptop trong cùng thời gian
  (EvoCrawl 1080 so với 1387, BW 309 so với 508) → số liệu máy A không so trực tiếp với laptop, chỉ so trong máy A.
- RAM máy đỉnh 3,1 GB / 15,6 GB, CPU trung bình 20% (EvoCrawl) và 48% (BW); R8: 1 vòng, 1 giây; không có bất thường.
- BW đổi 14 cài đặt (laptop: 7), có cả ngôn ngữ (`id_ID`), múi giờ, `api_token`, `webhook_token`.
- Lộ lỗi `stop.sh` trả mã 141 (xem Nhật ký lỗi) khi gọi từ script có `set -e`.

## Khác với README gốc (và lý do)

| Chỗ | README gốc | Ở đây | Lý do |
|---|---|---|---|
| `experiments/kanboard/Dockerfile` | `FROM ubuntu/apache2:2.4-20.04_beta` | `2.4-22.04_beta` + `DEBIAN_FRONTEND=noninteractive` | `ppa:ondrej/php` đã bỏ Ubuntu 20.04 (0 gói, kiểm 06/12/2026), 22.04 vẫn có `php7.4-*`. Vẫn PHP 7.4, Kanboard 1.2.22 |
| Node | `n stable` (bản mới nhất) | 12.22.12 | Theo phụ lục artifact (Node 12.22.12, npm 6.14.16) |
| pm2 | `npm install pm2` (cục bộ) | `npm install -g pm2@5.4.3` | `Crawler.sh`, `monit.py` gọi lệnh `pm2` trực tiếp; cài cục bộ thì không có trong PATH |
| Gói npm | không có `async`, `lodash` | cài thêm | `evolutionarycrawler.js` L17–18 import trực tiếp |
| Java | `openjdk-8-jre` | Temurin JRE 11 trong `~/opt` | Kafka 2.8.1 hỗ trợ 8/11; Kali có Java 25 |
| Trình duyệt | (không nói) | Chrome for Testing 131 + symlink `google-chrome` | TestCafe gọi alias `chrome`; Ubuntu 24.04 chỉ có chromium dạng snap |
| MySQL | `--network bridge`, bind `mysql_storage/` | mạng riêng `evonet`, volume `evo-mysql-data` | Kanboard gọi MySQL bằng tên; reset dễ. Tham số `mysqld` giữ nguyên |
| `config.php` | `DB_HOSTNAME` = IP 172.17.0.x | `mysql-test` | IP có thể đổi sau reset |
| Cổng Kanboard | `-p 8300:80` | `-p 127.0.0.1:8300:80` | Không lộ admin/admin ra mạng |
| Đọc binlog | điền mật khẩu sudo vào `c_insert.sh` | không cần | `c_insert.sh` thực ra gọi `docker exec mysql-test`; chỉ cần quyền nhóm docker |
| Container MySQL | (không nói) | tạo `/home/data` | `docker_log_convert.sh` ghi ra `/home/data/log.txt` |
| `login_information.json` | `evocrawl-test.csl.toronto.edu:8300` | `localhost:8300` | URL máy của tác giả |
| `monit.py` | `ITERATIONS=143` (~24h) | 3 (thử) / 48 (8h) | Theo kế hoạch |

## Trên máy cloud Ubuntu 22.04 (máy A, Azure) cần làm khác

- Lấy code: `git clone` fork (public, không cần đăng nhập) vào `~/evocrawl`; mọi lệnh vẫn đứng ở thư mục đó.
- Bước 1 dùng `01_host_ubuntu.sh` thay cho `01_docker_kali.sh`:
  - tạm dừng tự cập nhật (apt-daily, apt-daily-upgrade, snap refresh) suốt đợt chạy, vì cập nhật tự động có thể
    khởi động lại containerd/dockerd giữa lượt; xong cả đợt thì `bash repro/01_host_ubuntu.sh --resume-updates`;
  - `apt full-upgrade` một lần trước khi chạy (giữ file cấu hình đang có);
  - thư viện hệ thống cho Chrome for Testing (theo `deb.deps` trong gói Chrome 131);
  - Docker của Ubuntu (Docker thường, không rootless), `live-restore` + giới hạn log container trong `/etc/docker/daemon.json`;
  - swap 4 GB, `vm.swappiness=10` (máy 16 GB, không có swap: tránh bị giết vì hết RAM giữa lượt).
- Image MySQL kéo theo digest (`MYSQL_DIGEST` trong `env.sh`) để giống hệt laptop. Image Kanboard build lại trên máy;
  `metadata.json` của mỗi archive ghi id image, digest MySQL, bản PHP/Xdebug để so.
- Giờ hệ thống giữ UTC: `run.json` ghi `tz_offset`, phần phân tích tự đổi giờ.
- Ubuntu 22.04 không chặn user namespace nên Chrome không cần `--no-sandbox` (24.04 thì có thể cần).
- Máy dùng chung là node Kubernetes (Ubuntu 24.04): không chạy ở đó khi chưa có chủ máy đồng ý; nếu chạy thì cần
  Docker rootless và giới hạn RAM cho cả cụm crawler.

## Nhật ký lỗi gặp phải

- 06/12/2026: phát hiện trước (chưa build) Dockerfile Kanboard sẽ lỗi do PPA bỏ Ubuntu 20.04 → đã sửa. Build OK.
- 06/12/2026: `npm ls` trả mã 1 vì không có `package.json` (báo "extraneous" cho gói con) → bỏ qua mã lỗi, không phải lỗi thật.
- 06/12/2026: kiểm tra `curl | grep -q` trong script báo lỗi giả (grep thoát sớm → curl SIGPIPE → `pipefail`)
  → thay bằng hàm `kanboard_up` trong `env.sh` (đọc hết trang rồi mới tìm).
- 06/12/2026 (máy A): `stop.sh` trả mã 141 dù đã dừng xong (`status.sh | head -4`: `head` đóng ống → SIGPIPE, cộng `pipefail`)
  → thêm `|| true`. Chỉ lộ ra khi gọi `stop.sh` từ script khác có `set -e`.
- Cảnh báo vô hại khi chạy: Babel in nhiều dòng `"loose" option ...` (gói con Babel bản mới); npm báo
  `node-releases`, `proxy-agent` muốn Node mới hơn (chỉ là dữ liệu / tính năng pm2 không dùng);
  `rm: cannot remove '/tmp/kafka-logs/*'` ở lần chạy đầu (chưa có log Kafka cũ).
- `inputs_detection/data/a_insertions.json` có vài mục như `swo`, `sho`, `eop`: bộ đọc tìm tiền tố của cả 9 app
  nên khớp nhầm chữ có sẵn trong DB ("show"...). Giá trị thật của Kanboard có dạng `ska…` (PM) / `eka…` (ESM).
- `pm2 ls` báo RAM ~3 MB mỗi tiến trình vì chỉ đo vỏ bash; `status.sh` cộng RAM cả cây (node + Chrome).

## Ghi chú cho bước thu kết quả (đã làm trong `analysis/`)

- `collect.py` (trong container, `/var/www/codecoverage`) cần tham số tên app: `python3 collect.py kanboard`
  (README gốc ghi thiếu). Kết quả: `global_coverage.json` = {file: {dòng: số request chạm}}, chỉ lấy file dưới `/var/www/html`.
- `collect.py` chỉ bỏ dòng có giá trị `-1` (chưa chạy). Xdebug bật `XDEBUG_CC_DEAD_CODE` nên dòng "code chết" có giá trị `-2`
  cũng bị tính là đã phủ → nên tự đếm lại chỉ dòng có giá trị `> 0` khi so sánh. Kiểm trên lượt thử BlackWidow
  (3292 file): không có giá trị -2 nào, hai cách đếm ra cùng 6205 dòng. Vẫn nên kiểm lại trên dữ liệu EvoCrawl.
- Mỗi request (kể cả `curl` kiểm tra và bài smoke test) đều sinh file coverage → reset container trước mỗi lượt đo thật.

## Kết quả chạy thử 30 phút (laptop, 06/12/2026)

- Sau ~2 phút: PM đăng nhập được, đã thăm 13 trang; ESM thế hệ 1, DepMap 5 → 20 phần tử, fitness max 140;
  file coverage và binlog tăng; PM tạo được 2 project (`ska499940`, `ska513561`).
- Sau ~12 phút: PM 65 trang; ESM thế hệ 2 (vẫn trang gốc, mỗi thế hệ ~5 phút), DepMap 11 → 50; 12 giá trị `ska…` vào DB;
  9 project; 1518 file coverage; restart = 0.
- **Cần theo dõi khi chạy 8 giờ:** binlog tăng ~30 MB / 12 phút (Kanboard lưu session trong MySQL, mỗi request ghi 1 dòng,
  binlog dạng ROW). Mỗi thế hệ `c_insert.sh` giải mã *cả* file binlog hiện tại ra `log.txt` rồi Python quét lại từ đầu,
  trong khi ESM chỉ chờ tối đa 10 giây (evolutionarycrawler.js L677-692) → về sau phản hồi DB có thể trễ/cũ.
  Đo: thời gian giữa hai lần `a_flag.json` đổi trạng thái, kích thước `log.txt` theo giờ.
- **Kết thúc (30 phút, 16:14 → 16:44):** monit.py tự dừng 2 crawler, restart = 0 suốt lượt.

  | Chỉ số | Giá trị |
  |---|---|
  | PM: trang đã thăm / hàng đợi | 160 / 571 |
  | ESM: trang đã xử lý xong | 1 (trang gốc), đang ở trang thứ 2 (`ProjectCreationController&action=create`), thế hệ 2 |
  | ESM: fitness cao nhất | 160 |
  | Giá trị đánh dấu vào DB | PM `ska…` 25, ESM `eka…` 7 |
  | Bản ghi tạo ra | 14 project (9 `ska…` của PM, 5 `eka…` của ESM), 0 task |
  | File coverage | 4070 |
  | Binlog / `log.txt` giải mã | 138 MB / 109 MB (lần đọc cuối: Python quét ~4 s, chưa tính giải mã) |
  | RAM lúc chạy | PM ~850 MB, ESM ~200 MB (cả cây tiến trình) |

  Nhận xét: mỗi trang ESM cần 6 thế hệ × ~5 phút ≈ 30 phút → 8 giờ chỉ đủ cho ~15 trang. Chưa có task nào
  (case study của paper "chỉ EvoCrawl tạo được task" cần chạy lâu hơn).

Dừng các tiến trình nền sau lượt chạy: `bash repro/stop.sh` (giữ container và dữ liệu; `--containers` để dừng luôn container).

---

## BlackWidow (cấu hình #3)

Mã gốc: <https://github.com/SecuringWeb/BlackWidow>, commit `19d813c` (26/04/2021, commit cuối). Repo chỉ có 3 file
Python chính, README 2 dòng, **không có file khai báo thư viện, không có cấu hình** (không có chỗ khai báo đăng nhập,
từ khóa chặn, tắt bộ dò lỗ hổng, giới hạn thời gian). Paper EvoCrawl §V.A dùng bản gốc (không sửa logic crawl),
2 tiến trình song song, đăng nhập khai báo tay, chặn cùng từ khóa, không bấm logout, tắt bộ dò lỗ hổng.

### Thứ tự chạy (đứng ở thư mục `evocrawl/`, không cần sudo)

| Bước | Lệnh | Việc làm | Thời gian |
|---|---|---|---|
| 1 | `bash repro/bw_install.sh` | CPython 3.9.24 standalone, venv `~/opt/evocrawl/bw-venv`, ChromeDriver 131.0.6778.264, clone + vá BlackWidow | ~1 phút, tải ~50 MB |
| 2 | `bash repro/bw_config.sh` | sinh `bw-runs/config-kanboard.json` từ `utils-evo/login_information.json` | vài giây |
| 3 | `bash repro/reset.sh` | đưa Kanboard về trạng thái ban đầu | ~30 giây |
| 4 | `bash repro/bw_run.sh 12` | chạy 2 tiến trình, tự dừng sau 12 giờ (`0.5` = 30 phút; `BW_NPROC=1` để thử 1 tiến trình) | |
| | `bash repro/bw_status.sh` | tiến độ từng tiến trình (từ log BlackWidow) + chỉ số phía server | |
| | `bash repro/bw_stop.sh` | dừng sớm (ghi `0` vào `run.flag`, chờ 120 s, tắt cả nhóm tiến trình) | |

Mỗi lượt nằm trong `bw-runs/<ngày-giờ>/` (`bw-runs/current` trỏ tới lượt mới nhất): `run.json` (giờ bắt đầu,
hạn dừng, phiên bản, sha256 bản vá), `config.json`, `stop.log`, `end_epoch`, và `p1/`, `p2/` (bản sao BlackWidow
riêng của từng tiến trình: `logs/crawl-*.log`, `stdout.log`, `run.flag`, `chrome-profile/`).

### Phiên bản (khóa trong `env.sh` và `repro/bw/requirements.txt`)

| Thành phần | Bản | Vì sao |
|---|---|---|
| Python | CPython 3.9.24 standalone (python-build-standalone 20251014) | Repo không ghi; code năm 2021. Bản standalone chạy giống nhau trên laptop và cloud, không cần `python3-venv` của hệ thống |
| Selenium | 3.141.0 | Code dùng `find_element_by_*`, `switch_to_alert()`, `webdriver.Chrome(chrome_options=...)`, Selenium 4 đã bỏ |
| urllib3 | 1.26.20 | Selenium 3.141 hỏng với urllib3 2.x |
| tldextract | 3.1.2 | Chỉ được import, không dùng (không tải gì từ mạng) |
| ChromeDriver | 131.0.6778.264 | Khớp Chrome for Testing đang dùng cho EvoCrawl |

### Bản vá `repro/bw/blackwidow.patch` (44 dòng thêm, không xóa dòng nào)

Áp lên commit `19d813c` bằng `bw_install.sh`. Bản gốc không sửa nằm ở `~/opt/evocrawl/blackwidow-src`.
Không đụng tới: đồ thị điều hướng, cách chọn bước tiếp theo (`next_unvisited_edge`, `linkrank`, giai đoạn 100 GET đầu),
cách trích link/form/sự kiện, giá trị điền form (`set_standard_values`), `random.seed(6)`.
Mọi thay đổi đọc từ file JSON qua biến `BW_CONFIG`; không có biến này thì chạy y như bản gốc.

| Chỗ sửa | Thay đổi | Lý do |
|---|---|---|
| `Functions.py`: thêm `repro_config()`, `repro_set_login()` | đọc cấu hình; điền tài khoản vào form đăng nhập | Bản gốc tự tìm form có ô mật khẩu (≤10 ô) và điền `jAEkPot`/`jAEkPot` → không đăng nhập được. Paper khai báo tài khoản thủ công. Dùng `crawler`/`password` (= admin/admin) như EvoCrawl MODE=0. Chỉ áp cho form mà `find_login_form()` tìm ra |
| `Functions.py` `allow_edge()` | `blacklisted_terms.extend(...)` = `heavy_pages` + `logout_keywords` (60 từ sau khi bỏ trùng) | Đúng chỗ code chừa sẵn (có chú thích ví dụ `extend(["logout"])`). So khớp chuỗi con, phân biệt hoa thường, giống `check_url_keywords` của EvoCrawl |
| `Classes.py` login block | gọi `repro_set_login()` | như trên |
| `Classes.py` `path_attack_form`, `attack_ui_form`, `track_form`, `attack` | trả về ngay khi `disable_detector` | Tắt bộ dò lỗ hổng: payload XSS vào form/ô nhập, theo dõi chuỗi đánh dấu (kết quả chỉ dùng để quyết định tấn công, không thêm gì vào đồ thị điều hướng), vòng tấn công sau khi crawl xong. Các bước chỉ đọc DOM tìm dấu XSS giữ nguyên (vô hại) |
| `crawl.py` | thêm `--headless=new --window-size=1920,1080`, `binary_location` = Chrome for Testing, `--user-data-dir=<thư mục tiến trình>/chrome-profile` | Bản gốc mở Chrome có giao diện; cloud không có màn hình. ChromeDriver không tìm Chrome theo PATH. Hồ sơ riêng để nhận ra và dọn Chrome của từng lượt |

### Điểm cần biết về BlackWidow (đã kiểm trong code)

- **Đăng nhập:** mỗi trang đều kiểm có form đăng nhập không; có thì điền và submit → mất phiên thì tự đăng nhập lại.
- **Chặn URL chỉ áp cho link, form, iframe.** Sự kiện JS (click vào phần tử) không có URL đích nên không chặn được →
  theo dõi số request `action=logout` trong access log (`server_metrics.sh` in ra).
- **Giá trị điền form:** text/textarea/password = `jAEkPot` (ô có sẵn số → `1`, ô tên `email` → `jaekpot@localhost.com`),
  email = `jaekpot@localhost.com`, number = `1`, select = lựa chọn đầu, tích mọi checkbox (thêm 1 biến thể không tích),
  radio đầu tiên, file = `jaekpot.jpg`, hidden giữ nguyên; ô nhập ngoài form = `jAEkPotUI`; sự kiện input/change = `jAEkPot`.
  → **Mọi ô cùng một văn bản** (khớp paper) → chỉ đếm form submit được bằng phương pháp phía server (kế hoạch mục 6.3).
- **Dừng:** `run.flag` = `0` → thoát sau bước đang làm. `2`/`3` làm nó đứng chờ Enter → không bao giờ ghi. Nó không
  đóng Chrome/chromedriver khi thoát → `bw_stop.sh` tắt cả nhóm tiến trình (mỗi tiến trình chạy bằng `setsid`).
- **`random.seed(6)` cố định** → 2 tiến trình đưa ra cùng chuỗi lựa chọn, đi trùng nhiều URL (`bw_status.sh` in dòng "Trùng").
  Giữ nguyên như bản gốc.
- **Không lưu đồ thị ra đĩa, không tự khởi động lại.** Tiến độ chỉ đọc được từ log. Nếu Chrome chết, vòng lặp ngoài
  bắt lỗi và lặp tiếp → `bw_status.sh` đếm "lỗi vòng ngoài" và "dòng cuối cách … s" để phát hiện.
- Log mức DEBUG, mỗi lần kiểm một link ghi một dòng → theo dõi dung lượng log khi chạy 12 giờ.

### Nhật ký lỗi (BlackWidow)

- 06/12/2026: `bw_run.sh` bản đầu viết `cd "$d" && lệnh &` → dấu `&` đưa cả `cd` xuống nền, file `pid` bị ghi ra
  `evocrawl/` → đã sửa. `BW_NPROC=1` bị `env.sh` ghi đè → đổi thành `${BW_NPROC:-2}`.
- Khi điền form, log có `Could not fill in form ... element not interactable` (ô bị ẩn): hành vi sẵn có của BlackWidow.
- 06/12/2026: `stop.sh` không dọn Chrome headless của TestCafe (mồ côi sau `pm2 kill`, ~2 GB RAM, sống từ lượt
  EvoCrawl tới tận lúc thử BlackWidow) → đã thêm bước tắt Chrome có hồ sơ `/tmp/testcafe/chrome-profile*`.

### Kết quả chạy thử 30 phút (laptop, 06/12/2026 17:57 → 18:27, 2 tiến trình, sau `reset.sh`)

| Chỉ số | p1 | p2 |
|---|---|---|
| Còn chạy tới hết / crash | tới hết, tự thoát khi hết giờ | như p1 |
| Đăng nhập | 1 lần (đầu lượt), không mất phiên | như p1 |
| Bước đã đi (get / form / event) | 930 (219 / 10 / 701) | 847 (219 / 10 / 618) |
| URL GET khác nhau | 71 | 67 (hợp 73, trùng 65) |
| Lỗi trong log | 25 (`element not interactable` khi điền form), 0 lỗi vòng ngoài | 20, 0 |
| RAM cả cây (python + chromedriver + Chrome) | 1,24–1,37 GB | 1,30–1,34 GB |
| CPU | ~100% (1 lõi), có lúc 33–50% | ~100% |
| Log | 20 MB | 19 MB |

Phía server (cả 2 tiến trình): 3292 file coverage (267 MB), **6205 dòng PHP đã chạy** (580 trong `vendor/`, 498 file),
binlog 194 MB, access log 3312 request, **331 POST** (đều 302), **0 logout**, 0 lỗi 5xx. DB: **1 project** (`jAEkPot`),
0 task. Không có dòng nào mang giá trị -2 trong file coverage → cách đếm của `collect.py` (khác -1) ra cùng số với
đếm dòng `> 0` (đã kiểm trên dữ liệu này).

Phát hiện quan trọng (đã kiểm trong code và log):

- **BlackWidow gần như "bão hòa" sau ~10 phút trên Kanboard.** `check_edge()` giới hạn **120 lượt GET và 10 lần
  submit form cho mỗi *đường dẫn* URL** (`urlparse(url).path`). Mọi URL Kanboard có cùng đường dẫn `/`
  (`/?controller=...`) → sau 100 GET đầu + 120 GET (sau `RESET`) = 219 GET, mọi GET bị loại (~1900 lần mỗi tiến trình);
  sau 10 form, mọi form bị loại. Phần còn lại là sự kiện JS. Đây là logic gốc → giữ nguyên. Khớp paper: Kanboard là
  app EvoCrawl hơn BlackWidow nhiều nhất (+192%; Bảng VII: BW 24 giờ phủ 5246 + 4 = 5250 dòng).
- **328/331 POST là `ConfigController&action=save`** (trang cài đặt), sinh ra do click nút "Save" (sự kiện) và form.
  BlackWidow đổi 6 cài đặt thành `jAEkPot`: `application_url` (`jAEkPot/`), `application_stylesheet`, `board_columns`
  (cột mặc định cho project mới), `project_categories`, `mail_sender_address`, `webhook_url`. ConfigController
  **không có** trong `heavy_pages` lẫn danh sách ở Phụ lục paper → đúng thiết lập paper, nhưng làm trạng thái app lệch đi
  trong lượt chạy (EvoCrawl cũng có thể vào trang này).
- **Văn bản điền form:** trong DB chỉ thấy `jAEkPot` (project + 6 cài đặt; binlog 669 lần) → xác nhận mọi ô cùng một
  văn bản → đếm form bằng phương pháp phía server (mục 6.3).
- **Dung lượng cho lượt 12 giờ (ước lượng tuyến tính, cần kiểm):** coverage ~6,4 GB, binlog ~4,6 GB, log BlackWidow
  ~0,5 GB/tiến trình → nén khi lưu trữ (JSON nén tốt).

### So sánh 30 phút EvoCrawl và BlackWidow (06/12/2026)

Bảng đầy đủ: `results/trials/compare-30m.md`. Tóm tắt: EvoCrawl 8301 dòng, BlackWidow 6205 (+34%;
A\B 2238, A∩B 6063, B\A 142). Độ phủ BlackWidow đứng yên từ phút 15, EvoCrawl vẫn tăng tới phút 30.
Form thành công (phía server): 7 so với 6. Chưa crawler nào tạo được task.

**Sửa lại (06/12/2026 20:2x):** con số "5 form theo cách của paper" ở trên tính bằng token có trong **toàn bộ** binlog.
Chạy đúng quy trình paper (`parse.py` + `deduplicate.js` với `a_insertions.json` của bộ đọc) ra **2**: 3 form cài đặt
(email, application, project) được submit ở phút 29–30, sau vòng đọc binlog cuối của ESM, nên bộ đọc không thấy token.
`analyze.py` báo cả hai con số.

Script phân tích (dùng cho mọi lượt, chỉ đọc dữ liệu đã lưu; quy trình đầy đủ ở mục Quy trình mỗi lượt):
- `repro/analysis/cov_compare.py A.tar.gz B.tar.gz --names X,Y --minutes N`: số dòng, đường tăng theo thời gian, A\B / A∩B / B\A.
- `repro/analysis/forms_server.py access.log.gz binlog_writes.tsv.gz [--start EPOCH --minutes N]`: form thành công theo
  phương pháp phía server (mục 6.3); `binlog_writes.tsv.gz` có sẵn trong archive (hoặc
  `mysqlbinlog --base64-output=decode-rows -v mysql-bin.0* | python3 -I repro/analysis/binlog_extract.py --app kanboard`).
- `repro/analysis/sqldump.py kanboard.sql.gz --counts | --table settings --cols option,value`: đọc mysqldump không cần MySQL.
- `repro/analysis/analyze.py` (+ `runs.py`): đủ R1–R11, F1, F2 cho nhiều lượt.
