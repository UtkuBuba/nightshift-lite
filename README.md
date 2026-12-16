# Nightshift Lite

**Your service is running. Is your node keeping up?**

Compare a local Cosmos / CometBFT or EVM block height with a reference RPC on the same network. Get an ntfy notification when a node stops, stalls, falls behind or runs short of disk space. Watch up to two nodes with one Python file and a five-minute systemd timer. Free, MIT licensed, no account or usage tracking.

[Try the incident demo](https://nightshift.bayrilabs.com/demo?src=github) · [Cosmos guide](https://nightshift.bayrilabs.com/guides/cosmos-height-lag?src=github) · [EVM guide](https://nightshift.bayrilabs.com/guides/evm-rpc-lag?src=github) · [Compare Pro](https://nightshift.bayrilabs.com/?src=github#pricing)

## Try it without root or a node

Download from [Releases](https://github.com/UtkuBuba/nightshift-lite/releases/latest). On Linux with Python 3.10+ and sha256sum, run the following in a new directory. The demo uses simulated heights, runs locally and sends nothing.

~~~
curl -fsSLO https://github.com/UtkuBuba/nightshift-lite/releases/latest/download/nightshift-lite.py &&
curl -fsSLO https://github.com/UtkuBuba/nightshift-lite/releases/latest/download/SHA256SUMS &&
sha256sum -c SHA256SUMS &&
python3 nightshift-lite.py demo
~~~

## Get your first alert

Use a systemd host. Python 3.11+ includes TOML support. On Ubuntu with Python 3.10, install **python3-tomli** first. Subscribe to a long, random, private topic in the ntfy app. Anyone who knows a public topic can read its notifications. Review the script and confirm the checksum before installing.

~~~
sudo python3 nightshift-lite.py install
sudo nano /etc/nightshift-lite.toml
sudo nightshift-lite check --test --enable
sudo systemctl status nightshift-lite.timer
~~~

Replace the example with your own service name and endpoints. Use only a service or container you actually run. Confirm the test on your phone. The timer starts on a new install only when the checks are healthy and ntfy accepts the test. For a test without enabling, omit **--enable**. If the check reports a problem, correct it and run again. A previously active timer stays active on upgrade.

~~~toml
ntfy_topic = "change-me-to-a-long-random-name"

[[node]]
name = "cosmos"
service = "gaiad"
cosmos_rpc = "http://127.0.0.1:26657"
# reference_rpc = "https://your-trusted-same-chain-rpc.example"
max_lag = 20
stall_minutes = 10

# [[node]]
# name = "execution"
# docker = "geth"
# evm_rpc = "http://127.0.0.1:8545"

[disk]
paths = ["/"]
warn_pct = 90
~~~

## Understand the result

- A failed send is saved locally and retried at the next check while the state still applies. A newer state supersedes an undelivered one. Notifications may duplicate if a delivery succeeds just before a crash.
- Losing the reference RPC or disk measurement cannot clear an existing incident. A fresh reading is needed. A configured reference must be on the same chain.
- Exit 0 means no observed problem. Exit 1 indicates an incident. Exit 2 indicates setup or delivery trouble. The server must be running to alert. Lite samples block height, not each validator signature.
- Run **sudo nightshift-lite status** for the last snapshot or **sudo nightshift-lite uninstall** to remove the timer and program. Config and state stay on disk.

![Example session](docs/demo.gif)

## When to upgrade

Running three or more nodes on one Linux x86_64 host, or need a history of overnight incidents? [See a sample Pro report](https://nightshift.bayrilabs.com/demo?src=github#pro) or [request a 14-day monitoring trial](https://nightshift.bayrilabs.com/support?src=github#trial). One server, manual approval, no card or automatic renewal. Pro monitoring stops when the trial expires. Keep Lite running for up to two nodes and arrange coverage for any others.

| Operation | Lite | Pro and Farm |
|---|---|---|
| Local service, container, disk and block progress | Two nodes, Cosmos and EVM | Multiple nodes per licensed host, plus Substrate, beacon, HTTP and scripts |
| Notifications | ntfy | ntfy, Telegram, Discord, webhook and local event history |
| Monitor health | Local status | Selfcheck, systemd restart trends and external heartbeat option |
| Operations | Manual | Optional release feed and separately enabled experimental maintenance |

[Pro costs $9/month for one server. Farm costs $24/month for up to five.](https://nightshift.bayrilabs.com/?src=github#pricing) Both run locally on Linux x86_64. Paid builds validate a license. Optional network services and their data flows are described in the [privacy notes](https://nightshift.bayrilabs.com/privacy). Keep Lite until you have confirmed Pro delivery.

[Uptime Kuma](https://github.com/louislam/uptime-kuma) offers dashboards and HTTP/JSON, Docker and push checks. Lite includes a local-versus-reference height comparison without a separate dashboard. If you need per-block validator participation, consider a dedicated consensus monitor alongside Lite.

## Privacy and help

Lite calls configured RPCs and sends configured alerts to ntfy. Use non-sensitive names. Notifications may include service names, disk paths and heights. Never put secrets into names. No information is sent to Nightshift by the Lite program.

[Report a bug](https://github.com/UtkuBuba/nightshift-lite/issues) · [Discussion and setup help](https://github.com/UtkuBuba/nightshift-lite/discussions) · [Contributing](CONTRIBUTING.md) · [MIT](LICENSE)

[Read the original incident write-up](https://dev.to/utkububa/five-things-that-quietly-broke-while-i-ran-a-node-farm-unattended-3dnl). These incidents came from the scripts that inspired Nightshift.
