#!/usr/bin/env python3
"""Nightshift Lite: is my node running, is its block height moving and keeping up, is the disk filling up?

One file, Python 3.10+ standard library (plus `tomli` on Python 3.10). Runs from a systemd timer every 5 minutes and
sends a push notification through ntfy when a node goes wrong, and one more when it recovers.

  sudo python3 nightshift-lite.py install     # copy to /usr/local/bin, write config + systemd timer
  nightshift-lite check [--test]              # run the checks now (--test: also send a test notification)
  nightshift-lite status                      # last result per node
  sudo nightshift-lite uninstall

Lite watches up to 2 nodes. Nightshift Pro (closed source) adds the rest: https://nightshift-ops.ahmetutkubayri.workers.dev
MIT License.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request

__version__ = '0.1.0'
MAX_NODES = 2
CONFIG = os.environ.get('NIGHTSHIFT_LITE_CONFIG', '/etc/nightshift-lite.toml')
STATE = os.environ.get('NIGHTSHIFT_LITE_STATE', '/var/lib/nightshift-lite/state.json')
PRO_URL = 'https://nightshift-ops.ahmetutkubayri.workers.dev'
UA = 'nightshift-lite/' + __version__

EXAMPLE_CONFIG = '''# Nightshift Lite configuration. Lite watches up to 2 nodes.
# Install the ntfy app on your phone and subscribe to the same topic. Pick a long random name: anyone who knows
# the topic can read it.
ntfy_topic = "change-me-to-a-long-random-name"
ntfy_server = "https://ntfy.sh"

[[node]]
name = "cosmos-node"
service = "gaiad"                         # systemd unit; or: docker = "container-name"
cosmos_rpc = "http://127.0.0.1:26657"     # CometBFT RPC
# reference_rpc = "https://public-rpc-of-the-same-chain"   # alert when we are more than max_lag blocks behind
max_lag = 20
stall_minutes = 10                        # alert when the height has not moved for this long

# [[node]]
# name = "evm-node"
# docker = "geth"
# evm_rpc = "http://127.0.0.1:8545"

[disk]
paths = ["/"]
warn_pct = 90
'''

SERVICE_UNIT = '''[Unit]
Description=Nightshift Lite node checks
After=network-online.target

[Service]
Type=oneshot
ExecStart=/usr/local/bin/nightshift-lite check --quiet
'''

TIMER_UNIT = '''[Unit]
Description=Run Nightshift Lite every 5 minutes

[Timer]
OnBootSec=2min
OnUnitActiveSec=5min

[Install]
WantedBy=timers.target
'''


def load_toml(path):
    try:
        import tomllib
    except ImportError:
        try:
            import tomli as tomllib
        except ImportError:
            sys.exit('Python 3.10 needs the tomli module: sudo apt install python3-tomli')
    with open(path, 'rb') as fh:
        return tomllib.load(fh)


def run(cmd, timeout=15):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or '').strip()
    except (OSError, subprocess.SubprocessError) as e:
        return 127, str(e)


def http_json(url, payload=None, timeout=10):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, headers={'User-Agent': UA, 'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read(1 << 20).decode())


def cosmos_height(rpc):
    j = http_json(rpc.rstrip('/') + '/status')
    return int((j.get('result') or j)['sync_info']['latest_block_height'])


def evm_height(rpc):
    j = http_json(rpc, {'jsonrpc': '2.0', 'id': 1, 'method': 'eth_blockNumber', 'params': []})
    return int(j['result'], 16)


def height(node, rpc):
    return cosmos_height(rpc) if node.get('cosmos_rpc') else evm_height(rpc)


def check_node(node, prev, now, runner=run):
    """Returns (problem or None, info dict). One problem at a time, the most important first."""
    info = {}
    if node.get('service'):
        rc, out = runner(['systemctl', 'is-active', node['service']])
        if out != 'active':
            return 'service %s is %s' % (node['service'], out or 'not running'), info
    if node.get('docker'):
        rc, out = runner(['docker', 'inspect', '-f', '{{.State.Running}}', node['docker']])
        if out != 'true':
            return 'container %s is not running' % node['docker'], info
    rpc = node.get('cosmos_rpc') or node.get('evm_rpc')
    if not rpc:
        return None, info
    try:
        h = height(node, rpc)
    except Exception as e:  # noqa: BLE001 - any RPC failure is a problem worth an alert
        return 'RPC not answering (%s)' % type(e).__name__, info
    info['height'] = h
    if prev.get('height') == h:
        info['since'] = prev.get('since', now)
    else:
        info['since'] = now
    stall = float(node.get('stall_minutes', 10)) * 60
    if prev.get('height') is not None and now - info['since'] >= stall:
        return 'height stuck at %d for %d min' % (h, (now - info['since']) // 60), info
    if node.get('reference_rpc'):
        try:
            ref = height(node, node['reference_rpc'])
            info['reference'] = ref
            lag = ref - h
            if lag > int(node.get('max_lag', 20)):
                return '%d blocks behind the reference RPC (%d vs %d)' % (lag, h, ref), info
        except Exception:  # noqa: BLE001 - the public RPC being down is not our node's problem
            pass
    return None, info


def disk_problems(cfg):
    d = cfg.get('disk') or {}
    out = {}
    for p in d.get('paths', ['/']):
        try:
            u = shutil.disk_usage(p)
        except OSError:
            continue
        pct = 100.0 * u.used / u.total
        if pct >= float(d.get('warn_pct', 90)):
            out['disk ' + p] = 'disk %s is %.0f%% full' % (p, pct)
    return out


def notify(cfg, title, body, priority=4, post=None):
    topic = cfg.get('ntfy_topic', '')
    if not topic or topic.startswith('change-me'):
        print('ntfy_topic is not set; not sending: %s' % title, file=sys.stderr)
        return False
    url = cfg.get('ntfy_server', 'https://ntfy.sh').rstrip('/') + '/' + topic
    req = urllib.request.Request(url, data=body.encode(), method='POST',
                                 headers={'Title': title.encode('ascii', 'replace').decode(), 'Priority': str(priority),
                                          'User-Agent': UA})
    try:
        (post or urllib.request.urlopen)(req, timeout=10).close()
        return True
    except Exception as e:  # noqa: BLE001
        print('ntfy delivery failed: %s' % e, file=sys.stderr)
        return False


def load_state():
    try:
        with open(STATE) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def save_state(st):
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    tmp = STATE + '.tmp'
    with open(tmp, 'w') as fh:
        json.dump(st, fh)
    os.replace(tmp, STATE)


def cmd_check(cfg, args, runner=run, post=None, now=None):
    now = now or time.time()
    st = load_state()
    nodes = cfg.get('node') or []
    if len(nodes) > MAX_NODES:
        print('Lite watches the first %d of %d nodes. More nodes, validator checks, selfcheck and safe updates: '
              'Nightshift Pro, %s' % (MAX_NODES, len(nodes), PRO_URL), file=sys.stderr)
    results = {}
    for node in nodes[:MAX_NODES]:
        name = node.get('name', 'node')
        prev = st.get(name, {})
        problem, info = check_node(node, prev, now, runner)
        results[name] = problem
        if problem and not prev.get('problem'):
            notify(cfg, '%s: problem' % name, problem, 5, post)
        elif not problem and prev.get('problem'):
            notify(cfg, '%s: recovered' % name, 'was: %s' % prev['problem'], 3, post)
        st[name] = dict(info, problem=problem, checked=now)
    for key, problem in disk_problems(cfg).items():
        results[key] = problem
        if not (st.get(key) or {}).get('problem'):
            notify(cfg, problem, 'Free some space before the node stops.', 4, post)
        st[key] = {'problem': problem, 'checked': now}
    for key in [k for k in st if k.startswith('disk ') and k not in results]:
        notify(cfg, '%s: recovered' % key, 'back under the threshold', 3, post)
        del st[key]
    save_state(st)
    if args.test:
        notify(cfg, 'Nightshift Lite test', 'If you can read this, alerts reach your phone.', 3, post)
    if not args.quiet:
        for name, problem in results.items():
            h = (st.get(name) or {}).get('height')
            print('%-24s %-8s %s' % (name[:24], 'PROBLEM' if problem else 'OK',
                                     problem or ('height %d' % h if h is not None else '')))
    return 1 if any(results.values()) else 0


def cmd_status():
    for name, v in load_state().items():
        print('%-24s %-8s %s' % (name[:24], 'PROBLEM' if v.get('problem') else 'OK', v.get('problem') or
                                 ('height %s' % v['height'] if v.get('height') is not None else '')))
    return 0


def cmd_install(root=''):
    if not root and os.geteuid() != 0:
        sys.exit('run as root: sudo python3 %s install' % sys.argv[0])
    me = os.path.realpath(__file__)
    target = root + '/usr/local/bin/nightshift-lite'
    os.makedirs(os.path.dirname(target), exist_ok=True)
    if os.path.realpath(target) != me:
        shutil.copyfile(me, target)
    os.chmod(target, 0o755)
    conf = root + CONFIG
    os.makedirs(os.path.dirname(conf), exist_ok=True)
    if not os.path.exists(conf):
        fd = os.open(conf, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w') as fh:
            fh.write(EXAMPLE_CONFIG)
        print('wrote %s: put your nodes and ntfy topic in it' % CONFIG)
    units = root + '/etc/systemd/system'
    os.makedirs(units, exist_ok=True)
    for name, text in (('nightshift-lite.service', SERVICE_UNIT), ('nightshift-lite.timer', TIMER_UNIT)):
        with open(os.path.join(units, name), 'w') as fh:
            fh.write(text)
    if not root:
        run(['systemctl', 'daemon-reload'])
        run(['systemctl', 'enable', '--now', 'nightshift-lite.timer'])
    print('installed. Next: edit %s, then run: nightshift-lite check --test' % CONFIG)
    return 0


def cmd_uninstall(root=''):
    if not root:
        run(['systemctl', 'disable', '--now', 'nightshift-lite.timer'])
    for p in ('/usr/local/bin/nightshift-lite', '/etc/systemd/system/nightshift-lite.service',
              '/etc/systemd/system/nightshift-lite.timer'):
        try:
            os.remove(root + p)
        except OSError:
            pass
    if not root:
        run(['systemctl', 'daemon-reload'])
    print('removed (kept %s and the state file)' % CONFIG)
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog='nightshift-lite', description=__doc__.splitlines()[0])
    p.add_argument('--version', action='version', version='nightshift-lite ' + __version__)
    sub = p.add_subparsers(dest='cmd', required=True)
    c = sub.add_parser('check', help='run the checks now')
    c.add_argument('--test', action='store_true', help='also send a test notification')
    c.add_argument('--quiet', action='store_true')
    sub.add_parser('status', help='last result per node')
    sub.add_parser('install', help='install to /usr/local/bin with a 5-minute systemd timer (root)')
    sub.add_parser('uninstall', help='remove the program and the timer (root)')
    args = p.parse_args(argv)
    if args.cmd == 'install':
        return cmd_install()
    if args.cmd == 'uninstall':
        return cmd_uninstall()
    if args.cmd == 'status':
        return cmd_status()
    return cmd_check(load_toml(CONFIG), args)


if __name__ == '__main__':
    sys.exit(main())
