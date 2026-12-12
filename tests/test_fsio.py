"""fsio.write：原子换掉整个文件、0600 权限、不跟软链接、写失败抛错且不留临时文件、write_json 不转义中文；fsio.bump：只增不减的编号，计数文件没了或写坏时不回退（#49）；fsio.read / fsio.create：读不跟软链接，独占新建不覆盖；patch_json：只补/换点名的键，排版和权限留下。

Input:  app/ 下被测模块（按文件路径加载）；全是假数据，不连任何服务
Output: unittest 结果
Pos:    tests/ 下的行为测试，内容全是虚构的。write 是实例状态原子写的唯一入口，tests/test_state_atomic_ratchet.py 只看写法，这里的几条钉住它实际做对了什么
"""
import errno, importlib.util, json, multiprocessing, os, stat, sys, tempfile, time, unittest
from pathlib import Path
from unittest import mock

APP = Path(__file__).resolve().parent.parent / 'app'


def load(name):
    sp = importlib.util.spec_from_file_location('t_' + name, APP / (name + '.py'))
    m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m); return m


F = load('fsio')


class WriteTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup)
        self.dir, self.p = Path(d.name), Path(d.name) / 'state.json'

    def mode(self, p): return oct(stat.S_IMODE(os.stat(p).st_mode))

    def test_replaces_whole_file_and_leaves_no_temp(self):
        self.p.write_text('old', encoding='utf-8')
        F.write(self.p, '新内容')
        self.assertEqual(self.p.read_text(encoding='utf-8'), '新内容')
        self.assertEqual(os.listdir(self.dir), ['state.json'])

    def test_private_mode_applies_to_new_and_replaced_files(self):
        old = os.umask(0o022); self.addCleanup(os.umask, old)
        F.write(self.p, 'a', 0o600)
        self.assertEqual(self.mode(self.p), '0o600')
        F.write(self.p, 'b')
        self.assertEqual(self.mode(self.p), '0o644', '不传权限时跟 open 的默认值一样')
        F.write(self.p, 'c', 0o600)   # 换上去的是新建的文件：权限取这次的参数，不沿用被换掉的那个
        self.assertEqual(self.mode(self.p), '0o600')

    def test_write_json_keeps_chinese_as_is(self):
        """write_json 不转义中文，缩进按参数来：状态文件是给人读、给人看 diff 的，转成 \\uXXXX 就没法看了。"""
        obj = {'名字': '中文值', '列表': ['甲', 1, None]}
        F.write_json(self.p, obj, 1)
        text = self.p.read_text(encoding='utf-8')
        self.assertEqual(text, '{\n "名字": "中文值",\n "列表": [\n  "甲",\n  1,\n  null\n ]\n}')
        self.assertEqual(json.loads(text), obj)
        F.write_json(self.p, obj)
        self.assertEqual(self.p.read_text(encoding='utf-8'), '{"名字": "中文值", "列表": ["甲", 1, null]}')

    def test_symlink_target_is_replaced_not_followed(self):
        victim = self.dir / 'victim.txt'; victim.write_text('keep', encoding='utf-8')
        os.symlink(victim, self.p)
        F.write(self.p, 'new')
        self.assertEqual(victim.read_text(encoding='utf-8'), 'keep', '软链接指的文件不能被写')
        self.assertFalse(self.p.is_symlink()); self.assertEqual(self.p.read_text(encoding='utf-8'), 'new')

    def test_write_does_not_follow_a_symlink_planted_at_the_temp_name(self):
        """临时名上预先摆的软链接也不跟：打开就报错，链接指的文件一个字节不动。
        这里有两道防线：O_EXCL 先挡（EEXIST），哪天 O_EXCL 没了还有 O_NOFOLLOW（ELOOP）。两道旗标各自在不在，由棘轮的 EntryTest 看。"""
        victim = self.dir / 'victim.txt'; victim.write_text('keep', encoding='utf-8')
        os.symlink(victim, self.dir / 'state.json.deadbeef.tmp')
        with mock.patch.object(F.secrets, 'token_hex', return_value='deadbeef'):   # 临时名可预测了，链接才摆得下
            with self.assertRaises(OSError) as caught: F.write(self.p, 'new')
        self.assertIn(caught.exception.errno, (errno.EEXIST, errno.ELOOP))
        self.assertEqual(victim.read_text(encoding='utf-8'), 'keep', '顺着链接写，这个文件就被改了')
        self.assertFalse(self.p.exists())

    def test_write_failure_raises_and_leaves_no_temp_file(self):
        """写失败的三个位置：建临时文件就被拒、写的时候盘满、换名的时候目标是个目录。都要抛出来，临时文件删掉，原文件不动。"""
        self.p.write_text('old', encoding='utf-8')
        target = self.dir / 'occupied'; target.mkdir(); (target / 'x').write_text('stay', encoding='utf-8')
        intact = lambda: (self.assertEqual(sorted(os.listdir(self.dir)), ['occupied', 'state.json']), self.assertEqual(self.p.read_text(encoding='utf-8'), 'old'))
        real_fdopen = os.fdopen

        class NoSpace:
            def __init__(self, f): self.f = f
            def __enter__(self): return self
            def __exit__(self, *a): self.f.close()
            def write(self, s): raise OSError(errno.ENOSPC, 'No space left on device')

        if os.geteuid() != 0:   # root 不受目录权限限制，这一种在 root 下造不出来
            os.chmod(self.dir, 0o500)
            try:
                with self.assertRaises(PermissionError): F.write(self.p, 'new')
            finally: os.chmod(self.dir, 0o755)
            intact()
        with mock.patch.object(F.os, 'fdopen', side_effect=lambda fd, *a, **k: NoSpace(real_fdopen(fd, *a, **k))):
            with self.assertRaises(OSError) as caught: F.write(self.p, 'new')
            self.assertEqual(caught.exception.errno, errno.ENOSPC, '写失败的错要原样抛出来，不能咽下去说写成了')
        intact()
        with self.assertRaises(OSError): F.write(target, 'new')
        intact()


class AtomicWriterTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup)
        self.dir, self.p = Path(d.name), Path(d.name) / 'stream.log.gz'

    def test_close_failure_raises_and_leaves_no_temp_file(self):
        """大文件流式写的缓冲数据可能到 close 才落盘：这时报错也算写失败，临时文件要删掉，不能留半截。"""
        real_fdopen = os.fdopen

        class CloseFails:
            def __init__(self, f): self.f = f
            def write(self, data): return self.f.write(data)
            def close(self):
                self.f.close()
                raise OSError(errno.ENOSPC, 'No space left on device')

        with mock.patch.object(F.os, 'fdopen', side_effect=lambda fd, *a, **k: CloseFails(real_fdopen(fd, *a, **k))):
            with self.assertRaises(OSError) as caught:
                with F.atomic_writer(self.p) as f: f.write(b'x' * 200)
            self.assertEqual(caught.exception.errno, errno.ENOSPC)
        self.assertEqual(os.listdir(self.dir), [], 'close 抛错时临时文件也要删掉')
        self.assertFalse(self.p.exists(), '没写成的内容不能换到目标路径')


class AtomicWriterTwoPhaseTest(unittest.TestCase):
    """两阶段写（close_pending/commit/rollback）：先写大文件、核完条件才换入；放弃就什么都不换。"""

    def setUp(self):
        d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup)
        self.dir, self.p = Path(d.name), Path(d.name) / 'stream.log.gz'

    def writer(self):
        w = F.atomic_writer(self.p)
        f = w.__enter__()
        return w, f

    def test_close_pending_then_commit_lands_content(self):
        w, f = self.writer()
        f.write(b'x' * 200); w.close_pending()
        self.assertFalse(self.p.exists(), 'close_pending 不换入')
        w.commit()
        self.assertEqual(self.p.read_bytes(), b'x' * 200)
        self.assertEqual([x for x in os.listdir(self.dir) if x.endswith('.tmp')], [], '换入后不留临时名')

    def test_rollback_leaves_nothing(self):
        w, f = self.writer()
        f.write(b'x' * 200); w.close_pending()
        w.rollback()
        self.assertFalse(self.p.exists())
        self.assertEqual(os.listdir(self.dir), [], '放弃连临时名也不留')

    def test_close_failure_in_close_pending_cleans_up(self):
        real_fdopen = os.fdopen

        class CloseFails:
            def __init__(self, f): self.f = f
            def write(self, data): return self.f.write(data)
            def close(self):
                self.f.close()
                raise OSError(errno.ENOSPC, 'No space left on device')

        with mock.patch.object(F.os, 'fdopen', side_effect=lambda fd, *a, **k: CloseFails(real_fdopen(fd, *a, **k))):
            w, f = self.writer()
            f.write(b'x' * 200)
            with self.assertRaises(OSError): w.close_pending()
        self.assertEqual(os.listdir(self.dir), [], 'close 失败照样删临时名')
        self.assertFalse(self.p.exists())


class BumpTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup)
        self.p = os.path.join(d.name, 'count.json')

    def test_increments(self):
        self.assertEqual([F.bump(self.p, 'a') for _ in range(3)], [1, 2, 3])

    def test_seen_larger_wins(self):
        F.bump(self.p, 'a')
        self.assertEqual(F.bump(self.p, 'a', seen=[10, 4]), 11)
        self.assertEqual(F.bump(self.p, 'a'), 12)

    def test_seen_smaller_ignored(self):
        for _ in range(5): F.bump(self.p, 'a')
        self.assertEqual(F.bump(self.p, 'a', seen=[2]), 6)

    def test_file_deleted_continues_from_seen(self):
        for _ in range(3): F.bump(self.p, 'a')
        os.unlink(self.p)
        self.assertEqual(F.bump(self.p, 'a', seen=[3]), 4)

    def test_file_deleted_no_seen_restarts(self):
        F.bump(self.p, 'a'); os.unlink(self.p)
        self.assertEqual(F.bump(self.p, 'a'), 1)

    def test_not_json(self):
        Path(self.p).write_text('{坏了', encoding='utf-8')
        self.assertEqual(F.bump(self.p, 'a', seen=[7]), 8)
        self.assertEqual(F.bump(self.p, 'a'), 9)

    def test_not_object(self):
        for raw in ('[1, 2]', '5', 'null', '"x"'):
            Path(self.p).write_text(raw, encoding='utf-8')
            self.assertEqual(F.bump(self.p, 'a', seen=[20]), 21, raw)

    def test_bad_value_for_key(self):
        Path(self.p).write_text('{"a": "abc", "b": 4}', encoding='utf-8')
        self.assertEqual(F.bump(self.p, 'a', seen=[2]), 3)

    def test_bad_value_keeps_other_keys(self):
        # 已知问题：一个键的值写坏时 int() 抛 ValueError，整个文件当坏文件，别的键的计数被清零（这里得 1，应为 5），编号会回退
        Path(self.p).write_text('{"a": "abc", "b": 4}', encoding='utf-8')
        F.bump(self.p, 'a')
        self.assertEqual(F.bump(self.p, 'b'), 5)

    def test_keys_independent(self):
        self.assertEqual([F.bump(self.p, 'a'), F.bump(self.p, 'a'), F.bump(self.p, 'b'), F.bump(self.p, 'a'), F.bump(self.p, 'b')], [1, 2, 1, 3, 2])

    def test_persisted_before_return(self):
        F.bump(self.p, 'a', seen=[41])
        import json
        self.assertEqual(json.loads(Path(self.p).read_text(encoding='utf-8')), {'a': 42})


