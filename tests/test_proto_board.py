"""YCP v1 看板、任务清单、PR 结构化落盘与对话自配置事件的行为测试。

Input:  test_accept_flow.Inst 临时实例（纯 app 渠道、假命令）、app/proto_board.py、app/proto_handlers.py、app/proto.py、
        app/tasks_finish.py、app/tasks_tree_ops.py、scripts/scaffold.py、scripts/cli.py
Output: unittest 结果
Pos:    tests/ 下的行为测试。不连 IM、不调真模型；覆盖 bot.board.snapshot、bot.tasks.list、结构化 mr 写入、
        空项目路由兜底、appliedOps/uiPrompt 与增强的 bot.task.progress、老任务懒解析与脱敏、真实 scaffold
        实例经 --standalone 子进程的端到端协议调用。
"""
import json, os, queue, socket, subprocess, sys, tempfile, threading, time, types, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
from app import proto as PP  # noqa: E402
from app import proto_handlers as PH  # noqa: E402
from app import proto_wire as PW  # noqa: E402
from app.platforms.base import MergeRequest  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def _stop_proc(proc):
    if proc.poll() is None:
        proc.terminate()
        try: proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill(); proc.wait(timeout=5)
    for stream in (proc.stdin, proc.stdout, proc.stderr):
        try:
            if stream is not None: stream.close()
        except OSError: pass


def app_only(cfg):
    cfg['channels'].setdefault('app', {})
    cfg['channels']['app'].update({'enabled': True, 'owner_id': 'app_owner_test'})
    cfg['channels']['wecom']['enabled'] = False
    cfg['channels']['feishu']['enabled'] = False


BOARD_KEYS = {"taskId", "ref", "projectId", "projectName", "title", "status", "column", "stageLabel",
              "memberId", "assigneeName", "harness", "model", "branch", "waitWhy", "updatedAt",
              "elapsedSec", "mr", "pendingApprovalId"}


