# repro: EvoCrawl C1 reproduction on Kanboard 1.2.22

Scripts to reproduce the code coverage and form submission comparison of EvoCrawl (NDSS 2025) on Kanboard 1.2.22:
EvoCrawl (full), EvoCrawl without dependency tracking (`TRACK_DEPENDENCY=0`) and BlackWidow.
Each run is archived with checksums, and `analysis/` computes the metrics from the archives.

Tested on Kali (laptop) and Ubuntu 22.04 (Azure D4s_v4). Run everything from `evocrawl/`.
Tools are installed under `~/opt/evocrawl`, with versions pinned in `env.sh`.

## Setup

| Script | Purpose |
|---|---|
| `01_docker_kali.sh` / `01_host_ubuntu.sh` | Host setup (sudo). Ubuntu: Docker, Chrome libraries, 4 GB swap, pauses automatic updates (`--resume-updates` turns them back on) |
| `02_tools.sh` | Node 12.22.12 + pm2 5.4.3, Temurin JRE 11, Chrome for Testing 131, Kafka 2.8.1 |
| `03_npm.sh` | npm packages (installed versions in `npm-versions.txt`) |
| `04_mysql_kanboard.sh` | MySQL 5.7 with binlog (pinned image digest), Kanboard 1.2.22 with Xdebug coverage |
| `05_config.sh [N]` | Kanboard login URL, `ITERATIONS=N` in `crawl/monit.py` (10 minutes each) |
| `06_smoke.sh` | Checks that TestCafe with headless Chrome can log in to Kanboard |
| `bw_install.sh`, `bw_config.sh` | BlackWidow at commit `19d813c` + `bw/blackwidow.patch`, CPython 3.9, Selenium 3.141, ChromeDriver 131 |

## One run

```
bash repro/reset.sh                       # fresh Kanboard container and DB; refuses if the last run is not archived
bash repro/07_run.sh                      # EvoCrawl; BlackWidow: bash repro/bw_run.sh <hours>
bash repro/status.sh                      # progress; BlackWidow: bash repro/bw_status.sh
bash repro/stop.sh                        # after monit.py has stopped the crawlers; BlackWidow stops on its own
bash repro/archive.sh <run_dir> --rep N   # -> results/<app>-<config>-r<N>-<date>/
```

While a run is active, `snapshot.py` records the crawler and machine state every 5 minutes (queues, ESM generation,
DepMap, fitness, resources), and `watch_state.py` logs every change of the EvoCrawl state files, including the binlog
handshake file `a_flag.json`. These files are overwritten during the run and cannot be rebuilt afterwards.

## Automated campaign

`campaign.py` runs a plan file on the run machine, one run per line: `<evocrawl|nodt|bw> <rep> <hours> [pause]`.

```
tmux new-session -d -s campaign "cd ~/evocrawl && . repro/env.sh && python3 -I repro/campaign.py start plan.txt"
python3 -I repro/campaign.py status plan
python3 -I repro/campaign.py resume plan    # continue after a pause
```

For each run it sets the configuration, resets, starts the crawler, checks health every minute (`campaign_watch.py`),
stops, archives and verifies the archive. On a fatal problem (container down, disk below 5 GB, crawler gone) it stops
the crawler, archives the run with a note and stops the campaign without resetting. State is kept in
`campaign/<name>/` (`state.json`, `status.json`, `alerts.jsonl`, `campaign.log`). On another machine,
`campaign_poll.py <name>` reads this state over ssh and exits when something needs attention.

## Archive layout

```
<app>-<config>-r<N>-<date>/
  server/   coverages.tar.gz, Apache logs, mysqldump, binlog and decoded writes, settings, row counts
  client/   EvoCrawl: data/<app>, inputs_detection/data, pm2 logs; BlackWidow: run directory with logs
  run/      run.json, snapshot.*, events.jsonl, anomaly.json, git status and diff, state after reset
  metadata.json, SHA256SUMS
```

`fetch_results.sh <host>:<path>/results --all --dest results/<host>` copies archives to another machine with rsync
and verifies the checksums. Use one destination per run machine: archive names do not include the host, and
`fetch_results.sh` refuses to write into an existing directory that holds a different archive.

## Analysis

```
python3 -I repro/analysis/analyze.py results/*/kanboard-*-r[1-3]-* --marks 8h,12h --out results/analysis
```

The host of each run comes from `run.json`. `analyze.py` stops if the same run is given twice or if two runs share
a configuration and repetition number (`--allow-duplicate-reps` accepts the latter, e.g. trial runs on two hosts).

Writes `report.md`, `summary.json`, figures and CSV files with: covered PHP lines (Xdebug value > 0, with and without
`vendor/`), line overlap between configurations, Welch's t-test, successful form submissions (a POST followed by a
database write within 1 s, plus the paper's `parse.py` + `deduplicate.js` method for EvoCrawl), records created,
settings changed, ESM progress, binlog handshake latency, BlackWidow progress and resource usage.

## Differences from the original instructions

- `experiments/kanboard/Dockerfile` uses `ubuntu/apache2:2.4-22.04_beta`, because `ppa:ondrej/php` no longer serves
  Ubuntu 20.04. PHP 7.4 and Kanboard 1.2.22 are unchanged.
- Pinned versions: Node 12.22.12 with npm 6.14.16 (artifact appendix), pm2 installed globally (the scripts call `pm2`
  directly), `async` and `lodash` installed explicitly (imported by `evolutionarycrawler.js`), JRE 11 for Kafka.
- MySQL runs on a Docker network with a named volume, so Kanboard reaches it by name. Kanboard listens on
  127.0.0.1:8300 only. The `mysqld` arguments are unchanged.
- `utils-evo/login_information.json` points Kanboard to `http://localhost:8300/`.
- BlackWidow patch, with no change to the crawling logic: log in with the account from `login_information.json`,
  block the same URL keywords as EvoCrawl, disable the vulnerability detector, run headless Chrome for Testing with a
  separate profile per process.
- Coverage counts lines with value > 0. `collect.py` also counts dead code lines (value -2).

## Notes

- BlackWidow limits visits per URL path (120 GET requests, 10 form submissions). All Kanboard URLs share the path `/`,
  so it saturates within minutes.
- BlackWidow fills every field with `jAEkPot` and changes Kanboard settings such as language and timezone.
  `analyze.py` reports these changes.
- The binlog reader decodes only the latest binlog file. The ESM waits at most 10 s for it in each generation, and the
  analysis reports this latency.