class ReadCreateTest(unittest.TestCase):
    """fsio.read / fsio.create：读不跟软链接，独占新建不覆盖。"""
    def setUp(self):
        d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup)
        self.d = Path(d.name)

    def test_create_writes_then_refuses_to_replace(self):
        p = self.d / 'a.json'
        F.create(p, b'{"a": 1}')
        self.assertEqual(F.read(p), b'{"a": 1}')
        with self.assertRaises(FileExistsError): F.create(p, b'other')
        self.assertEqual(F.read(p), b'{"a": 1}', '已有的文件原样不动')
        F.create(self.d / 'b.json', '文本'); self.assertEqual(F.read(self.d / 'b.json'), '文本'.encode('utf-8'))

    def test_create_refuses_symlink_without_writing_its_target(self):
        target = self.d / 'target.json'; target.write_bytes(b'wide')
        link = self.d / 'link.json'; os.symlink(target, link)
        with self.assertRaises(FileExistsError): F.create(link, b'narrow')
        self.assertEqual(target.read_bytes(), b'wide', '不跟着软链接写到它指的文件'); self.assertTrue(link.is_symlink(), '软链接本身也不动')
        gone = self.d / 'gone.json'; os.symlink(self.d / 'nope.json', gone)   # 断掉的软链接也算“已经有东西”
        with self.assertRaises(FileExistsError): F.create(gone, b'x')
        self.assertTrue(gone.is_symlink()); self.assertFalse((self.d / 'nope.json').exists())

    def test_create_removes_half_written_file_when_write_fails(self):
        p = self.d / 'half.json'; real = os.fdopen
        def broken(fd, mode='r', *a, **k):
            f = real(fd, mode, *a, **k)
            if 'w' in mode:
                def boom(*a, **k): raise OSError(errno.ENOSPC, 'No space left on device')
                f.write = boom
            return f
        os.fdopen = broken; self.addCleanup(setattr, os, 'fdopen', real)
        with self.assertRaises(OSError): F.create(p, b'x' * 100)
        self.assertFalse(p.exists(), '写了一半出错：自己刚建的那个没写完的删掉，不留半截文件')

    def test_read_returns_raw_bytes_of_regular_file(self):
        p = self.d / 'a.json'; p.write_bytes(b'{"read": []}\r\nx\n')
        self.assertEqual(F.read(p), b'{"read": []}\r\nx\n', '原样的字节，不翻译换行')

    def test_read_refuses_symlinks_directories_pipes_and_missing_files(self):
        real = self.d / 'real.json'; real.write_bytes(b'{}')
        link = self.d / 'link.json'; os.symlink(real, link)
        with self.assertRaises(OSError) as cm: F.read(link)
        self.assertEqual(cm.exception.errno, errno.ELOOP)
        dangling = self.d / 'dangling.json'; os.symlink(self.d / 'nope.json', dangling)
        with self.assertRaises(OSError): F.read(dangling)
        with self.assertRaises(OSError): F.read(self.d)   # 目录
        fifo = self.d / 'fifo'; os.mkfifo(fifo)
        with self.assertRaises(OSError): F.read(fifo)   # 管道：不挂住
        with self.assertRaises(OSError): F.read(self.d / 'missing.json')


