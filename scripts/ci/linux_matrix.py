#!/usr/bin/env python3
"""Linux 发行版矩阵的一条容器内验收：从零装旧版、升级到现在的检出、起服务自检。

Input:  只读挂载在 /src 的完整 git 检出（含标签）；工作目录参数；PATH 里的系统 python3/git/node/npm/bwrap/systemd-run
Output: 工作目录 result.json 和人类可读日志；退出码 0 表示装、升、起服务都过
Pos:    scripts/ci/ 的容器矩阵验收入口。飞书、Claude、npm、systemd/CI 的外部效果用仓库测试同款假程序；git、scaffold、upgrade、bridge 都是真代码
"""

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
import uuid

OWNER = "ou_matrixowner_fake_000000"
BOT = "ou_matrixbot_fake_000000"
APP_ID = "cli_matrixfakeappid000"
APP_SECRET = "matrix-feishu-fake-placeholder"
FORMAL_TAG = re.compile(r"^v\d+\.\d+\.\d+$")

FAKE_CLAUDE = r'''#!/usr/bin/env python3
import json, os, sys
a = sys.argv[1:]
if '--version' in a or a[:1] == ['version']:
    print('claude-code 2.1.2')
    sys.exit(0)
if a[:2] == ['auth', 'status']:
    print('Logged in as matrix@example.com')
    sys.exit(0)
if '--help' in a or '-h' in a or a[:1] == ['help']:
    print('--help --version --output-format --input-format --session-id --resume --max-budget-usd auth status')
    sys.exit(0)
prompt = sys.stdin.read()
print(json.dumps({'type': 'system', 'subtype': 'init'}, ensure_ascii=False), flush=True)
print(json.dumps({'type': 'result', 'result': '做完了', 'is_error': False, 'total_cost_usd': 0, 'session_id': 'matrix-sess'}, ensure_ascii=False), flush=True)
'''

FAKE_LARK = r'''#!/usr/bin/env python3
import json, os, stat, sys
home = os.path.expanduser('~')
cf = os.path.join(home, '.lark-cli', 'config.json')
a = sys.argv[1:]
if '--version' in a or a[:1] == ['version']:
    print('lark-cli 1.0.0')
    sys.exit(0)
if a[:2] == ['config', 'init']:
    secret = sys.stdin.read().strip()
    os.makedirs(os.path.dirname(cf), exist_ok=True)
    with open(cf, 'w', encoding='utf-8') as f:
        json.dump({'appId': sys.argv[sys.argv.index('--app-id') + 1] if '--app-id' in sys.argv else '', 'appSecret': secret}, f)
    os.chmod(cf, 0o600)
    print('{}')
    sys.exit(0)
if a[:2] == ['config', 'show']:
    try:
        print(open(cf, encoding='utf-8').read())
    except OSError:
        print('{}')
    sys.exit(0)
if a[:2] == ['auth', 'status']:
    print(json.dumps({'identities': {'user': {'available': True, 'openId': 'ou_matrixowner_fake_000000', 'userName': 'MatrixOwner'}}}, ensure_ascii=False))
    sys.exit(0)
if '/open-apis/bot/v3/info' in a:
    print('ou_matrixbot_fake_000000')
    sys.exit(0)
if a[:2] == ['event', 'consume']:
    import time
    while True:
        time.sleep(3600)
print('{}')
'''

FAKE_NPM = r'''#!/usr/bin/env python3
import json, os, sys
a = sys.argv[1:]
if '--version' in a or a[:1] == ['version']:
    print('npm 10.0.0')
    sys.exit(0)
if a and a[0] in ('ci', 'install'):
    lock = os.path.join(os.getcwd(), 'package-lock.json')
    try:
        data = json.load(open(lock, encoding='utf-8'))
    except OSError:
        data = {}
    n = 0
    for key in (data.get('packages') or {}):
        if not key.startswith('node_modules/'):
            continue
        d = os.path.join(os.getcwd(), key)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, 'package.json'), 'w', encoding='utf-8') as f:
            f.write('{}')
        n += 1
    print('added %d packages' % n)
    sys.exit(0)
print('{}')
'''

FAKE_IM = '''def check(channel, creds):
    return True, "", {"bot_open_id": "ou_matrixbot_fake_000000", "bot_name": "MatrixBot"}
'''

UPGRADE_DRIVER = r'''import importlib.util, json, os, sys
inst = sys.argv[1]
path = os.path.join(inst, 'upgrade.py')
spec = importlib.util.spec_from_file_location('matrix_instance_upgrade', path)
up = importlib.util.module_from_spec(spec)
spec.loader.exec_module(up)
up.ci_state = lambda *a, **kw: {'state': 'green', 'detail': 'matrix injected green', 'source': 'matrix'}
up.restart = lambda slug: None
up.healthy = lambda *a, **kw: True
up.task_units = lambda slug: []
os.environ['FCB_UPGRADE_TOKEN'] = 'matrix-fake-token'
up.main()
st = up.load(up.F, {}) or {}
print(json.dumps(st, ensure_ascii=False, sort_keys=True))
sys.exit(0 if st.get('status') in ('done', 'uptodate') else 1)
'''



