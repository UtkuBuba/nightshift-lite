#!/usr/bin/env python3
"""Nightshift Lite: is my node running, is its block height moving and keeping up, is the disk filling up?

One file, Python 3.10+ standard library (plus `tomli` on Python 3.10). Runs from a systemd timer every 5 minutes and
sends a push notification through ntfy when a node goes wrong, and one more when it recovers.

  sudo python3 nightshift-lite.py install     # copy to /usr/local/bin, write config + systemd timer
  sudo nightshift-lite check [--test]              # run the checks now (--test: also send a test notification)
  sudo nightshift-lite status                      # last result per node
  sudo nightshift-lite uninstall

Lite watches up to 2 nodes. Nightshift Pro (closed source) adds the rest: https://nightshift.bayrilabs.com
MIT License.
"""
import argparse
import fcntl
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request

__version__ = '0.2.0'
MAX_NODES = 2
CONFIG = os.environ.get('NIGHTSHIFT_LITE_CONFIG', '/etc/nightshift-lite.toml')
STATE = os.environ.get('NIGHTSHIFT_LITE_STATE', '/var/lib/nightshift-lite/state.json')
PRO_URL = 'https://nightshift.bayrilabs.com'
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
SuccessExitStatus=1
TimeoutStartSec=240
NoNewPrivileges=yes
PrivateTmp=yes
UMask=0077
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


def check_node(node, prev, now, runner=run, sample=None):
    """Returns (problem or None, info dict). One problem at a time, the most important first."""
    sample = sample or height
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
        h = sample(node, rpc)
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
            ref = sample(node, node['reference_rpc'])
            info['reference'] = ref
            lag = ref - h
            if lag > int(node.get('max_lag', 20)):
                return '%d blocks behind the reference RPC (%d vs %d)' % (lag, h, ref), info
        except Exception:  # an unavailable comparison is neither success nor evidence of lag
            info['unknown'] = 'reference RPC unavailable'
            return prev.get('problem') or info['unknown'], info
    return None, info


def disk_problems(cfg):
    d = cfg.get('disk') or {}
    out = {}
    for p in d.get('paths', ['/']):
        try:
            u = shutil.disk_usage(p)
        except OSError:
            out['disk ' + p] = 'disk %s measurement unavailable' % p
            continue
        if u.total <= 0:
            out['disk ' + p] = 'disk %s measurement unavailable' % p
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
    url = cfg.get('ntfy_server', 'https://ntfy.sh').rstrip('/') + '/' + urllib.parse.quote(topic, safe='')
    req = urllib.request.Request(url, data=body.encode(), method='POST',
                                 headers={'Title': title.encode('ascii', 'replace').decode(), 'Priority': str(priority),
                                          'User-Agent': UA})
    try:
        (post or urllib.request.urlopen)(req, timeout=10).close()
        return True
    except Exception as e:  # noqa: BLE001
        print('ntfy delivery failed: %s' % type(e).__name__, file=sys.stderr)
        return False


def load_state():
    try:
        with open(STATE) as fh:
            value = json.load(fh)
            if not isinstance(value, dict) or not all(isinstance(row, dict) for row in value.values()):
                raise ValueError('invalid saved state')
            return value
    except FileNotFoundError:
        return {}


def save_state(st):
    directory = os.path.dirname(os.path.abspath(STATE))
    os.makedirs(directory, mode=0o700, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=directory)
    try:
        with os.fdopen(fd, 'w') as fh:
            json.dump(st, fh)
        os.replace(tmp, STATE)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def validate(cfg):
    nodes = cfg.get('node', [])
    if not isinstance(nodes, list):
        raise ValueError('use [[node]] tables')
    names = set()
    for n in nodes[:MAX_NODES]:
        if not isinstance(n, dict):
            raise ValueError('invalid [[node]]')
        name = n.get('name')
        if not isinstance(name, str) or not name.strip() or name.startswith('disk ') or name in names:
            raise ValueError('give each node a unique name without the "disk " prefix')
        names.add(name)
        if not any(n.get(k) for k in ('cosmos_rpc', 'evm_rpc', 'service', 'docker')):
            raise ValueError('configure a service, container, or RPC for each node')
        if n.get('cosmos_rpc') and n.get('evm_rpc'):
            raise ValueError('use only one RPC type per node')
        if n.get('reference_rpc') and not (n.get('cosmos_rpc') or n.get('evm_rpc')):
            raise ValueError('reference_rpc requires a local RPC')
        for k in ('service', 'docker'):
            if k in n and (not isinstance(n[k], str) or not n[k] or n[k].startswith('-')):
                raise ValueError('invalid service or container name')
        for k in ('max_lag', 'stall_minutes'):
            if k in n and (type(n[k]) not in (int, float) or not math.isfinite(n[k]) or n[k] < 0):
                raise ValueError('invalid ' + k)
    disk = cfg.get('disk', {})
    if not isinstance(disk, dict) or not isinstance(disk.get('paths', []), list) or not all(
            isinstance(path, str) and path.startswith('/') for path in disk.get('paths', [])):
        raise ValueError('disk.paths must be a list of absolute paths')
    if not 0 <= float(disk.get('warn_pct', 90)) <= 100:
        raise ValueError('disk.warn_pct must be between 0 and 100')
    if not isinstance(cfg.get('ntfy_topic', ''), str):
        raise ValueError('ntfy_topic must be text')
    for url in [cfg.get('ntfy_server', 'https://ntfy.sh')] + [
            n[k] for n in nodes[:MAX_NODES] for k in ('cosmos_rpc','evm_rpc','reference_rpc') if k in n]:
        if not isinstance(url, str) or urllib.parse.urlsplit(url).scheme not in ('http', 'https') or not urllib.parse.urlsplit(url).hostname:
            raise ValueError('expected http(s) URL')


