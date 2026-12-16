from contextlib import redirect_stdout
import io
from types import SimpleNamespace
from unittest.mock import patch
from test_lite import Base, lite


class TestDelivery(Base):
    def config(self):
        return {'ntfy_topic': 'sample', 'node': [{'name': 'demo', 'service': 'gaiad'}], 'disk': {'paths': []}}

    def test_down_channel_retried_and_success_deduplicated(self):
        cfg = self.config()
        self.services.clear()
        with patch.object(self, 'post', side_effect=OSError):
            self.assertEqual(self.check(cfg, 1000), 2)
        self.assertIn('pending', lite.load_state()['demo'])
        self.check(cfg, 1300)
        self.check(cfg, 1600)
        self.assertEqual(len(self.sent), 1)
        self.assertNotIn('pending', lite.load_state()['demo'])

    def test_recovery_retried(self):
        cfg = self.config()
        self.services.clear()
        self.check(cfg, 1000)
        self.services['gaiad'] = 'active'
        with patch.object(self, 'post', side_effect=OSError):
            self.assertEqual(self.check(cfg, 1300), 2)
        self.assertEqual(self.check(cfg, 1600), 0)
        self.assertEqual(self.sent[-1][0], 'demo: recovered')

    def test_lost_reference_is_not_recovery(self):
        cfg = self.config()
        cfg['node'][0].update(cosmos_rpc='http://local', reference_rpc='http://ref')
        with patch.object(lite, 'height', side_effect=[100, 200, 101, TimeoutError(), 118, 120]):
            self.assertEqual(self.check(cfg, 1000), 1)
            self.assertEqual(self.check(cfg, 1300), 1)
            self.assertEqual(len(self.sent), 1)
            self.assertEqual(self.check(cfg, 1600), 0)
        self.assertEqual(self.sent[-1][0], 'demo: recovered')

    def test_unknown_disk_is_not_recovery(self):
        cfg = self.config()
        cfg['disk'] = {'paths': ['/data']}
        with patch.object(lite.shutil, 'disk_usage', side_effect=[
                SimpleNamespace(used=99, total=100), FileNotFoundError(), SimpleNamespace(used=30, total=100)]):
            self.check(cfg, 1000)
            self.check(cfg, 1300)
            self.assertEqual(len(self.sent), 1)
            self.check(cfg, 1600)
            self.assertEqual(self.sent[-1][0], 'disk /data: recovered')

    def test_failed_test_does_not_enable(self):
        cfg = self.config()
        cfg['ntfy_topic'] = 'change-me'
        with patch.object(lite, 'load_toml', return_value=cfg), patch.object(lite, 'run') as command, \
                patch.object(lite, 'check_node', return_value=(None, {})):
            self.assertEqual(lite.main(['check', '--test', '--enable']), 2)
            command.assert_not_called()

    def test_validation(self):
        cfg = self.config()
        lite.validate(cfg)
        cfg['node'] *= 2
        with self.assertRaises(ValueError):
            lite.validate(cfg)

    def test_demo_requires_no_network(self):
        with patch.object(lite.urllib.request, 'urlopen', side_effect=AssertionError), redirect_stdout(io.StringIO()) as out:
            self.assertEqual(lite.main(['demo']), 0)
        self.assertIn('UNKNOWN', out.getvalue())
        self.assertEqual(out.getvalue().count('RECOVERED'), 1)