def latest_release_tag(src, env=None):
    """最近一个正式 vX.Y.Z 标签；当前提交自己戴着的标签不算“上一个发布”。"""
    head = must_sh(['git', '-C', src, 'rev-parse', 'HEAD'], env=env, timeout=30).stdout.strip()
    tags = must_sh(['git', '-C', src, 'tag', '--list', '--sort=-v:refname'], env=env, timeout=30).stdout.splitlines()
    for tag in tags:
        tag = tag.strip()
        if not FORMAL_TAG.fullmatch(tag):
            continue
        commit = must_sh(['git', '-C', src, 'rev-parse', tag + '^{commit}'], env=env, timeout=30).stdout.strip()
        if commit != head:
            return tag
    raise RuntimeError('找不到当前提交之外的正式 vX.Y.Z 标签；可用 LM_FROM 显式指定')


def matrix_from_ref(src, env=None):
    return os.environ.get('LM_FROM') or latest_release_tag(src, env=env)


def sh(argv, cwd=None, env=None, timeout=120, input_text=None):
    return subprocess.run(argv, cwd=cwd, env=env, input=input_text, capture_output=True, text=True, timeout=timeout)


def must_sh(argv, cwd=None, env=None, timeout=120):
    r = sh(argv, cwd=cwd, env=env, timeout=timeout)
    if r.returncode:
        raise RuntimeError(' '.join(argv) + ' 失败：' + (r.stdout + r.stderr).strip()[-500:])
    return r


def write(path, text, mode=0o755):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)
    os.chmod(path, mode)


def node_major(env):
    r = sh(['node', '--version'], env=env, timeout=10)
    m = re.search(r'v?(\d+)', (r.stdout or r.stderr).strip())
    return int(m.group(1)) if m else 0


def make_fakes(base):
    fx = os.path.join(base, 'fakebin')
    os.makedirs(fx, exist_ok=True)
    write(os.path.join(fx, 'claude'), FAKE_CLAUDE)
    write(os.path.join(fx, 'lark-cli'), FAKE_LARK)
    write(os.path.join(fx, 'npm'), FAKE_NPM)
    write(os.path.join(base, 'fake_im.py'), FAKE_IM, 0o644)
    return fx


def make_env(base, fx):
    env = dict(os.environ)
    env.update({
        'HOME': os.path.join(base, 'home'),
        'PATH': fx + os.pathsep + '/usr/local/bin' + os.pathsep + '/usr/bin' + os.pathsep + '/bin',
        'LANG': 'C.UTF-8',
        'LC_ALL': 'C.UTF-8',
        'PYTHONUTF8': '1',
        'PYTHONDONTWRITEBYTECODE': '1',
        'NO_COLOR': '1',
        'TERM': 'dumb',
        'YB_SETUP_IM_CHECK': os.path.join(base, 'fake_im.py') + ':check',
    })
    os.makedirs(env['HOME'], exist_ok=True)
    return env


def prepare_repos(base, src, env, from_ref):
    origin = os.path.join(base, 'origin.git')
    worksrc = os.path.join(base, 'src')
    must_sh(['git', 'init', '-q', '--bare', '-b', 'main', origin], env=env)
    # 附注标签指向的是标签对象，不能直接写进分支：先把标签拉过来，再按它指向的提交建 main
    must_sh(['git', '--git-dir', origin, 'fetch', '-q', src, 'refs/tags/' + from_ref + ':refs/tags/' + from_ref], env=env, timeout=180)
    must_sh(['git', '--git-dir', origin, 'update-ref', 'refs/heads/main', 'refs/tags/' + from_ref + '^{commit}'], env=env)
    must_sh(['git', 'clone', '-q', origin, worksrc], env=env, timeout=180)
    return origin, worksrc


def answers_file(base, tag=""):
    inst = os.path.join(base, 'inst' + tag, 'bot')
    workdir = os.path.join(base, 'work' + tag)
    answers = {
        'language': 'zh', 'agent': 'claude', 'im': 'feishu',
        'instance_dir': inst, 'workdir': workdir,
        'name': 'MatrixBot', 'owner_name': 'MatrixOwner',
        'owner_open_id': OWNER, 'bot_open_id': BOT,
        'app_id': APP_ID, 'app_secret': APP_SECRET,
    }
    path = os.path.join(base, 'answers.json')
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(answers, f, ensure_ascii=False)
    os.chmod(path, 0o600)
    return path, inst, workdir


