import importlib.util
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
SPEC = importlib.util.spec_from_file_location('lite', os.path.join(HERE, '..', 'nightshift-lite.py'))
lite = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(lite)


class Chain:
    """A fake CometBFT /status and EVM JSON-RPC endpoint whose height the test controls."""

    def __init__(self, height=100):
        self.height = height
        chain = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, obj):
                b = json.dumps(obj).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):
                if chain.height is None:
                    self.send_response(503)
                    self.end_headers()
                    return
                self._send({'result': {'sync_info': {'latest_block_height': str(chain.height)}}})

            def do_POST(self):
                self.rfile.read(int(self.headers.get('Content-Length', 0)))
                self._send({'jsonrpc': '2.0', 'id': 1, 'result': hex(chain.height)})

        self.srv = HTTPServer(('127.0.0.1', 0), H)
        self.url = 'http://127.0.0.1:%d' % self.srv.server_port
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix='nsl-')
        lite.STATE = os.path.join(self.dir, 'state.json')
        self.sent = []
        self.services = {'gaiad': 'active'}

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def runner(self, cmd, timeout=15):
        if cmd[0] == 'systemctl':
            return 0, self.services.get(cmd[-1], 'inactive')
        return 0, 'true'

    def post(self, req, timeout):
        self.sent.append((req.get_header('Title'), req.data.decode()))
        return SimpleNamespace(close=lambda: None)

    def check(self, cfg, now, test=False):
        args = SimpleNamespace(test=test, quiet=True)
        return lite.cmd_check(cfg, args, runner=self.runner, post=self.post, now=now)


class TestLite(Base):
    def test_service_down_alerts_once_then_recovers(self):
        cfg = {'ntfy_topic': 't-123', 'node': [{'name': 'gaia', 'service': 'gaiad'}], 'disk': {'paths': []}}
        self.assertEqual(self.check(cfg, 1000), 0)
        self.services['gaiad'] = 'failed'
        self.assertEqual(self.check(cfg, 1300), 1)
        self.check(cfg, 1600)                                   # still down: no second alert
        self.services['gaiad'] = 'active'
        self.check(cfg, 1900)
        self.assertEqual([t for t, _ in self.sent], ['gaia: problem', 'gaia: recovered'])
        self.assertIn('failed', self.sent[0][1])

    def test_height_stall_and_lag_behind_reference(self):
        node, ref = Chain(100), Chain(100)
        try:
            cfg = {'ntfy_topic': 't', 'disk': {'paths': []},
                   'node': [{'name': 'c', 'cosmos_rpc': node.url, 'reference_rpc': ref.url, 'max_lag': 20,
                             'stall_minutes': 10}]}
            self.check(cfg, 0)
            node.height, ref.height = 105, 105
            self.check(cfg, 300)
            self.check(cfg, 600)                               # unchanged for 5 min: fine
            self.check(cfg, 1000)                              # unchanged for 11.6 min: stuck
            self.assertIn('stuck at 105', self.sent[-1][1])
            node.height, ref.height = 106, 200
            self.check(cfg, 1300)                              # moving again but 94 behind: still a problem
            self.assertEqual(len(self.sent), 1)                # problem -> problem: no new alert
            node.height = 199
            self.check(cfg, 1600)
            self.assertEqual(self.sent[-1][0], 'c: recovered')
        finally:
            node.close()
            ref.close()

    def test_evm_and_rpc_down(self):
        node = Chain(0x10)
        try:
            cfg = {'ntfy_topic': 't', 'disk': {'paths': []}, 'node': [{'name': 'geth', 'evm_rpc': node.url}]}
            self.check(cfg, 0)
            self.assertEqual(json.load(open(lite.STATE))['geth']['height'], 16)
            node.srv.shutdown()
            node.srv.server_close()
            self.check(cfg, 300)
            self.assertIn('RPC not answering', self.sent[-1][1])
        finally:
            pass

    def test_only_two_nodes_and_disk(self):
        nodes = [{'name': 'n%d' % i, 'service': 'gaiad'} for i in range(4)]
        cfg = {'ntfy_topic': 't', 'node': nodes, 'disk': {'paths': ['/'], 'warn_pct': 0}}
        self.check(cfg, 0)
        st = json.load(open(lite.STATE))
        self.assertEqual(sorted(k for k in st if not k.startswith('disk')), ['n0', 'n1'])
        self.assertTrue(any('disk / is' in t for t, _ in self.sent))

    def test_unset_topic_sends_nothing(self):
        cfg = {'ntfy_topic': 'change-me-to-a-long-random-name', 'node': [], 'disk': {'paths': []}}
        self.check(cfg, 0, test=True)
        self.assertEqual(self.sent, [])

    def test_install_into_a_staging_root(self):
        root = os.path.join(self.dir, 'root')
        old = lite.CONFIG
        try:
            lite.cmd_install(root)
            self.assertTrue(os.access(root + '/usr/local/bin/nightshift-lite', os.X_OK))
            self.assertEqual(os.stat(root + lite.CONFIG).st_mode & 0o777, 0o600)
            self.assertTrue(os.path.exists(root + '/etc/systemd/system/nightshift-lite.timer'))
            lite.load_toml(root + lite.CONFIG)                    # the example config parses
            lite.cmd_uninstall(root)
            self.assertFalse(os.path.exists(root + '/usr/local/bin/nightshift-lite'))
            self.assertTrue(os.path.exists(root + lite.CONFIG))   # config is kept
        finally:
            lite.CONFIG = old


if __name__ == '__main__':
    unittest.main()