class PatchJsonTest(unittest.TestCase):
    """patch_json：只改点名的键；其它键的字节、顺序、空行和权限留下；软链接写它指向的真文件。"""
    def setUp(self):
        d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup)
        self.d, self.p = Path(d.name), Path(d.name) / 'config.json'

    def mode(self, p): return oct(stat.S_IMODE(os.stat(p).st_mode))

    def test_missing_key_reuses_owner_layout_without_reflowing_it(self):
        """主人自己的排版（键之间空行、4 空格缩进）只插入 timezone：原键的顺序、空行数和缩进不变，第一行是有缩进的新键。"""
        text = '{\n\n    "name": "小助理",\n\n    "owner_name": "小王",\n\n    "channels": {"feishu": {"enabled": true}}\n\n}\n'
        self.p.write_text(text, encoding='utf-8')
        self.assertTrue(F.patch_json(self.p, {'timezone': 'Europe/Berlin'}))
        out = self.p.read_text(encoding='utf-8')
        want = '{\n    "timezone": "Europe/Berlin",\n\n    "name": "小助理",\n\n    "owner_name": "小王",\n\n    "channels": {"feishu": {"enabled": true}}\n\n}\n'
        self.assertEqual(out, want)
        self.assertEqual(out.count('\n\n'), text.count('\n\n'))
        self.assertEqual(len(out.splitlines()[1]) - len(out.splitlines()[1].lstrip()), 4)

    def test_nested_patch_preserves_layout_order_blank_lines_and_mode(self):
        text = '{\n    "name": "旧",\n\n    "channels": {\n        "feishu": {"enabled": true, "cards": true},\n        "wecom": {"enabled": false}\n    },\n    "z": [1, 2]\n}\n'
        self.p.write_text(text, encoding='utf-8'); os.chmod(self.p, 0o600)
        self.assertTrue(F.patch_json(self.p, {'name': '新', 'channels': {'wecom': {'enabled': True}}}))
        out = self.p.read_text(encoding='utf-8')
        self.assertIn('"name": "新",\n\n    "channels"', out)
        self.assertLess(out.index('"feishu"'), out.index('"wecom"'))
        self.assertTrue(json.loads(out)['channels']['wecom']['enabled'])
        self.assertEqual(self.mode(self.p), '0o600')

    def test_missing_keys_do_not_reformat_existing_members(self):
        self.p.write_text('{\n  "a": 1,\n\n  "nested": {"x": 1}\n}\n', encoding='utf-8')
        F.patch_json(self.p, {'nested': {'y': 2}, 'tail': {'甲': '乙'}})
        out = self.p.read_text(encoding='utf-8')
        self.assertIn('"a": 1,\n\n  "nested"', out)
        self.assertEqual(json.loads(out)['nested'], {'y': 2, 'x': 1})
        self.assertEqual(json.loads(out)['tail'], {'甲': '乙'})

    def test_missing_keys_are_appended_without_reformatting_existing_members(self):
        self.p.write_text('{\n  "a": 1,\n\n  "nested": {"x": 1}\n}\n', encoding='utf-8')
        F.patch_json(self.p, {'nested': {'y': 2}, 'tail': {'甲': '乙'}})
        out = self.p.read_text(encoding='utf-8')
        self.assertIn('"a": 1,\n\n  "nested"', out)
        self.assertEqual(json.loads(out)['nested'], {'x': 1, 'y': 2})
        self.assertEqual(json.loads(out)['tail'], {'甲': '乙'})

    def test_symlink_writes_real_file_and_keeps_its_mode(self):
        real = self.d / 'real.json'; real.write_text('{"a": 1}\n', encoding='utf-8'); os.chmod(real, 0o640)
        link = self.d / 'link.json'; os.symlink(real, link)
        F.patch_json(link, {'a': 2})
        self.assertEqual(json.loads(real.read_text(encoding='utf-8'))['a'], 2)
        self.assertTrue(link.is_symlink()); self.assertEqual(self.mode(real), '0o640')

    def test_noop_does_not_rewrite_file(self):
        self.p.write_text('{"a": 1}\n', encoding='utf-8'); os.chmod(self.p, 0o600)
        st = os.stat(self.p)
        self.assertFalse(F.patch_json(self.p, {'a': 1}))
        st2 = os.stat(self.p)
        self.assertEqual((st.st_ino, st.st_mtime_ns, st.st_ctime_ns), (st2.st_ino, st2.st_mtime_ns, st2.st_ctime_ns))

    def test_missing_file_is_created_private(self):
        self.assertTrue(F.patch_json(self.p, {'a': {'b': 1}}))
        self.assertEqual(json.loads(self.p.read_text(encoding='utf-8')), {'a': {'b': 1}})
        self.assertEqual(self.mode(self.p), '0o600')

    def test_bool_and_number_are_different_values(self):
        """True 不等于 1、False 不等于 0：撞上这种值也要替换，不当成没变。"""
        self.p.write_text('{"flag": 1, "off": 0}\n', encoding='utf-8')
        self.assertTrue(F.patch_json(self.p, {'flag': True, 'off': False}))
        out = json.loads(self.p.read_text(encoding='utf-8'))
        self.assertIs(out['flag'], True); self.assertIs(out['off'], False)

    def test_read_only_file_is_refused_without_replacing_it(self):
        self.p.write_text('{"a": 1}\n', encoding='utf-8'); os.chmod(self.p, 0o444)
        before = self.p.read_bytes()
        with self.assertRaisesRegex(PermissionError, 'read-only'):
            F.patch_json(self.p, {'a': 2})
        self.assertEqual(self.p.read_bytes(), before)
        self.assertEqual(self.mode(self.p), '0o444')

    def test_concurrent_change_is_merged_on_retry(self):
        """读完后别人先写进另一个键：不盖掉别人的改动，按新内容重算后两个改动都在。"""
        self.p.write_text('{"a": 1}\n', encoding='utf-8')
        real_write = F._write_exact_mode
        def interleaved(path, text, mode):
            cur = json.loads(Path(path).read_text(encoding='utf-8'))
            if 'owner_note' not in cur:
                cur['owner_note'] = 'concurrent'
                real_write(path, json.dumps(cur, ensure_ascii=False) + '\n', mode)
            return real_write(path, text, mode)
        with mock.patch.object(F, '_write_exact_mode', side_effect=interleaved):
            self.assertTrue(F.patch_json(self.p, {'timezone': 'UTC'}))
        out = json.loads(self.p.read_text(encoding='utf-8'))
        self.assertEqual(out['owner_note'], 'concurrent'); self.assertEqual(out['timezone'], 'UTC')
    def test_delete_removes_only_named_keys_and_can_undo_an_append_byte_for_byte(self):
        text = '{\n  "a": 1,\n\n  "nested": {"x": 1}\n}\n'
        self.p.write_text(text, encoding='utf-8')
        F.patch_json(self.p, {'nested': {'y': 2}, 'tail': 3})
        self.assertEqual(json.loads(self.p.read_text(encoding='utf-8'))['nested'], {'x': 1, 'y': 2})
        F.patch_json(self.p, {'nested': {'y': F.DELETE}, 'tail': F.DELETE})
        self.assertEqual(self.p.read_text(encoding='utf-8'), text)

    def test_delete_first_middle_last_and_all_members_stays_valid(self):
        self.p.write_text('{\n  "first": 1,\n  "middle": 2,\n  "last": 3\n}\n', encoding='utf-8')
        F.patch_json(self.p, {'first': F.DELETE, 'middle': F.DELETE, 'last': F.DELETE})
        self.assertEqual(json.loads(self.p.read_text(encoding='utf-8')), {})


