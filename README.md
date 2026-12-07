# Nightshift Lite

[![tests](https://github.com/UtkuBuba/nightshift-lite/actions/workflows/test.yml/badge.svg)](https://github.com/UtkuBuba/nightshift-lite/actions/workflows/test.yml)
[![license: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

**Know when your node stops, falls behind or fills its disk, before the reward program notices.**

A single Python file (standard library only) and a systemd timer. Checks your node every few minutes and sends a push notification to your
phone through [ntfy](https://ntfy.sh) when something goes wrong, and once more when it recovers. MIT licensed, no
signup, no telemetry.

![demo](docs/demo.gif)

## Lite or Pro?

| | Lite (this repo, free, MIT) | Pro (closed source, licensed) |
|---|---|---|
| Service / container is running (systemd, Docker) | ✅ | ✅ |
| Block height is moving and not behind a public RPC (Cosmos/CometBFT, EVM) | ✅ | ✅ |
| Disk full warning | ✅ | ✅ |
| Push alerts to ntfy, plus one recovery message | ✅ | ✅ |
| Alert only after 2 failed checks (no 3 a.m. flaps) | – | ✅ |
| Substrate, Ethereum beacon, any JSON endpoint, any script (Nagios exit codes) | – | ✅ |
| Validator checks: voting power, missed signatures in sampled blocks | – | ✅ |
| Peers, catching-up, stall timer, CPU load | – | ✅ |
| Telegram, Discord, webhook; several channels at once; quiet hours | – | ✅ |
| Redaction: IPs and secrets never leave the server in an alert | – | ✅ |
| Event history and `inbox`: a night of flaps folded into one line | – | ✅ |
| **Selfcheck:** disabled timers, sandbox write failures, dead alert channels | – | ✅ |
| **Crash-loop detection** for every systemd unit on the box | – | ✅ |
| Dead-man's switch heartbeat (alert even if the whole server dies) | – | ✅ |
| **Safe auto-update:** backup, node key must stay byte-identical, height must move, else rollback | – | ✅ |
| **Startup tracking:** "healthy" means the height moves again after an update or reboot | – | ✅ |
| **Planned night reboots** for kernel updates, never while a validator is busy, post-boot report | – | ✅ |
| **Radar:** mandatory-upgrade deadlines for your chains, new testnets that fit your server | – | ✅ |
| AI incident analysis with your own Anthropic API key | – | ✅ |
| Several servers on one license (Farm) | – | ✅ |
| Weekly report | – | coming |

Lite has 4 of the 20 shipping feature rows above (20%), by design: enough to never miss an outage on a small setup. Pro is for
people running many nodes who want the failures that make no noise caught too.
**Pro: $9/month for one server, $24/month for up to five.** → <https://nightshift-ops.ahmetutkubayri.workers.dev>

## Install (2 minutes)

```bash
curl -fsSLO https://github.com/UtkuBuba/nightshift-lite/releases/latest/download/nightshift-lite.py
curl -fsSLO https://github.com/UtkuBuba/nightshift-lite/releases/latest/download/SHA256SUMS && sha256sum -c --ignore-missing SHA256SUMS
sudo python3 nightshift-lite.py install      # writes /etc/nightshift-lite.toml and a 5-minute systemd timer
sudo nano /etc/nightshift-lite.toml          # your nodes and your ntfy topic
nightshift-lite check --test                 # one check now + a test notification
```

Needs Python 3.10+ (on 3.10 also `sudo apt install python3-tomli`). Install the [ntfy app](https://ntfy.sh) on your
phone and subscribe to the topic you put in the config.

```toml
ntfy_topic = "pick-a-long-random-topic-name"

[[node]]
name = "cosmos-testnet"
service = "gaiad"                                    # systemd unit (or docker = "container-name")
cosmos_rpc = "http://127.0.0.1:26657"
reference_rpc = "https://rpc.example-public.net"     # alert if we fall more than max_lag blocks behind
max_lag = 20

[[node]]
name = "base-node"
docker = "op-node"
evm_rpc = "http://127.0.0.1:8545"

[disk]
paths = ["/", "/var/lib"]
warn_pct = 90
```

## What it really caught

Nightshift grew out of the scripts that watch my own small node farm. Things they caught that uptime checks didn't:

- A service that restarted **25,895 times in 3 days**, silently. *(crash-loop detection, Pro)*
- A validator client whose own watchdog restarted it mid-startup; a 7-minute start became **36 minutes**.
  *(startup tracking, Pro)*
- An auto-updater that **never applied an update for days** because colour codes broke its version parsing.
  *(selfcheck, Pro)*
- The monitoring itself paused for **2 days** with 22 urgent alerts waiting. *(selfcheck, Pro)*

Write-up: [Five things that quietly broke while I ran a node farm unattended](https://dev.to/utkububa/five-things-that-quietly-broke-while-i-ran-a-node-farm-unattended-3dnl)

## How it compares

| | Nightshift Lite | Uptime Kuma | Prometheus + Grafana |
|---|---|---|---|
| Setup | one file, one timer | Docker app with a web UI | exporters, Prometheus, Grafana, Alertmanager |
| Knows block height and lag behind a public RPC | ✅ | no (HTTP/TCP/keyword checks) | yes, with chain exporters and your own rules |
| Runs on the node itself, no extra service | ✅ | separate service | separate stack |
| Dashboards and history | – | ✅ | ✅ best in class |

Use Grafana if you want dashboards. Use Lite if you want your phone to buzz when the node is in trouble.

## Privacy

Lite sends nothing anywhere except the alerts you configure to your own ntfy topic. Alert texts contain the node
name, its status and block heights; no IPs, no keys.

*Pro additionally contacts its license server at start and once a day. It sends only the license key, a hash of the
machine id (never the hostname or IP), the number of configured nodes and the program version.*

## Contributing

Bug reports and chain requests are welcome in Issues. To add a height source for another chain, see
[CONTRIBUTING.md](CONTRIBUTING.md).

## License

[MIT](LICENSE). Nightshift Pro is a separate, closed-source product.