class TestProtoBoard(unittest.TestCase):
    def setUp(self):
        self.e = A.Inst(self, cfg_patch=app_only, lead=True)
        self.e.b.FEISHU_ON = False
        self.b, self.t = self.e.b, self.e.t
        self.h = PH.ProtoHandlers(self.b, PW.EventHub())

    def call(self, method, params=None):
        return self.h.dispatch(method, params or {}, threading.Event())

    def expect_error(self, code, method, params, data_code=None):
        with self.assertRaises(PW.YcpError) as cm:
            self.h.dispatch(method, params, threading.Event())
        self.assertEqual(code, cm.exception.code, cm.exception)
        if data_code:
            self.assertEqual(data_code, cm.exception.data_code, cm.exception)
        return cm.exception

    def test_board_snapshot_and_columns(self):
        lead = self.t.members.lead_of(self.t._me(), 'proj')['name']
        other_dir = self.e.work / 'other'
        other_dir.mkdir(exist_ok=True)
        d = self.t.members.pload(self.t._me())
        d['empty'] = {'repo': str(self.e.work / 'empty'), 'repos': [str(self.e.work / 'empty')]}
        self.t.members.psave(self.t._me(), d)
        q = self.e.task(title='排队中', status='approved', wait_why='等名额')
        r = self.e.task(title=f'跑着 {self.e.inst} token=SECRET-PLAIN-1', status='running')
        self.t.update(r['id'], _touch=False, member=lead)
        w = self.e.task(title='等回复', status='waiting', wait_why='等回复')
        done = self.e.task(title='做完了', status='done')
        old = self.e.task(title='老任务', status='done')
        self.t.event(old['id'], 'done', '合并请求：https://github.com/acme/repo/pull/12')
        old10 = self.e.task(title='十天前', status='done')
        ts = time.time() - 10 * 86400
        self.t.update(old10['id'], _touch=False, updated=ts, finished=ts)
        merged = self.e.task(title='已合并', status='done', mr={
            'url': 'https://github.com/acme/repo/pull/3', 'number': 3, 'platform': 'github', 'state': 'merged',
            'branch': 'bot/m', 'target': 'main', 'repo': '/home/alice/private'})
        open_pr = self.e.task(title='开着 PR', status='done', mr={
            'url': 'https://github.com/acme/repo/pull/4', 'number': '4', 'platform': 'github', 'state': 'draft',
            'branch': 'bot/p', 'target': 'main'})
        sup = self.e.task(title='被顶替', status='done')
        self.t.update(sup['id'], _touch=False, superseded_by=done['id'])
        canc = self.e.task(title='取消旧尝试', status='cancelled', cancelled_from='failed')
        cleaned = self.e.task(title='已清理', status='done')
        self.t.update(cleaned['id'], _touch=False, cleaned=time.time())
        other = self.e.task(title='别的项目', repo=str(other_dir), status='running')
        P = self.t._mod('perms')
        st, pid = P.ask(self.t._me(), '改配置', '等批', [], {'type': 'task', 'ref': w['id']}, subject=lead)
        self.assertEqual('pending', st)

        task_json_before = json.loads((self.e.inst / 'state' / 'tasks' / str(old['id']) / 'task.json').read_text(encoding='utf-8'))
        self.assertNotIn('mr', task_json_before)
        snap = self.call('bot.board.snapshot', {})
        self.assertEqual('7d', snap['range'])
        self.assertTrue(snap['bootId'] and snap['generatedAt'].endswith('Z'))
        self.assertEqual({'bootId', 'seq', 'generatedAt', 'range', 'summary', 'projects', 'columns', 'mergedDeliveries'}, set(snap))
        blob = json.dumps(snap, ensure_ascii=False)
        self.assertNotIn('SECRET-PLAIN-1', blob)
        self.assertNotIn(str(self.e.inst), blob)
        self.assertNotIn('/home/alice/private', blob)
        self.assertEqual(2, snap['summary']['openPrCount'])
        self.assertEqual(1, snap['summary']['mergedInRangeCount'])
        self.assertEqual(1, snap['summary']['mergedPrsCount'])
        self.assertGreaterEqual(snap['summary']['runningCount'], 2)
        self.assertEqual(1, snap['summary']['waitingHumanCount'])
        cols = snap['columns']
        self.assertEqual([q['id']], [x['taskId'] for x in cols['queued']])
        self.assertIn(r['id'], [x['taskId'] for x in cols['running']])
        self.assertIn(other['id'], [x['taskId'] for x in cols['running']])
        waiting = next(x for x in cols['waiting_human'] if x['taskId'] == w['id'])
        self.assertEqual(pid, waiting['pendingApprovalId'])
        self.assertEqual(BOARD_KEYS, set(waiting))
        self.assertFalse({'children', 'subtasks', 'subTasks'} & set(waiting))
        done_ids = {x['taskId'] for x in cols['done_recent']}
        self.assertTrue({done['id'], old['id'], merged['id'], open_pr['id']} <= done_ids)
        for excluded in (old10['id'], sup['id'], canc['id'], cleaned['id']):
            self.assertNotIn(excluded, done_ids)
        lazy = next(x for x in cols['done_recent'] if x['taskId'] == old['id'])
        self.assertEqual({'url': 'https://github.com/acme/repo/pull/12', 'number': 12, 'platform': 'github',
                          'state': 'draft', 'branch': old['branch'], 'target': ''}, lazy['mr'])
        task_json_after = json.loads((self.e.inst / 'state' / 'tasks' / str(old['id']) / 'task.json').read_text(encoding='utf-8'))
        self.assertNotIn('mr', task_json_after, '老任务懒解析不改写 task.json')
        projects = {p['projectId']: p for p in snap['projects']}
        self.assertIn('empty', projects)
        self.assertEqual(0, projects['empty']['totalCount'])
        self.assertIsNone(projects['empty']['leadMemberId'])
        self.assertIn('other', projects)
        self.assertEqual(lead, projects['proj']['leadMemberId'])
        self.assertEqual(1, projects['proj']['runningCount'])
        self.assertEqual(1, projects['proj']['waitingHumanCount'])
        self.assertEqual(2, projects['proj']['openPrCount'])
        self.assertEqual(1, len(snap['mergedDeliveries']))
        self.assertEqual(merged['id'], snap['mergedDeliveries'][0]['taskId'])

        snap30 = self.call('bot.board.snapshot', {'range': '30d'})
        self.assertIn(old10['id'], {x['taskId'] for x in snap30['columns']['done_recent']})
        only_other = self.call('bot.board.snapshot', {'project': 'other'})
        self.assertEqual(['other'], [p['projectId'] for p in only_other['projects']])
        self.assertEqual([other['id']], [x['taskId'] for x in only_other['columns']['running']])
        self.expect_error(-32602, 'bot.board.snapshot', {'range': '1y'}, 'INVALID_PARAMS')
        self.expect_error(-32602, 'bot.board.snapshot', {'project': 3}, 'INVALID_PARAMS')

    def test_tasks_list_filters_and_validation(self):
        other_dir = self.e.work / 'other'
        other_dir.mkdir(exist_ok=True)
        a = self.e.task(title='跑着', status='running')
        b = self.e.task(title='做完', status='done')
        c = self.e.task(title='别项目', repo=str(other_dir), status='waiting')
        all_ = self.call('bot.tasks.list', {})
        self.assertEqual(3, all_['total'])
        self.assertEqual(3, len(all_['tasks']))
        self.assertEqual(BOARD_KEYS, set(all_['tasks'][0]))
        self.assertEqual([b['id']], [x['taskId'] for x in self.call('bot.tasks.list', {'status': 'done'})['tasks']])
        proj = self.call('bot.tasks.list', {'project': 'proj'})
        self.assertEqual(2, proj['total'])
        self.assertTrue({a['id'], b['id']} == {x['taskId'] for x in proj['tasks']})
        both = self.call('bot.tasks.list', {'project': 'proj', 'status': 'running'})
        self.assertEqual((1, [a['id']]), (both['total'], [x['taskId'] for x in both['tasks']]))
        one = self.call('bot.tasks.list', {'limit': 1})
        self.assertEqual(1, len(one['tasks']))
        self.assertEqual(3, one['total'])
        self.assertEqual(max(a['id'], b['id'], c['id']), one['tasks'][0]['taskId'], '默认按新到旧截断')
        self.assertEqual(3, len(self.call('bot.tasks.list', {'limit': 200})['tasks']))
        for bad in ({'limit': 0}, {'limit': 201}, {'limit': '2'}, {'limit': True}, {'project': 1}, {'status': 1}, {'status': 'nope'}):
            with self.subTest(bad=bad):
                self.expect_error(-32602, 'bot.tasks.list', bad, 'INVALID_PARAMS')

    def test_mr_persisted_on_publish(self):
        tok = self.e.home / '.config' / 'codeup' / 'token'
        tok.parent.mkdir(parents=True, exist_ok=True); tok.write_text('tok-test\n', encoding='utf-8'); os.chmod(tok, 0o600)
        task = self.e.task(title='建 MR 的任务', status='running', base='origin/main')
        branch = task['branch']

        def fake_git(repo, *a):
            if a[:1] == ('remote',) and len(a) == 1:
                return types.SimpleNamespace(returncode=0, stdout='origin\n', stderr='')
            if a[:2] == ('remote', 'get-url'):
                return types.SimpleNamespace(returncode=0, stdout='https://codeup.aliyun.com/org/path/repo.git\n', stderr='')
            return types.SimpleNamespace(returncode=0, stdout='', stderr='')

        def fake_create(repo, source, target, title, body, draft=True, run=None, cwd='', cfg=None, **kw):
            tgt = target or 'master'
            url = 'https://codeup.aliyun.com/org/path/repo/change_requests/7'
            text = f'草稿合并请求 !7：{source} → {tgt}\n{url}'
            return types.SimpleNamespace(platform='codeup', source=source, target=tgt, draft=draft,
                                         number='7', url=url, text=text)

        codeup = self.t.platforms.get('codeup')
        fake_platform = types.SimpleNamespace(name='codeup', caps=codeup.caps, create_mr=fake_create)
        with mock.patch.object(self.t, 'git', side_effect=fake_git), mock.patch.object(self.t.platforms, 'of_repo', return_value=fake_platform):
            out = self.t.agent_publish(task, '总结')
            self.assertTrue(out.startswith('服务已推送分支并建草稿合并请求：'), out)
            saved = self.t.load(task['id'])['mr']
            self.assertEqual({'url': 'https://codeup.aliyun.com/org/path/repo/change_requests/7', 'number': 7,
                              'platform': 'codeup', 'state': 'draft', 'branch': branch, 'target': 'main'}, saved)
            second = self.e.task(title='直接建 MR', status='running', base='origin/main')
            receipt = self.t.create_mr(['--title', '标题', '--body', '正文', '--repo', str(self.e.repo), '--branch', second['branch']])
            self.assertEqual(f'草稿合并请求 !7：{second["branch"]} → master\nhttps://codeup.aliyun.com/org/path/repo/change_requests/7', receipt)
            self.assertEqual(7, self.t.load(second['id'])['mr']['number'])
            self.assertEqual(second['branch'], self.t.load(second['id'])['mr']['branch'])
            with mock.patch.object(fake_platform, 'create_mr', return_value=types.SimpleNamespace(
                    platform='codeup', source=second['branch'], target='main', draft=True, number='', url='', text='无链接回执')):
                third = self.e.task(title='无链接', status='running', base='origin/main')
                self.assertEqual('无链接回执', self.t.create_mr(['--title', '标题', '--body', '正文', '--repo', str(self.e.repo), '--branch', third['branch']]))
                rec = self.t.load(third['id'])['mr']
                self.assertEqual(('', None, 'draft'), (rec['url'], rec['number'], rec['state']))

    def test_empty_project_routes_to_coordinator_fallback(self):
        lead = self.t.members.lead_of(self.t._me(), 'proj')['name']
        d = self.t.members.pload(self.t._me())
        d['emptyproj'] = {'repo': str(self.e.work / 'emptyproj'), 'repos': [str(self.e.work / 'emptyproj')]}
        self.t.members.psave(self.t._me(), d)
        sent = []
        self.b.dispatch = lambda ev: sent.append(dict(ev)) or 'queued'
        res = self.call('bot.chat.send', {'target': 'project:emptyproj', 'text': '你好', 'clientMsgId': 'fb1'})
        self.assertEqual(('project:emptyproj', True, 'coordinator_fallback'),
                         (res['routedTo'], res['accepted'], res['routedVia']))
        ev = sent[0]
        self.assertEqual('coordinator', ev['proto_target'])
        self.assertEqual('emptyproj', ev['proto_project'])
        self.assertNotIn('proto_member', ev)
        self.assertEqual(ev['message_id'], res['turnId'])
        hist = self.call('bot.chat.history', {'target': 'project:emptyproj'})
        self.assertEqual(['你好'], [m['text'] for m in hist['messages']])
        self.assertEqual(res, self.call('bot.chat.send', {'target': 'project:emptyproj', 'text': '你好', 'clientMsgId': 'fb1'}))
        self.assertEqual(1, len(sent), '同键重放不再派发')
        self.expect_error(-32002, 'bot.chat.send', {'target': 'project:ghost', 'text': 'x', 'clientMsgId': 'g1'}, 'NOT_FOUND')
        self.expect_error(-32002, 'bot.chat.send', {'target': 'member:nobody', 'text': 'x', 'clientMsgId': 'm1'}, 'NOT_FOUND')
        res2 = self.call('bot.chat.send', {'target': 'project:proj', 'text': '给负责人', 'clientMsgId': 'p1'})
        self.assertEqual('project:proj', res2['routedTo'])
        self.assertNotIn('routedVia', res2)
        self.assertEqual(lead, sent[-1]['proto_member'])
        self.assertNotIn('proto_target', sent[-1])
        with mock.patch.dict(os.environ, {'YCP_BLOCKED_HARNESSES': 'claude'}):
            exc = self.expect_error(-32004, 'bot.chat.send', {'target': 'member:' + lead, 'text': 'x', 'clientMsgId': 'b1'}, 'POLICY_BLOCKED')
            self.assertEqual(126, exc.data.get('exitCode'))
            self.assertEqual('blocked_harness', exc.data.get('policy'))

    def test_applied_ops_and_task_progress_events(self):
        server = PP.ProtoServer(self.b)
        events = []
        server.hub.publish = lambda typ, data: events.append((typ, data))
        ops = [{'op': 'set_stream', 'summary': '已设置 token=SECRET-OPS-1', 'reversible': True,
                'undoHint': '再改回来', 'extra': '/home/alice/private'}]
        ui = {'kind': 'secret_form', 'channel': 'feishu', 'title': '配置密钥', 'fields': [
            {'name': 'app_secret', 'label': 'App Secret', 'type': 'password'}],
            'secret': 'SECRET-UI-PLAIN', 'value': 'SECRET-UI-PLAIN'}
        self.assertTrue(server._on_channel_event({
            'type': 'bot.message.final', 'channel': 'app', 'turnId': 't-ui', 'msgSeq': 1, 'text': '好了',
            'appliedOps': ops, 'uiPrompt': ui}))
        typ, data = events[-1]
        self.assertEqual('bot.message.final', typ)
        self.assertEqual('t-ui', data['turnId'])
        self.assertEqual([{'op': 'set_stream', 'summary': '已设置 token=***', 'reversible': True,
                           'undoHint': '再改回来'}], data['appliedOps'])
        self.assertEqual('secret_form', data['uiPrompt']['kind'])
        self.assertEqual('feishu', data['uiPrompt']['channel'])
        self.assertEqual('配置密钥', data['uiPrompt']['title'])
        self.assertEqual([{'name': 'app_secret', 'label': 'App Secret', 'type': 'password'}], data['uiPrompt']['fields'])
        blob = json.dumps(events, ensure_ascii=False)
        for secret in ('SECRET-OPS-1', 'SECRET-UI-PLAIN', '/home/alice/private'):
            self.assertNotIn(secret, blob)

        server.record_outbound('app', 'coordinator', '完成', 't-out', 1,
                               applied_ops=[{'op': 'set', 'summary': '小改', 'reversible': True}],
                               ui_prompt={'kind': 'secret_form', 'channel': 'wecom', 'title': '配置', 'fields': ['app_secret']})
        typ, data = events[-1]
        self.assertEqual('bot.message.final', typ)
        self.assertEqual([{'op': 'set', 'summary': '小改', 'reversible': True}], data['appliedOps'])
        self.assertEqual('secret_form', data['uiPrompt']['kind'])
        server.record_outbound('app', 'coordinator', '别名', 't-out2', 1, **{
            'appliedOps': [{'op': 'undo', 'summary': '撤回', 'reversible': False}],
            'uiPrompt': {'kind': 'secret_form', 'channel': 'feishu', 'title': '配置', 'fields': []}})
        self.assertEqual('undo', events[-1][1]['appliedOps'][0]['op'])

        server.emit_task_progress({'taskId': 7, 'ref': 'proj#7', 'project': 'proj', 'status': 'running',
                                   'eventKind': 'progress', 'summary': '第一段', 'externalRef': {'source': 'app'},
                                   'title': '带标题', 'memberId': 'm1', 'waitWhy': '等回复',
                                   'mr': {'url': 'https://github.com/acme/repo/pull/5', 'number': 5, 'platform': 'github',
                                          'state': 'open', 'branch': 'bot/x', 'target': 'main', 'repo': '/home/alice/x'}})
        typ, data = events[-1]
        self.assertEqual('bot.task.progress', typ)
        self.assertEqual(('proj#7', 'proj', 'running', 'progress', '第一段'), (
            data['ref'], data['project'], data['status'], data['eventKind'], data['summary']))
        self.assertEqual({'source': 'app'}, data['externalRef'])
        self.assertEqual(('带标题', 'm1', '等回复'), (data['title'], data['memberId'], data['waitWhy']))
        self.assertEqual({'url': 'https://github.com/acme/repo/pull/5', 'number': 5, 'platform': 'github',
                          'state': 'open', 'branch': 'bot/x', 'target': 'main'}, data['mr'])
        self.assertNotIn('/home/alice/x', json.dumps(events, ensure_ascii=False))
        server.emit_task_progress({'taskId': 8, 'ref': 'proj#8', 'project': 'proj', 'status': 'done'})
        old_data = events[-1][1]
        self.assertEqual(('proj#8', 'proj', 'done'), (old_data['ref'], old_data['project'], old_data['status']))
        for absent in ('title', 'memberId', 'waitWhy', 'mr'):
            self.assertNotIn(absent, old_data)

        e2 = A.Inst(self, cfg_patch=app_only, lead=True)
        srv = e2.b.proto_start()
        self.assertIsNotNone(srv)
        self.addCleanup(lambda: e2.b.proto_stop())
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); sock.settimeout(10)
        sock.connect(str(e2.inst / 'state' / 'proto.sock'))
        self.addCleanup(sock.close)
        rf = sock.makefile('rb'); ready = json.loads(rf.readline().decode('utf-8'))
        self.assertEqual('ycp/ready', ready['method'])
        sock.sendall((json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
                                  'params': {'protocolVersion': '1.0', 'clientInfo': {'name': 'board-test', 'version': '1'}}}) + '\n').encode())
        init = json.loads(rf.readline().decode('utf-8'))['result']
        self.assertEqual({'bot': True, 'board': True, 'subscriptions': 'ycp/subscribe'}, init['capabilities'])
        sock.sendall((json.dumps({'jsonrpc': '2.0', 'id': 2, 'method': 'bot.board.snapshot', 'params': {}}) + '\n').encode())
        board = json.loads(rf.readline().decode('utf-8'))['result']
        self.assertEqual({'bootId', 'seq', 'generatedAt', 'range', 'summary', 'projects', 'columns', 'mergedDeliveries'}, set(board))
        sock.sendall((json.dumps({'jsonrpc': '2.0', 'id': 3, 'method': 'ycp/shutdown', 'params': {}}) + '\n').encode())
        self.assertEqual({'ok': True}, json.loads(rf.readline().decode('utf-8'))['result'])

    def test_mr_github_empty_number_backfilled_and_non_mr_urls_ignored(self):
        plain = self.e.task(title='只写了仓库和 issue', status='done')
        self.t.event(plain['id'], 'done', '详见 https://github.com/acme/repo 和 https://github.com/acme/repo/issues/5')
        snap = self.call('bot.board.snapshot', {})
        item = next(x for x in snap['columns']['done_recent'] if x['taskId'] == plain['id'])
        self.assertIsNone(item['mr'])
        self.assertEqual(0, snap['summary']['openPrCount'])
        with_pr = self.e.task(title='老任务带 PR', status='done')
        self.t.event(with_pr['id'], 'done', '合并请求：https://github.com/acme/repo/pull/12')
        snap = self.call('bot.board.snapshot', {})
        item = next(x for x in snap['columns']['done_recent'] if x['taskId'] == with_pr['id'])
        self.assertEqual((12, 'github'), (item['mr']['number'], item['mr']['platform']))
        self.assertEqual(1, snap['summary']['openPrCount'])

        task = self.e.task(title='GitHub 空号回填', status='running', base='origin/main')

        def fake_git(repo, *a):
            if a[:2] == ('remote', 'get-url'):
                return types.SimpleNamespace(returncode=0, stdout='https://github.com/acme/repo.git\n', stderr='')
            return types.SimpleNamespace(returncode=0, stdout='', stderr='')

        def fake_create(repo, source, target, title, body, draft=True, run=None, cwd='', cfg=None, **kw):
            url = 'https://github.com/acme/repo/pull/12'
            return MergeRequest(platform='github', repo=self.t.platforms.ref('https://github.com/acme/repo.git'),
                                source=source, target=target or 'main', title=title, body=body, draft=draft,
                                number='', url=url, text=f'草稿合并请求：{url}')

        codeup = self.t.platforms.get('codeup')
        fake_platform = types.SimpleNamespace(name='github', caps=codeup.caps, create_mr=fake_create)
        with mock.patch.object(self.t, 'git', side_effect=fake_git), mock.patch.object(self.t.platforms, 'of_repo', return_value=fake_platform):
            self.t.create_mr(['--title', '标题', '--body', '正文', '--repo', str(self.e.repo), '--branch', task['branch']])
        saved = self.t.load(task['id'])['mr']
        self.assertEqual((12, 'github', 'https://github.com/acme/repo/pull/12'),
                         (saved['number'], saved['platform'], saved['url']))

    def test_scaffolded_instance_runs_board_snapshot_over_standalone_proto(self):
        """真实 scaffold 生成的实例顶层有 proto_board.py 软链；--standalone 子进程里看板与任务清单可用。"""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        home, inst, work = base / 'home', base / 'home' / 'bots' / 'demo', base / 'work'
        inst.mkdir(parents=True); work.mkdir(); (inst / 'state').mkdir()
        cfg = {'name': '测试助理', 'owner_name': '小王', 'language': 'zh', 'timezone': 'Asia/Shanghai',
               'workdir': str(work), 'channels': {'feishu': {'enabled': False}, 'wecom': {'enabled': False},
                                                   'app': {'enabled': True, 'owner_id': 'app_owner_test'}},
               'tasks': {'enabled': False}, 'ambient': {'enabled': False}, 'private': {'paths': []}}
        (inst / 'config.json').write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
        env = {k: v for k, v in os.environ.items() if not k.startswith('FCB')}
        env.update({'HOME': str(home), 'PATH': A.sys_path()})
        r = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'scaffold.py'), str(inst), '--no-npm'],
                           capture_output=True, text=True, env=env, timeout=120)
        self.assertEqual(0, r.returncode, (r.stdout + r.stderr)[-1000:])
        link = inst / 'proto_board.py'
        self.assertTrue(link.is_symlink(), 'scaffold 要在实例顶层建 proto_board.py 软链')
        self.assertEqual('current/proto_board.py', os.readlink(link))
        self.assertTrue(link.is_file(), 'proto_board.py 软链要指向有效文件')

        err_path = base / 'standalone.stderr'
        with open(err_path, 'wb') as errf:
            proc = subprocess.Popen([sys.executable, str(ROOT / 'scripts' / 'cli.py'), 'proto', '--instance', str(inst), '--standalone'],
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errf, env=env, cwd=str(inst))
        self.addCleanup(_stop_proc, proc)
        lines = queue.Queue()

        def pump():
            while True:
                raw = proc.stdout.readline()
                lines.put(raw or None)
                if not raw: break
        threading.Thread(target=pump, daemon=True).start()

        def err_tail():
            return err_path.read_text(encoding='utf-8', errors='replace')[-1000:]

        def next_msg():
            try: raw = lines.get(timeout=30)
            except queue.Empty: self.fail('等待协议消息超时：' + err_tail())
            self.assertIsNotNone(raw, '协议流提前关闭：' + err_tail())
            msg = json.loads(raw.decode('utf-8'))
            self.assertEqual('2.0', msg.get('jsonrpc'))
            return msg

        self.assertEqual('ycp/ready', next_msg().get('method'))
        seq = 0

        def rpc(method, params):
            nonlocal seq
            seq += 1
            proc.stdin.write((json.dumps({'jsonrpc': '2.0', 'id': seq, 'method': method, 'params': params}) + '\n').encode('utf-8'))
            proc.stdin.flush()
            while True:
                msg = next_msg()
                if msg.get('id') == seq: return msg

        init = rpc('initialize', {'protocolVersion': '1.0', 'clientInfo': {'name': 'board-e2e', 'version': '1'}})
        self.assertNotIn('error', init, init)
        self.assertIs(True, init['result']['capabilities'].get('board'))
        snap_msg = rpc('bot.board.snapshot', {})
        self.assertNotIn('board model is unavailable', json.dumps(snap_msg, ensure_ascii=False))
        self.assertNotIn('error', snap_msg, snap_msg)
        snap = snap_msg['result']
        self.assertEqual({'bootId', 'seq', 'generatedAt', 'range', 'summary', 'projects', 'columns', 'mergedDeliveries'}, set(snap))
        self.assertEqual({'queued', 'running', 'waiting_human', 'done_recent'}, set(snap['columns']))
        tasks_msg = rpc('bot.tasks.list', {})
        self.assertNotIn('board model is unavailable', json.dumps(tasks_msg, ensure_ascii=False))
        self.assertNotIn('error', tasks_msg, tasks_msg)
        self.assertEqual({'tasks': [], 'total': 0}, tasks_msg['result'])
        down = rpc('ycp/shutdown', {})
        self.assertEqual({'ok': True}, down['result'])
        proc.stdin.close()
        self.assertEqual(0, proc.wait(timeout=30), err_tail())
        self.assertNotIn('Traceback', err_path.read_text(encoding='utf-8', errors='replace'))
