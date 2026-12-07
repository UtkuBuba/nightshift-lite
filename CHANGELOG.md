# Changelog

## 0.1.0 (2026-12-07)

First public release.

- Checks a systemd service or Docker container is running.
- Reads the block height from a CometBFT (Cosmos) or EVM JSON-RPC endpoint; alerts when it stops moving or falls
  more than `max_lag` blocks behind a reference RPC.
- Disk usage warning.
- Push alerts through ntfy, one per problem and one on recovery.
- `install` / `uninstall` with a 5-minute systemd timer. Up to 2 nodes.