def _swap_root_holder_once(holder, outside, go, done):
    """竞争探针：另一个进程等核对完成后，把 holder 真目录挪走并换成指向 outside 的软链。"""
    go.wait(5)
    try:
        os.rename(holder, str(holder) + '-real')
        os.symlink(outside, holder)
    finally:
        done.set()


def _unlink_when_signaled(path, go, done):
    """竞争探针：另一个进程等 lstat 已经看过软链后、readlink 还没读前，把这个软链删掉。"""
    go.wait(5)
    try: os.unlink(path)
    finally: done.set()


class OwnedRmdirTest(unittest.TestCase):
    """fsio.rmdir_owned：只删服务自己建、顶上带着归属标记（fsio.mark_owned 写的）的一次性工作区。探针工作区里服务自己 git init 过、是仓库根，
    rmdir_under 不删，以前每跑一轮自检就在临时目录里漏一个 yb-guard-*。放行的只有带标记的；rmdir_under 对仓库根的拒删一点不松。"""

    def setUp(self):
        d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup)
        self.d = Path(d.name); self.root = self.d / 'tmp'; self.root.mkdir()

    def repo(self, name, worktree=False, mark=False, parent=None):
        """一个仓库根（.git 是目录）或工作树根（.git 是文件），探针工作区的样子；可以带归属标记。"""
        p = (parent or self.root) / name; (p / 'w').mkdir(parents=True)
        if worktree: (p / '.git').write_text('gitdir: elsewhere\n', encoding='utf-8')
        else: (p / '.git').mkdir(); (p / '.git' / 'HEAD').write_text('ref: refs/heads/main\n', encoding='utf-8')
        if mark: F.mark_owned(p)
        return p

    def test_deletes_marked_repository_and_worktree_roots(self):
        for name, worktree in (('yb-guard-1', False), ('yb-guard-2', True)):
            p = self.repo(name, worktree, mark=True)
            self.assertTrue(F.rmdir_owned(str(p), str(self.root)), name); self.assertFalse(p.exists(), name)
            self.assertTrue(F.rmdir_owned(str(p), str(self.root)), '本来就不在：没事可做')

    def test_rmdir_under_still_refuses_repository_roots_even_with_the_marker(self):
        """不许放宽 rmdir_under：带着归属标记的仓库根它照旧不删，这种目录只能经 rmdir_owned 删。"""
        for name, worktree in (('yb-guard-1', False), ('yb-guard-2', True)):
            p = self.repo(name, worktree, mark=True)
            self.assertFalse(F.rmdir_under(str(p), str(self.root)), name); self.assertTrue((p / 'w').is_dir(), name)

    def test_refuses_repository_roots_that_the_service_did_not_mark(self):
        """没写归属标记的仓库根、工作树根（探针工作区以外的仓库都算）：rmdir_owned 也不删。"""
        for name, worktree in (('repo', False), ('wt', True)):
            p = self.repo(name, worktree)
            self.assertFalse(F.rmdir_owned(str(p), str(self.root)), name); self.assertTrue((p / '.git').exists(), name)

    def test_marker_must_be_a_regular_file_with_our_text(self):
        """标记是个目录、指向别处同样文字的软链、内容不对的文件：都不算服务建的。软链指的那份原样留着。"""
        real = self.d / 'elsewhere'; real.mkdir(); (real / 'm').write_bytes(F.OWNED_TEXT)
        for how in ('dir', 'symlink', 'text'):
            p = self.repo('marked-' + how, mark=True); (p / F.OWNED_MARKER).unlink()
            if how == 'dir': (p / F.OWNED_MARKER).mkdir()
            elif how == 'symlink': os.symlink(real / 'm', p / F.OWNED_MARKER)
            else: (p / F.OWNED_MARKER).write_text('not ours', encoding='utf-8')
            self.assertFalse(F.rmdir_owned(str(p), str(self.root)), how); self.assertTrue((p / 'w').is_dir(), how)
        self.assertEqual((real / 'm').read_bytes(), F.OWNED_TEXT, '软链指的那份不动')

    def test_missing_marker_and_unreadable_marker_are_logged_apart(self):
        """没写标记是正常的拒，日志说“没标记”；标记在却读不了（盘读错）是没办成，日志说“读不了”并带错误名，不混成“没标记”。两种都照旧不删。"""
        p = self.repo('yb-guard-1', mark=True)
        real = os.read
        def broken(fd, n): raise OSError(errno.EIO, 'disk error')
        os.read = broken
        try:
            with self.assertLogs('bridge', level='WARNING') as logs: self.assertFalse(F.rmdir_owned(str(p), str(self.root)))
        finally: os.read = real
        self.assertTrue((p / 'w').is_dir())
        self.assertIn('unreadable', logs.output[0]); self.assertIn('EIO', logs.output[0]); self.assertNotIn('no ownership marker', logs.output[0])
        q = self.repo('yb-guard-2')
        with self.assertLogs('bridge', level='WARNING') as logs: self.assertFalse(F.rmdir_owned(str(q), str(self.root)))
        self.assertTrue((q / '.git').exists())
        self.assertIn('no ownership marker', logs.output[0]); self.assertNotIn('unreadable', logs.output[0])

    def test_every_other_rmdir_under_refusal_still_applies(self):
        """rmdir_owned 只比 rmdir_under 多放行“带标记的仓库根”这一条：根目录不对、路径里有 .git、根目录自己、根目录外、隔着软链接的，照旧拒、不删。"""
        """rmdir_owned 只比 rmdir_under 多放行“带标记的仓库根”这一条：根目录不对、路径里有 .git、根目录自己、根目录外、隔着软链接的，照旧拒、不删。"""
        p = self.repo('yb-guard-1', mark=True)
        for bad in (os.sep, ''):
            self.assertFalse(F.rmdir_owned(str(p), bad), bad)
        self.assertFalse(F.rmdir_owned(str(p / '.git'), str(self.root)), '路径里有 .git')
        self.assertFalse(F.rmdir_owned(str(self.root), str(self.root)), '要删的就是根目录自己')
        self.assertFalse(F.rmdir_owned(str(self.root), str(self.d)), '根给得再宽，顶上没有归属标记的也不删')
        self.assertTrue(self.root.is_dir())
        outside = self.repo('yb-guard-9', mark=True, parent=self.d)
        self.assertFalse(F.rmdir_owned(str(outside), str(self.root)), '根目录外的不删')
        alias = self.root / 'alias'; os.symlink(p, alias)
        self.assertFalse(F.rmdir_owned(str(alias / 'w'), str(self.root)), '隔着软链接指过去的：拒')
        self.assertTrue((p / '.git' / 'HEAD').is_file()); self.assertTrue(outside.is_dir()); self.assertTrue(alias.is_symlink(), '中间软链自己不动')

    def test_symlink_target_removes_only_the_link(self):
        real = self.repo('yb-guard-1', mark=True); link = self.root / 'yb-guard-link'; os.symlink(real, link)
        self.assertTrue(F.rmdir_owned(str(link), str(self.root))); self.assertFalse(link.is_symlink()); self.assertTrue(real.is_dir(), '只删链接')