def patch_fake_channel(inst):
    """默认用内置 fake 渠道；LM_CHANNEL=feishu 时保留真飞书传输形状，LM_TRANSPORT 可指定 gateway/lark-cli。"""
    path = os.path.join(inst, 'config.json')
    with open(path, encoding='utf-8') as f:
        cfg = json.load(f)
    channel = os.environ.get('LM_CHANNEL', 'fake')
    if channel == 'fake':
        cfg.setdefault('channels', {})['fake'] = {'enabled': True, 'owner_id': OWNER}
    feishu = cfg.setdefault('channels', {}).setdefault('feishu', {})
    feishu['enabled'] = True
    if os.environ.get('LM_TRANSPORT'):
        feishu['transport'] = os.environ['LM_TRANSPORT']
    cfg.setdefault('channels', {}).setdefault('wecom', {})['enabled'] = False
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(cfg, f, ensure_ascii=False, indent=1)


def seed_no_network_updates(inst):
    state = os.path.join(inst, 'state')
    os.makedirs(state, exist_ok=True)
    now = time.time()
    for name, obj in (
        ('agents-versions.json', {'agents': {}, 'history': [], 'last': now}),
        ('updates.json', {'last': now, 'info': {}, 'told': {}, 'failed': {}}),
    ):
        path = os.path.join(state, name)
        if not os.path.exists(path):
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(obj, f, ensure_ascii=False)