def cmd_check(cfg, args, runner=run, post=None, now=None):
    os.makedirs(os.path.dirname(os.path.abspath(STATE)), mode=0o700, exist_ok=True)
    with open(STATE + '.lock', 'a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print('another check is running', file=sys.stderr)
            return 2
        return _check(cfg, args, runner, post, time.time() if now is None else now)


def _check(cfg, args, runner, post, now):
    st = load_state()
    nodes = cfg.get('node') or []
    if len(nodes) > MAX_NODES:
        print('Lite watches the first %d of %d nodes. For more nodes try Pro: %s'
              % (MAX_NODES, len(nodes), PRO_URL), file=sys.stderr)
    results = {}
    pending = False

    def observe(name, problem, info, disk=False):
        nonlocal pending
        prev = st.get(name, {})
        results[name] = problem
        if bool(problem) != bool(prev.get('problem')):
            if problem:
                msg = [problem if disk else name + ': problem',
                       'Check disk capacity and mount status.' if disk else problem, 5]
            else:
                msg = [name + ': recovered', 'was: %s' % prev['problem'], 3]
        else:
            msg = prev.get('pending')
        # A newer state supersedes an undelivered one. Avoid sending stale failures after recovery.
        row = dict(info, problem=problem, checked=now)
        if msg:
            row['pending'] = msg
            st[name] = row
            save_state(st)
            if notify(cfg, *msg, post=post):
                del row['pending']
            else:
                pending = True
        st[name] = row

    for node in nodes[:MAX_NODES]:
        name = node['name']
        problem, info = check_node(node, st.get(name, {}), now, runner)
        observe(name, problem, info)
    problems = disk_problems(cfg)
    for path in (cfg.get('disk') or {}).get('paths', ['/']):
        key = 'disk ' + path
        if key in problems or key in st:
            observe(key, problems.get(key), {}, disk=True)
    # Removing a target from the config is not a recovery.
    st = {k:v for k,v in st.items() if k in results}
    save_state(st)
    if args.test:
        ok = notify(cfg, 'Nightshift Lite test', 'Confirm this alert on your phone.', 3, post)
        pending = pending or not ok
        if not args.quiet:
            print('ntfy accepted the test. Confirm it on your phone.' if ok else 'TEST FAILED: ntfy did not accept the alert.')
        if not nodes:
            print('add at least one [[node]] before starting monitoring', file=sys.stderr)
            return 2
    if not args.quiet:
        for name, problem in results.items():
            row = st[name]
            h = row.get('height')
            print('%-24s %-8s %s' % (name[:24], 'UNKNOWN' if row.get('unknown') else 'PROBLEM' if problem else 'OK',
                                     row.get('unknown') or problem or ('height %d' % h if h is not None else '')))
    if pending:
        return 2
    return 1 if any(results.values()) else 0


def demo():
    """Exercise the actual lag check with sample numbers, no network or disk state."""
    print('Simulated incident | no network calls or system changes')
    target = {'cosmos_rpc': 'local', 'reference_rpc': 'network', 'max_lag': 20}
    prev = {}
    for minute, local, ref in [(0, 100, 101), (5, 101, 135), (10, 102, None), (15, 140, 141)]:
        def read(node, rpc):
            if rpc == 'local':
                return local
            if ref is None:
                raise TimeoutError
            return ref
        problem, info = check_node(target, prev, minute * 60, sample=read)
        state = 'UNKNOWN' if 'unknown' in info else 'ALERT' if problem else 'RECOVERED' if prev.get('problem') else 'OK'
        print('+%02dm  %-10s %s' % (minute, state, info.get('unknown') or problem or 'height %d' % local))
        prev = dict(info, problem=problem)
    return 0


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
        if run(['systemctl', 'daemon-reload'])[0]:
            sys.exit('systemd reload failed')
    print('Installed. Edit %s, then run: sudo nightshift-lite check --test --enable' % CONFIG)
    print('New installations start monitoring only after the test succeeds.')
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
    c.add_argument('--enable', action='store_true', help='enable the timer only after a successful --test')
    c.add_argument('--quiet', action='store_true')
    sub.add_parser('demo', help='simulate a lag incident offline without installing')
    sub.add_parser('status', help='last result per node')
    sub.add_parser('install', help='install to /usr/local/bin with a 5-minute systemd timer (root)')
    sub.add_parser('uninstall', help='remove the program and the timer (root)')
    args = p.parse_args(argv)
    if args.cmd == 'demo':
        return demo()
    if args.cmd == 'install':
        return cmd_install()
    if args.cmd == 'uninstall':
        return cmd_uninstall()
    if args.cmd == 'status':
        try:
            return cmd_status()
        except (OSError, ValueError):
            sys.exit('Cannot read state. Try sudo and check the state file.')
    if args.enable and not args.test:
        p.error('--enable requires --test')
    try:
        cfg = load_toml(CONFIG)
        validate(cfg)
        code = cmd_check(cfg, args)
    except PermissionError:
        print('cannot read config or write state. Run with sudo.', file=sys.stderr)
        return 2
    except (OSError, ValueError, TypeError) as exc:
        print('check configuration and state: %s' % exc, file=sys.stderr)
        return 2
    if args.enable and not code:
        if CONFIG != '/etc/nightshift-lite.toml' or STATE != '/var/lib/nightshift-lite/state.json':
            sys.exit('the installed timer requires default config and state paths')
        if run(['systemctl', 'enable', '--now', 'nightshift-lite.timer'])[0]:
            sys.exit('timer could not be enabled. Check systemd.')
        print('Monitoring enabled. Check status with sudo nightshift-lite status')
    return code


if __name__ == '__main__':
    sys.exit(main())