class TreeRmdirTest(unittest.TestCase):
    """fsio.rmdir_tree_under：删服务自己建的 git 工作树、独立 clone（任务的工作区 TASK_ROOT/<任务号>）——它们自己是仓库根，rmdir_under 不删。
    只删专属父目录的下一级；rmdir_under 对仓库根的拒删没动。"""

    def setUp(self):
        d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup)
        self.d = Path(d.name); self.root = self.d / 'tasks'; self.root.mkdir()

    def clone(self, rel, worktree=False, parent=None):
        """任务工作区的样子：独立 clone（.git 是目录）或 git 工作树（.git 是文件）。"""
        p = (parent or self.root) / rel; (p / 'src').mkdir(parents=True)
        if worktree: (p / '.git').write_text('gitdir: ../.git/worktrees/7\n', encoding='utf-8')
        else: (p / '.git').mkdir()
        return p

    def test_deletes_clone_and_worktree_roots_right_under_the_root(self):
        for name, worktree in (('7', False), ('7.claude', True)):
            p = self.clone(name, worktree)
            self.assertFalse(F.rmdir_under(str(p), str(self.root)), '仓库根：rmdir_under 照旧不删'); self.assertTrue(p.is_dir())
            self.assertTrue(F.rmdir_tree_under(str(p), str(self.root)), name); self.assertFalse(p.exists(), name)
            self.assertTrue(F.rmdir_tree_under(str(p), str(self.root)), '本来就不在：没事可做')

    def test_only_the_level_right_under_the_root(self):
        """工作区里面的子目录（再往下一级，哪怕是仓库根）、闸门目录这样的隔层目录都不在这里删。"""
        inner = self.clone('7' + os.sep + 'nested'); gates = self.root / 'gates' / '7'; gates.mkdir(parents=True)
        for p in (inner, gates):
            self.assertFalse(F.rmdir_tree_under(str(p), str(self.root)), str(p))
        self.assertTrue((inner / '.git').is_dir()); self.assertTrue(gates.is_dir())

    def test_every_other_rmdir_under_refusal_still_applies(self):
        """rmdir_tree_under 只比 rmdir_under 多放行“下一级的仓库根”这一条：根目录不对、路径里有 .git、根目录自己、根目录外的，照旧拒、不删。"""
        p = self.clone('7')
        for bad in (os.sep, ''):
            self.assertFalse(F.rmdir_tree_under(str(p), bad), bad)
        self.assertFalse(F.rmdir_tree_under(str(p / '.git'), str(self.root)), '路径里有 .git')
        self.assertFalse(F.rmdir_tree_under(str(self.root), str(self.root)), '要删的就是根目录自己')
        outside = self.clone('7', parent=self.d)
        self.assertFalse(F.rmdir_tree_under(str(outside), str(self.root)), '根目录外的不删')
        self.assertTrue((p / '.git').is_dir()); self.assertTrue(outside.is_dir())