def start_service(inst, env, logdir, label, expect_commit=""):
    os.makedirs(logdir, exist_ok=True)
    logp = os.path.join(logdir, 'bridge-' + label + '.log')
    started = os.path.join(inst, 'state', 'started.json')
    try:
        os.remove(started)
    except OSError:
        pass
    with open(logp, 'ab') as log:
        p = subprocess.Popen([sys.executable, os.path.join(inst, 'bridge.py')], cwd=inst, env=env,
                             stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
    deadline = time.time() + 25
    while time.time() < deadline:
        if os.path.exists(started):
            try:
                with open(started) as f:
                    st = json.load(f)
            except ValueError:
                st = {}
            if st.get('version'):
                try:
                    os.kill(p.pid, signal.SIGTERM)
                except OSError:
                    pass
                try:
                    p.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(p.pid, signal.SIGKILL)
                    except OSError:
                        pass
                    p.wait(timeout=5)
                commit = ''
                try:
                    with open(os.path.join(inst, 'yonty-bot.json'), encoding='utf-8') as f:
                        commit = (json.load(f) or {}).get('commit') or ''
                except (OSError, ValueError):
                    commit = ''
                if expect_commit:
                    problem = ''
                    if commit != expect_commit:
                        problem = 'instance commit %s is not current commit %s' % (commit or '<missing>', expect_commit)
                    else:
                        try:
                            release = os.path.basename(os.path.basename(os.path.realpath(os.path.join(inst, 'current'))))
                        except OSError:
                            release = ''
                        if not release.endswith('-' + expect_commit[:10]):
                            problem = 'instance current release %s is not current commit %s' % (release or '<missing>', expect_commit[:10])
                    if problem:
                        return {'ok': False, 'error': problem, 'version': st.get('version'), 'commit': commit, 'log': logp}
                return {'ok': True, 'version': st.get('version'), 'commit': commit, 'log': logp}
        if p.poll() is not None:
            tail = ''
            try:
                tail = open(logp, encoding='utf-8', errors='replace').read()[-2000:]
            except OSError:
                pass
            return {'ok': False, 'error': 'bridge exited rc=%s' % p.returncode, 'tail': tail, 'log': logp}
        time.sleep(0.4)
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except OSError:
        pass
    p.wait(timeout=5)
    tail = ''
    try:
        tail = open(logp, encoding='utf-8', errors='replace').read()[-2000:]
    except OSError:
        pass
    return {'ok': False, 'error': 'started.json not written', 'tail': tail, 'log': logp}


def run_upgrade(base, inst, env):
    driver = os.path.join(base, 'run-upgrade.py')
    write(driver, UPGRADE_DRIVER, 0o644)
    state = os.path.join(inst, 'state')
    os.makedirs(state, exist_ok=True)
    with open(os.path.join(state, 'upgrade.json'), 'w', encoding='utf-8') as f:
        json.dump({'status': 'queued', 'token': 'matrix-fake-token', 'announced': True,
                   'origin': {'channel': 'fake', 'chat_id': 'fake_p', 'message_id': ''}}, f)
    return sh([sys.executable, driver, inst], env=env, timeout=300)


def gateway_syntax(src, env):
    path = os.path.join(src, 'app', 'channels', 'feishu_gateway', 'gateway.mjs')
    if not os.path.exists(path):
        return {'ok': False, 'error': 'gateway.mjs missing'}
    r = sh(['node', '--check', path], env=env, timeout=20)
    return {'ok': r.returncode == 0, 'node_major': node_major(env), 'error': (r.stdout + r.stderr).strip()[-500:] if r.returncode else ''}


def main(argv=None):
    argv = argv or sys.argv[1:]
    src = os.path.realpath(argv[0] if argv else '/src')
    base = os.path.realpath(argv[1] if len(argv) > 1 else '/work/matrix')
    os.makedirs(base, exist_ok=True)
    fx = make_fakes(base)
    env = make_env(base, fx)
    for safe in (src, os.path.join(src, '.git')):
        must_sh(['git', 'config', '--global', '--add', 'safe.directory', safe], env=env)
    from_ref = matrix_from_ref(src, env=env)
    head = must_sh(['git', '-C', src, 'rev-parse', 'HEAD'], env=env, timeout=30).stdout.strip()
    result = {'ok': False, 'from': from_ref, 'steps': {}, 'env': {}}
    result['env'] = {
        'python': sys.version.split()[0],
        'node_major': node_major(env),
        'sh': os.path.realpath('/bin/sh'),
        'channel': os.environ.get('LM_CHANNEL', 'fake'),
        'transport': os.environ.get('LM_TRANSPORT', ''),
    }
    try:
        result['env']['gateway_syntax_old_node'] = gateway_syntax(src, env)
        origin, worksrc = prepare_repos(base, src, env, from_ref)
        answers, inst, workdir = answers_file(base)
        os.makedirs(workdir, exist_ok=True)
        r = sh([sys.executable, os.path.join(worksrc, 'scripts', 'setup.py'), '--answers', answers], cwd=worksrc, env=env, timeout=240)
        result['steps']['install_old'] = {'ok': r.returncode == 0 and os.path.exists(os.path.join(inst, 'bridge.py')),
                                          'rc': r.returncode, 'tail': (r.stdout + r.stderr).strip()[-2500:]}
        if not result['steps']['install_old']['ok']:
            raise SystemExit(1)
        patch_fake_channel(inst)
        seed_no_network_updates(inst)
        r = sh([sys.executable, os.path.join(worksrc, 'scripts', 'scaffold.py'), inst], cwd=worksrc, env=env, timeout=120)
        result['steps']['fake_rescaffold_old'] = {'ok': r.returncode == 0, 'rc': r.returncode, 'tail': (r.stdout + r.stderr).strip()[-1200:]}
        svc = start_service(inst, env, base, 'installed')
        result['steps']['service_old_before_upgrade'] = svc
        must_sh(['git', '--git-dir', origin, 'fetch', '-q', '-f', src, 'HEAD:refs/heads/main'], env=env, timeout=180)
        r = run_upgrade(base, inst, env)
        line = (r.stdout or '').strip().splitlines()
        try:
            st = json.loads(line[-1]) if line else {}
        except ValueError:
            st = {}
        result['steps']['upgrade'] = {'ok': r.returncode == 0, 'rc': r.returncode, 'status': st.get('status'),
                                      'tail': (r.stdout + r.stderr).strip()[-2500:]}
        if r.returncode == 0:
            svc = start_service(inst, env, base, 'upgraded', expect_commit=head)
            result['steps']['service_after'] = svc

        currentsrc = os.path.join(base, 'currentsrc')
        must_sh(['git', 'clone', '-q', src, currentsrc], env=env, timeout=180)
        fresh_answers, fresh_inst, fresh_workdir = answers_file(base, '-fresh')
        os.makedirs(fresh_workdir, exist_ok=True)
        r = sh([sys.executable, os.path.join(currentsrc, 'scripts', 'setup.py'), '--answers', fresh_answers], cwd=currentsrc, env=env, timeout=240)
        result['steps']['install'] = {'ok': r.returncode == 0 and os.path.exists(os.path.join(fresh_inst, 'bridge.py')),
                                      'rc': r.returncode, 'tail': (r.stdout + r.stderr).strip()[-2500:]}
        if result['steps']['install']['ok']:
            patch_fake_channel(fresh_inst)
            seed_no_network_updates(fresh_inst)
            svc = start_service(fresh_inst, env, base, 'fresh')
            result['steps']['service_fresh'] = svc
        result['ok'] = all((result['steps'].get(k) or {}).get('ok') for k in ('install', 'service_fresh', 'upgrade', 'service_after'))
        return 0 if result['ok'] else 1
    except SystemExit as e:
        return int(e.code or 0)
    except Exception as e:
        result['error'] = str(e)
        return 1
    finally:
        out = os.path.join(base, 'result.json')
        with open(out, 'w', encoding='utf-8') as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    sys.exit(main())
