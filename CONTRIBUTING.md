# Contributing

Thanks for helping. Lite stays small on purpose: one file, standard library only, no new dependencies.

## Report a problem or request a chain

Open an issue with the chain name, the node software and version, and what you expected to see. For a new chain,
include the RPC call that returns the latest block height and a sample answer (remove anything private).

## Add a height source for another chain

Most chains expose the latest height over HTTP. Adding one is three small steps:

1. Write a function next to `cosmos_height` / `evm_height` in `nightshift-lite.py` that takes the RPC URL and
   returns an `int`:

   ```python
   def substrate_height(rpc):
       j = http_json(rpc, {'jsonrpc': '2.0', 'id': 1, 'method': 'chain_getHeader', 'params': []})
       return int(j['result']['number'], 16)
   ```

2. Pick it in `height()` from a new config key (for example `substrate_rpc`), and accept that key where
   `check_node` reads `cosmos_rpc` / `evm_rpc`.
3. Add a test in `tests/test_lite.py` using the `Chain` fake server, and an example to `EXAMPLE_CONFIG`.

Run the tests with `python3 -m unittest discover -s tests`. Keep alert texts free of IPs, hostnames and secrets.

## Pull requests

Small and focused, with a test. By contributing you agree that your contribution is licensed under the MIT license.