class RemoveUnderTest(unittest.TestCase):
    """remove_under：核对完到删除之间，上级目录被换成软链接也不许跟出去删。"""

    def setUp(self):
        d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup)
        self.d = Path(d.name)

    def test_parent_swapped_to_symlink_after_check_cannot_delete_outside(self):
        root = self.d / 'root'; parent = root / 'parent'; outside = self.d / 'outside'
        parent.mkdir(parents=True); outside.mkdir()
        (parent / 'victim.txt').write_text('inside', encoding='utf-8')
        victim = outside / 'victim.txt'; victim.write_text('outside', encoding='utf-8')
        target = parent / 'victim.txt'
        real_check = F._delete_checked

        def swap_after_check(*args, **kw):
            out = real_check(*args, **kw)
            if out:
                moved = root / 'parent-real'
                os.rename(parent, moved)
                os.symlink(outside, parent)
            return out

        with mock.patch.object(F, '_delete_checked', side_effect=swap_after_check):
            self.assertFalse(F.remove_under(str(target), str(root), '测试换链'))
        self.assertEqual(victim.read_text(encoding='utf-8'), 'outside', '跟了核对后换上的软链接，根外文件被删了')
        self.assertTrue(parent.is_symlink(), '换上的软链接本身也不许被当目标删掉')


    def _root_ancestor_swap(self):
        holder = self.d / 'holder'; root = holder / 'root'; outside = self.d / 'outside'
        (root / 'target').mkdir(parents=True)
        (outside / 'root' / 'target').mkdir(parents=True)
        return holder, root, outside

    def test_root_ancestor_swapped_to_symlink_after_check_cannot_delete_outside(self):
        holder, root, outside = self._root_ancestor_swap()
        victim = outside / 'root' / 'target' / 'victim.txt'; victim.write_text('outside', encoding='utf-8')
        target = root / 'target' / 'victim.txt'; target.write_text('inside', encoding='utf-8')
        real_check = F._delete_checked

        def swap_after_check(*args, **kw):
            out = real_check(*args, **kw)
            if out:
                moved = self.d / 'holder-real'
                os.rename(holder, moved)
                os.symlink(outside, holder)
            return out

        with mock.patch.object(F, '_delete_checked', side_effect=swap_after_check):
            self.assertFalse(F.remove_under(str(target), str(root), '测试根换链'))
        self.assertEqual(victim.read_text(encoding='utf-8'), 'outside', '根的上级换成软链后，根外文件仍被删了')

    def test_root_itself_may_be_a_symlink_at_the_trusted_start(self):
        real_root = self.d / 'real-root'; real_root.mkdir()
        target = real_root / 'victim.txt'; target.write_text('x', encoding='utf-8')
        link_root = self.d / 'link-root'; os.symlink(real_root, link_root)
        self.assertTrue(F.remove_under(str(link_root / 'victim.txt'), str(link_root), '根软链正常删'))
        self.assertFalse(target.exists())

    def test_rmdir_root_itself_may_be_a_symlink_at_the_trusted_start(self):
        real_root = self.d / 'real-root'; (real_root / 'doomed').mkdir(parents=True)
        link_root = self.d / 'link-root'; os.symlink(real_root, link_root)
        self.assertTrue(F.rmdir_under(str(link_root / 'doomed'), str(link_root), '根软链正常删目录'))
        self.assertFalse((real_root / 'doomed').exists())

    def test_rmdir_root_ancestor_swapped_to_symlink_after_check_cannot_delete_outside(self):
        holder, root, outside = self._root_ancestor_swap()
        victim = outside / 'root' / 'target' / 'victim.txt'; victim.write_text('outside', encoding='utf-8')
        (root / 'target' / 'inside.txt').write_text('inside', encoding='utf-8')
        real_check = F._delete_checked

        def swap_after_check(*args, **kw):
            out = real_check(*args, **kw)
            if out:
                moved = self.d / 'holder-real'
                os.rename(holder, moved)
                os.symlink(outside, holder)
            return out

        with mock.patch.object(F, '_delete_checked', side_effect=swap_after_check):
            self.assertFalse(F.rmdir_under(str(root / 'target'), str(root), '测试目录根换链'))
        self.assertEqual(victim.read_text(encoding='utf-8'), 'outside', 'rmdir_under 跟了根上级的换链，根外目录被删了')


    def test_intermediate_symlink_inside_root_is_refused_and_documented(self):
        """中间目录是指向根内的软链时，真实路径没有出根；删除入口仍按更安全的口径拒删，函数说明要写清这个口径。"""
        root = self.d / 'root'; real = root / 'real'
        (real / 'doomed').mkdir(parents=True)
        victim = real / 'doomed' / 'victim.txt'; victim.write_text('inside', encoding='utf-8')
        os.symlink(real, root / 'alias')
        self.assertFalse(F.remove_under(str(root / 'alias' / 'doomed' / 'victim.txt'), str(root), '根内中间软链'))
        self.assertFalse(F.rmdir_under(str(root / 'alias' / 'doomed'), str(root), '根内中间软链'))
        self.assertEqual(victim.read_text(encoding='utf-8'), 'inside', '中间软链指向根内也不能删')
        self.assertTrue((root / 'alias').is_symlink(), '中间软链自己也不被动')
        for fn in (F.rmdir_under, F.remove_under):
            doc = fn.__doc__ or ''
            self.assertIn('中间任何一级是软链接都拒绝', doc, fn.__name__ + ' 的说明没写清现在的口径')
            self.assertIn('仍指向根内', doc, fn.__name__ + ' 的说明没写清根内软链也拒')

    def test_realpath_resolution_race_returns_failure_instead_of_raising(self):
        """真实竞态的同一时间窗：realpath 的 lstat 看见软链后，另一个进程在 readlink 前把它删掉。
        路径解析抛 FileNotFoundError 时，删除入口要失败关闭（返回 False），不能把异常抛给调用方。"""
        root = self.d / 'root'; real = root / 'real'
        real.mkdir(parents=True)
        victim = real / 'victim.txt'; victim.write_text('inside', encoding='utf-8')
        link = root / 'link'; os.symlink(real, link)
        target = link / 'victim.txt'
        ctx = multiprocessing.get_context('fork')
        go, done = ctx.Event(), ctx.Event()
        proc = ctx.Process(target=_unlink_when_signaled, args=(str(link), go, done))
        proc.start()
        real_lstat = os.lstat
        raced = []

        def lstat_then_competitor_unlinks(path, *args, **kw):
            st = real_lstat(path, *args, **kw)
            if os.fspath(path) == str(link) and not raced:
                raced.append(True)
                go.set()
                if not done.wait(3): raise RuntimeError('删除软链的竞态探针没动')
            return st

        try:
            with mock.patch.object(os, 'lstat', side_effect=lstat_then_competitor_unlinks):
                self.assertFalse(F.remove_under(str(target), str(root), 'realpath 竞态'))
        finally:
            go.set(); proc.join(3)
            if proc.is_alive(): proc.terminate(); proc.join(2)
        self.assertEqual(proc.exitcode, 0, '删除软链的竞态探针自己出错')
        self.assertTrue(raced, '没有走到 lstat/readlink 竞态窗口')
        self.assertEqual(victim.read_text(encoding='utf-8'), 'inside', '真实文件不该被碰到')

    def test_other_process_swapping_root_ancestor_after_check_cannot_delete_outside(self):
        """另一个进程真换链：核对完成的瞬间把 root 的上级换成软链；删除仍不许跟到根外。"""
        holder, root, outside = self._root_ancestor_swap()
        victim = outside / 'root' / 'target' / 'victim.txt'; victim.write_text('outside', encoding='utf-8')
        target = root / 'target' / 'victim.txt'; target.write_text('inside', encoding='utf-8')
        ctx = multiprocessing.get_context('fork')
        go, done = ctx.Event(), ctx.Event()
        proc = ctx.Process(target=_swap_root_holder_once, args=(str(holder), str(outside), go, done))
        proc.start()
        real_check = F._delete_checked

        def swap_after_check(*args, **kw):
            out = real_check(*args, **kw)
            if out:
                go.set()
                if not done.wait(3): raise RuntimeError('换链探针没动')
            return out

        try:
            with mock.patch.object(F, '_delete_checked', side_effect=swap_after_check):
                self.assertFalse(F.remove_under(str(target), str(root), '另一个进程换链'))
        finally:
            go.set(); proc.join(3)
            if proc.is_alive(): proc.terminate(); proc.join(2)
        self.assertEqual(proc.exitcode, 0, '换链探针进程自己出错')
        self.assertEqual(victim.read_text(encoding='utf-8'), 'outside', '另一个进程换根上级时删到了根外')


if __name__ == '__main__': unittest.main()
