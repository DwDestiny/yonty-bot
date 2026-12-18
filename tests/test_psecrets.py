"""项目密钥库（app/psecrets.py）的行为测试：存取权限、加盐指纹、失败关闭的每一种、并/撤项目幂等、/status 体检、英文实例。

Input:  test_accept_flow.Inst 生成的临时实例（加载好的 bridge、tasks），实例 state/ 下直接摆坏文件
Output: unittest 结果
Pos:    tests/ 下按功能放的测试（#313 PR2）。只看约定：盘上的权限和形状、抛的错的 code、host_token_fn 调了几次、/status 的文字。
"""
import json, os, shutil, stat, subprocess, sys, threading, types, unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_accept_flow as A  # noqa: E402
from test_i18n_static import CJK  # noqa: E402

FILE = "secrets.json"
FP = "sha256:9f2c1d7a4b60"


class _Shim:
    """A.Inst 要的最小测试对象：整个类共用一个实例，清理函数攒到类结束再倒着跑。"""
    def __init__(self): self._cleanups = []
    def addCleanup(self, fn, *a, **kw): self._cleanups.append((fn, a, kw))
    def assertEqual(self, got, want, *a, **kw): assert got == want, (got, want, a)
    def run_cleanups(self):
        for fn, a, kw in reversed(self._cleanups):
            try: fn(*a, **kw)
            except Exception: pass


def mode_of(p): return stat.S_IMODE(os.lstat(p).st_mode)


class Secrets(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.shim = _Shim()
        cls.e = A.Inst(cls.shim)
        cls.addClassCleanup(cls.shim.run_cleanups)
        cls.tk = cls.e.t
        cls.me = cls.tk._me()
        cls.P = cls.tk.psecrets
        cls.root = Path(cls.e.inst) / "state" / "project-secrets"
        cls.salt = Path(cls.e.inst) / "state" / "secret-salt"

    def setUp(self):
        if self.root.exists(): shutil.rmtree(self.root)
        for x in self.salt.parent.glob(self.salt.name + ".*"): x.unlink()
        self.unlink_salt()

    def unlink_salt(self):
        if self.salt.is_symlink() or self.salt.exists(): os.unlink(self.salt)

    # ---- 摆盘的小工具 ----
    def d(self, proj): return self.root / proj
    def f(self, proj): return self.root / proj / FILE
    def write(self, proj, obj, mode=0o600, raw=None):
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.root, 0o700)
        self.d(proj).mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.d(proj), 0o700)
        p = self.f(proj)
        p.write_text(raw if raw is not None else json.dumps(obj, ensure_ascii=False), encoding="utf-8")
        os.chmod(p, mode)
        return p
    def good(self, value="v", fp=FP):
        return {"value": value, "fp": fp} if fp is not None else {"value": value}

    def seed(self, bad="bad", good="good"):
        self.P.set_secret(self.me, bad, "codeup_token", bad + "-val-plain")
        self.P.set_secret(self.me, good, "codeup_token", good + "-val")

    def closed(self, proj, code, uid=None):
        """失败关闭的一种：读抛 SecretStoreError 且 code 对；resolve_codeup_token 也抛、host_token_fn 一次不调；健康项目 good 照常。"""
        P = self.P
        with self.assertRaises(P.SecretStoreError) as cm: P.get_secret(self.me, proj, "codeup_token", uid=uid)
        self.assertEqual(cm.exception.code, code)
        calls = []
        host = types.SimpleNamespace(secret_name="codeup_token", git_token=lambda cfg=None: calls.append(1) or "host-token")
        with self.assertRaises(P.SecretStoreError): P.resolve_codeup_token(self.me, proj, platform=host, uid=uid)
        self.assertEqual(calls, [], "项目密钥文件坏了：主机令牌文件一次都不读")
        self.assertEqual(P.get_secret(self.me, "good", "codeup_token"), "good-val")
        self.assertNotIn("good-val", str(cm.exception))
        return cm.exception

    # ---- 1. 存取 ----
    def test_set_meta_names_remove_tight_and_value_free(self):
        P = self.P
        r = P.set_secret(self.me, "proj", "codeup_token", "tok-1", purpose="mr")
        self.assertNotIn("value", r); self.assertEqual(r["name"], "codeup_token")
        self.assertEqual(mode_of(self.d("proj")), 0o700); self.assertEqual(mode_of(self.f("proj")), 0o600)
        self.assertEqual(P.get_secret(self.me, "proj", "codeup_token"), "tok-1")
        self.assertEqual(P.names(self.me, "proj"), ["codeup_token"])
        self.assertEqual(P.token_row(self.me, "proj", "codeup_token")["value"], "tok-1")
        r2 = P.set_secret(self.me, "proj", "codeup_token", "tok-2")
        self.assertNotEqual(r["fp"], r2["fp"]); self.assertEqual(r2["prev"], [r["fp"]]); self.assertEqual(r2["len"], 5)
        self.assertNotIn("value", json.dumps(P.meta(self.me, "proj"))); self.assertNotIn("tok-", json.dumps(P.meta(self.me, "proj")))
        self.assertFalse(P.remove_secret(self.me, "proj", "nope")); self.assertTrue(P.remove_secret(self.me, "proj", "codeup_token"))
        self.assertEqual(P.names(self.me, "proj"), []); self.assertIsNone(P.get_secret(self.me, "proj", "codeup_token"))
        for bad in (("../x", "k", "v"), ("a/b", "k", "v"), ("", "k", "v"), ("p", " k", "v"), ("p", "k ", "v"), ("p", "x" * 101, "v"), ("p", "/k", "v"), ("p", "k", "  ")):
            with self.assertRaises(ValueError): P.set_secret(self.me, *bad)
        self.assertEqual(sorted(x.name for x in self.root.iterdir()), ["proj"])   # 不合法的短名没建目录

    def test_rotation_keeps_from_and_orig(self):
        P = self.P
        P.set_secret(self.me, "src", "k", "v1")
        P.merge(self.me, "src", "dst")
        self.assertEqual(P.meta(self.me, "dst")["k"]["from"], "src"); self.assertEqual(P.meta(self.me, "dst")["k"]["orig"], "k")
        P.set_secret(self.me, "dst", "k", "v2")
        m = P.meta(self.me, "dst")["k"]
        self.assertEqual((m["from"], m["orig"], m["prev"]), ("src", "k", [P.fingerprint(self.me, "v1")]))
        self.assertEqual(P.get_secret(self.me, "dst", "k"), "v2")

    # ---- 2. 盐与指纹 ----
    def test_salt_created_0600_and_reading_secrets_never_touches_it(self):
        P = self.P
        P.set_secret(self.me, "p", "codeup_token", "v")
        self.assertEqual(mode_of(self.salt), 0o600); self.assertGreaterEqual(len(self.salt.read_text().strip()), 32)
        fp, again = P.fingerprint(self.me, "v"), P.fingerprint(self.me, "v")
        self.assertRegex(fp, r"^sha256:[0-9a-f]{12}$"); self.assertEqual(fp, again); self.assertNotEqual(fp, P.fingerprint(self.me, "w"))
        self.salt.write_text("f" * 64)
        self.assertNotEqual(P.fingerprint(self.me, "v"), fp)   # 换了盐，同值指纹不同
        self.unlink_salt(); self.salt.symlink_to("/etc/hostname")   # 读密钥不碰盐：盐坏了照常读，只有 set / fingerprint 才报
        self.assertEqual(P.get_secret(self.me, "p", "codeup_token"), "v")
        self.assertEqual(P.resolve_codeup_token(self.me, "p", platform=types.SimpleNamespace(secret_name="codeup_token", git_token=lambda cfg=None: "h")), ("v", "project", "p"))
        for fn in (lambda: P.fingerprint(self.me, "v"), lambda: P.set_secret(self.me, "p", "k2", "x")):
            with self.assertRaises(P.SecretStoreError) as cm: fn()
            self.assertEqual(cm.exception.code, "salt_symlink")
        self.assertEqual(P.names(self.me, "p"), ["codeup_token"])   # set 报错，盘上没多出半条

    def test_concurrent_salt_creation_does_not_overwrite_or_leave_temps(self):
        P = self.P
        self.assertFalse(self.salt.exists())
        fps, errs = [], []
        def run():
            try: fps.append(P.fingerprint(self.me, "same"))
            except Exception as e: errs.append(e)
        ts = [threading.Thread(target=run) for _ in range(8)]
        [t.start() for t in ts]; [t.join() for t in ts]
        self.assertEqual(errs, []); self.assertEqual(len(set(fps)), 1)
        self.assertEqual(mode_of(self.salt), 0o600)
        self.assertEqual([x.name for x in self.salt.parent.iterdir() if x.name.startswith("secret-salt.")], [], "不留临时文件")
        p = self.salt.parent / "race.bin"
        won, lost = [], []
        def race(i):
            try: self.tk.fsio.create_atomic(str(p), str(i), 0o600); won.append(i)
            except FileExistsError: lost.append(i)
        ts = [threading.Thread(target=race, args=(i,)) for i in range(8)]
        [t.start() for t in ts]; [t.join() for t in ts]
        self.assertEqual((len(won), len(lost)), (1, 7)); self.assertEqual(p.read_text(), str(won[0])); self.assertEqual(mode_of(p), 0o600)
        self.assertEqual([x.name for x in p.parent.iterdir() if x.name.startswith("race.bin.")], [])

    def test_salt_failures(self):
        P = self.P
        for content in ("short", ""):
            self.salt.write_text(content); self.salt.chmod(0o600)
            with self.assertRaises(P.SecretStoreError) as cm: P.fingerprint(self.me, "v")
            self.assertEqual((cm.exception.code, cm.exception.path), ("salt", str(self.salt)))
        for m in (0o644, 0o700):
            self.salt.write_text("f" * 64); self.salt.chmod(m)
            with self.assertRaises(P.SecretStoreError) as cm: P.fingerprint(self.me, "v")
            self.assertEqual(cm.exception.code, "salt_too_open"); self.assertIn("chmod 600 " + str(self.salt), str(cm.exception))
        self.salt.write_text("f" * 64); self.salt.chmod(0o600)
        with self.assertRaises(P.SecretStoreError) as cm: P.fingerprint(self.me, "v", uid=os.getuid() + 1)
        self.assertEqual(cm.exception.code, "salt_owner"); self.assertIn(f"chown {os.getuid() + 1}:", str(cm.exception))
        self.unlink_salt(); self.salt.symlink_to("/etc/hostname")
        with self.assertRaises(P.SecretStoreError) as cm: P.fingerprint(self.me, "v")
        self.assertEqual(cm.exception.code, "salt_symlink")

    # ---- 3. 失败关闭逐种 ----
    def test_corrupt_and_shape(self):
        self.seed(); P = self.P
        for raw in ('{"version": 1, "secrets": {', "", "not json"):
            self.write("bad", None, raw=raw); self.closed("bad", "corrupt")
        self.d("bad").mkdir(mode=0o700, exist_ok=True); os.chmod(self.d("bad"), 0o700); self.f("bad").write_bytes(b"\xff\xfe")
        self.closed("bad", "corrupt")   # 不是 UTF-8
        shapes = [[], {"version": 2, "secrets": {}}, {"secrets": {}}, {"version": True, "secrets": {}}, {"version": 1, "secrets": []},
                  {"version": 1, "secrets": {"k": "x"}}, {"version": 1, "secrets": {" spaced": self.good()}},
                  {"version": 1, "secrets": {"": self.good()}}, {"version": 1, "secrets": {"x" * 101: self.good()}},
                  {"version": 1, "secrets": {"/abs": self.good()}}, {"version": 1, "secrets": {"a/b": self.good("ok", None)}}]
        for value in ("", "   ", 5, None, ["v"]): shapes.append({"version": 1, "secrets": {"codeup_token": self.good(value)}})
        for fp in ("", "sha256:XYZ", "sha256:9f2c1d7a4b6", "sha256:9f2c1d7a4b600", "9f2c1d7a4b60", None):
            shapes.append({"version": 1, "secrets": {"codeup_token": self.good("v", fp)}})
        for obj in shapes:
            self.write("bad", obj); self.closed("bad", "shape")
        shutil.rmtree(self.d("bad"))
        self.assertIsNone(P.get_secret(self.me, "nomade", "codeup_token"))   # 目录不在：没配
        self.d("bad").mkdir(mode=0o700); os.chmod(self.d("bad"), 0o700)
        self.assertIsNone(P.get_secret(self.me, "bad", "codeup_token"))   # 目录在、文件不在：按没配（待并项目、撤销时收走空目录）
        self.write("bad", {"version": 1, "secrets": {"a/b": self.good("ok")}})   # 迁入条目的 <源>/<名> 是合法键名
        self.assertEqual(P.get_secret(self.me, "bad", "a/b"), "ok")

    def test_file_mode(self):
        self.seed()
        for m in (0o644, 0o640, 0o700, 0o4600, 0o2600, 0o1600, 0o755, 0o777):
            os.chmod(self.f("bad"), m)
            self.assertIn(f"权限是 {m:04o}，宽于 0600", str(self.closed("bad", "too_open")))
            self.assertIn("chmod 600 " + str(self.f("bad")), str(self.closed("bad", "too_open")))
        os.chmod(self.f("bad"), 0o400)
        self.assertEqual(self.P.get_secret(self.me, "bad", "codeup_token"), "bad-val-plain")   # 更严的照常读通
        self.assertEqual(self.P.resolve_codeup_token(self.me, "bad", platform=types.SimpleNamespace(secret_name="codeup_token", git_token=lambda cfg=None: "h")), ("bad-val-plain", "project", "bad"))
        os.chmod(self.f("bad"), 0o200)
        e = self.closed("bad", "unreadable")   # 只剩写权限：读不出（EACCES），不是没配
        self.assertIn("读不出", str(e))
        os.chmod(self.f("bad"), 0o600)
        self.assertEqual(self.P.get_secret(self.me, "bad", "codeup_token"), "bad-val-plain")

    def test_symlinks_and_owners(self):
        self.seed(); P = self.P
        real_d, real_f = self.root / "elsewhere", self.root / "elsewhere.json"
        shutil.move(self.d("bad"), real_d)
        self.d("bad").symlink_to(real_d, target_is_directory=True)   # 指向一份完好的目录也不跟
        self.assertIn("密钥目录是软链接", str(self.closed("bad", "dir_symlink")))
        with self.assertRaises(P.SecretStoreError): P.set_secret(self.me, "bad", "k", "v")
        self.assertTrue(self.d("bad").is_symlink()); self.assertNotIn('"k"', (real_d / FILE).read_text())
        self.d("bad").unlink(); shutil.move(real_d, self.d("bad"))
        os.rename(self.f("bad"), real_f); self.f("bad").symlink_to(real_f)   # 指向一份完好的密钥文件也不跟
        self.assertIn("密钥文件是软链接", str(self.closed("bad", "symlink")))
        with self.assertRaises(P.SecretStoreError): P.set_secret(self.me, "bad", "k", "v")   # 不顺着链接写出去
        self.assertNotIn('"k"', real_f.read_text()); self.assertTrue(self.f("bad").is_symlink())
        self.f("bad").unlink(); os.rename(real_f, self.f("bad")); os.chmod(self.f("bad"), 0o600)
        with self.assertRaises(P.SecretStoreError) as cm:   # 文件的属主：目录先核，所以这一条直接核文件
            P._expect(self.me, os.lstat(self.f("bad")), "", "bad", str(self.f("bad")), True, os.getuid() + 1)
        self.assertEqual(cm.exception.code, "owner"); self.assertIn(f"chown {os.getuid() + 1}:", str(cm.exception))
        self.assertIn(f"chown {os.getuid() + 1}:", str(self.closed("bad", "root_owner", uid=os.getuid() + 1)))
        with self.assertRaises(P.SecretStoreError) as cm:   # 目录的属主：根目录先核，所以这一条直接核项目目录
            P._expect(self.me, os.lstat(self.d("bad")), "dir", "bad", str(self.d("bad")), False, os.getuid() + 1)
        self.assertEqual(cm.exception.code, "dir_owner"); self.assertIn(f"chown {os.getuid() + 1}:", str(cm.exception))
        self.assertEqual(P.get_secret(self.me, "bad", "codeup_token"), "bad-val-plain")   # 服务自己的 uid 照常读
        for m in (0o755, 0o750, 0o4700, 0o2700, 0o1700):
            os.chmod(self.d("bad"), m)
            self.assertIn(f"权限是 {m:04o}，不是 0700", str(self.closed("bad", "dir_too_open")))
        os.chmod(self.d("bad"), 0o700)
        self.assertEqual(P.health(self.me), [])

    def test_unsafe_project_names_never_touch_the_filesystem(self):
        P, calls = self.P, []
        host = types.SimpleNamespace(secret_name="codeup_token", git_token=lambda cfg=None: calls.append(1) or "host-val")
        for name in ("../x", "a/b", "", ".", "..", "a\\b", None, 5, "x\0y", "x/y/../../z"):
            self.assertEqual(P.resolve_codeup_token(self.me, name, platform=host), ("host-val", "host", name))
            self.assertIsNone(P.get_secret(self.me, name, "codeup_token")); self.assertEqual(P.names(self.me, name), [])
            self.assertEqual(P.meta(self.me, name), {}); self.assertFalse(P.remove_secret(self.me, name, "k"))
        self.assertEqual(len(calls), 10); self.assertFalse((self.root.parent / "x").exists()); self.assertFalse(self.root.exists())
        self.assertEqual(P.resolve_codeup_token(self.me, "nomade", platform=types.SimpleNamespace(secret_name="codeup_token", git_token=lambda cfg=None: None)), ("", "none", "nomade"))

    # ---- 4. 并项目、撤项目 ----
    def test_merge_target_wins_and_renamed_entries(self):
        P = self.P
        for proj, kv in (("a", {"k1": "a1", "shared": "as", "only": "ao"}), ("b", {"k1": "b1", "shared": "bs", "a/shared": "kept"})):
            for k, v in kv.items(): P.set_secret(self.me, proj, k, v)
        (self.d("a") / (FILE + ".abcd1234.tmp")).write_text("half")
        self.assertEqual(P.merge(self.me, "a", "b"), ["k1->a/k1", "shared->a/shared-2"])
        self.assertEqual(P.names(self.me, "b"), ["a/k1", "a/shared", "a/shared-2", "k1", "only", "shared"])
        self.assertEqual(P.get_secret(self.me, "b", "k1"), "b1"); self.assertEqual(P.get_secret(self.me, "b", "shared"), "bs")   # 目标赢
        self.assertEqual(P.get_secret(self.me, "b", "a/k1"), "a1"); self.assertEqual(P.get_secret(self.me, "b", "a/shared-2"), "as")
        self.assertEqual(P.get_secret(self.me, "b", "a/shared"), "kept"); self.assertEqual(P.get_secret(self.me, "b", "only"), "ao")
        self.assertEqual(P.meta(self.me, "b")["a/shared-2"]["orig"], "shared"); self.assertEqual(P.meta(self.me, "b")["only"]["from"], "a")
        self.assertFalse(os.path.lexists(self.d("a")))   # secrets.json、它的临时文件和目录一起清掉
        self.assertEqual(mode_of(self.f("b")), 0o600); self.assertEqual(mode_of(self.d("b")), 0o700)

    def test_merge_is_idempotent_after_crash_and_forget_removes_broken_files(self):
        P = self.P
        for k in ("k1", "k2"): P.set_secret(self.me, "a", k, "v-" + k)
        P.set_secret(self.me, "b", "k1", "b1")
        def crash(): raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt): P.merge(self.me, "a", "b", crash=crash)
        self.assertEqual(P.names(self.me, "b"), ["a/k1", "k1", "k2"]); self.assertTrue(self.d("a").is_dir())   # 崩在写目标之后、删源之前
        self.assertEqual(P.merge(self.me, "a", "b"), [])   # 重跑：已经迁入的跳过，不再生成第二条
        self.assertEqual(P.names(self.me, "b"), ["a/k1", "k1", "k2"]); self.assertFalse(os.path.lexists(self.d("a")))
        self.write("c", None, raw="{broken")
        self.assertEqual(P.forget(self.me, "c", "b", "c"), ["c/？（文件坏了）", "b/a/k1", "b/k1", "b/k2"])
        self.assertFalse(os.path.lexists(self.d("c"))); self.assertFalse(os.path.lexists(self.d("b")))
        self.assertEqual(P.forget(self.me, "c"), [])

    def test_merge_rerun_after_crash_recognizes_every_candidate_key(self):
        """原名和 <源>/<名> 都被占了，上一轮迁入的落在 <源>/<名>-2：崩在删源之前，重跑要认出它，不再生成 -3。
        多级并项目（c 并进 d，d 再并进 e）迁入的条目记的是最早的出处，重跑按候选键上的指纹和长度认出来。"""
        P = self.P
        def crash(): raise KeyboardInterrupt
        for k, v in (("k1", "a1"), ("k2", "a2")): P.set_secret(self.me, "a", k, v)
        P.set_secret(self.me, "b", "k1", "b1"); P.set_secret(self.me, "b", "a/k1", "kept")
        with self.assertRaises(KeyboardInterrupt): P.merge(self.me, "a", "b", crash=crash)
        self.assertEqual(P.names(self.me, "b"), ["a/k1", "a/k1-2", "k1", "k2"]); self.assertTrue(self.d("a").is_dir())
        self.assertEqual(P.merge(self.me, "a", "b"), [])
        self.assertEqual(P.names(self.me, "b"), ["a/k1", "a/k1-2", "k1", "k2"]); self.assertFalse(os.path.lexists(self.d("a")))
        self.assertEqual((P.get_secret(self.me, "b", "a/k1-2"), P.get_secret(self.me, "b", "a/k1")), ("a1", "kept"))
        for proj, v in (("c", "c1"), ("d", "d1"), ("e", "e1")): P.set_secret(self.me, proj, "x", v)
        self.assertEqual(P.merge(self.me, "c", "d"), ["x->c/x"]); self.assertEqual(P.meta(self.me, "d")["c/x"]["from"], "c")
        with self.assertRaises(KeyboardInterrupt): P.merge(self.me, "d", "e", crash=crash)
        self.assertEqual(P.names(self.me, "e"), ["c/x", "d/x", "x"]); self.assertEqual(P.meta(self.me, "e")["d/x"]["from"], "d")
        self.assertEqual(P.merge(self.me, "d", "e"), [])
        self.assertEqual(P.names(self.me, "e"), ["c/x", "d/x", "x"]); self.assertFalse(os.path.lexists(self.d("d")))
        self.assertEqual([P.get_secret(self.me, "e", k) for k in ("x", "d/x", "c/x")], ["e1", "d1", "c1"])

    def test_merge_rerun_after_rotation_does_not_duplicate(self):
        """崩在删源之前，主人把目标里刚迁入的那条轮换了（指纹变了，from、orig 还在）：重跑认得出它，不再生成第二条 a/k1-2。"""
        P = self.P
        def crash(): raise KeyboardInterrupt
        P.set_secret(self.me, "a", "k1", "a1"); P.set_secret(self.me, "b", "k1", "b1")
        with self.assertRaises(KeyboardInterrupt): P.merge(self.me, "a", "b", crash=crash)
        fp0 = P.meta(self.me, "b")["a/k1"]["fp"]
        P.set_secret(self.me, "b", "a/k1", "a1-rotated")
        m = P.meta(self.me, "b")["a/k1"]
        self.assertEqual((m["from"], m["orig"], m["prev"]), ("a", "k1", [fp0]))   # 指纹变了、出处还在：只认得出处，认不了指纹
        self.assertEqual(P.merge(self.me, "a", "b"), [])
        self.assertEqual(P.names(self.me, "b"), ["a/k1", "k1"]); self.assertFalse(os.path.lexists(self.d("a")))
        self.assertEqual((P.get_secret(self.me, "b", "a/k1"), P.get_secret(self.me, "b", "k1")), ("a1-rotated", "b1"))

    def test_merge_keeps_source_entry_when_target_has_a_same_name_same_value_native_key(self):
        """目标自己配了 shared（没有 from），源也配了同名同值的 shared（用途不同）：目标那条不是上一轮从源迁入的，
        源的照常改名留作 a/shared（出处、用途都在），不当成已迁入丢掉；崩在删源之前重跑，只认出处，不再生成 a/shared-2。"""
        P = self.P
        def crash(): raise KeyboardInterrupt
        P.set_secret(self.me, "b", "shared", "same-val", purpose="for b"); P.set_secret(self.me, "a", "shared", "same-val", purpose="for a")
        self.assertEqual(P.fingerprint(self.me, "same-val"), P.meta(self.me, "a")["shared"]["fp"]); self.assertNotIn("from", P.meta(self.me, "b")["shared"])   # 前提：同值、目标是原生条目
        self.assertEqual(P.merge(self.me, "a", "b"), ["shared->a/shared"])
        self.assertEqual(P.names(self.me, "b"), ["a/shared", "shared"]); self.assertFalse(os.path.lexists(self.d("a")))
        self.assertEqual(P.get_secret(self.me, "b", "shared"), "same-val"); self.assertEqual(P.meta(self.me, "b")["shared"]["purpose"], "for b"); self.assertNotIn("from", P.meta(self.me, "b")["shared"])
        m = P.meta(self.me, "b")["a/shared"]; self.assertEqual((m["from"], m["orig"], m["purpose"]), ("a", "shared", "for a")); self.assertEqual(P.get_secret(self.me, "b", "a/shared"), "same-val")
        P.remove_secret(self.me, "b", "a/shared"); P.set_secret(self.me, "a", "shared", "same-val", purpose="for a")
        with self.assertRaises(KeyboardInterrupt): P.merge(self.me, "a", "b", crash=crash)   # 崩在写目标之后、删源之前
        self.assertEqual(P.names(self.me, "b"), ["a/shared", "shared"]); self.assertTrue(self.d("a").is_dir())
        self.assertEqual(P.merge(self.me, "a", "b"), [])
        self.assertEqual(P.names(self.me, "b"), ["a/shared", "shared"]); self.assertFalse(os.path.lexists(self.d("a")))

    def test_merge_rerun_after_crash_is_idempotent_across_two_hops(self):
        """多跳并项目 z -> a -> b：a 里记着最早出处（from=z、orig=x）的条目再并进 b。重跑只认出处（目标那条的 from、orig 跟源这条一样，且都真有出处），
        不认指纹：主人把目标里刚迁入的那条轮换了（指纹变了）照样认得出，不生成第二条 a/z/x。"""
        P = self.P
        def crash(): raise KeyboardInterrupt
        for proj, v in (("z", "z1"), ("a", "a1"), ("b", "b1")): P.set_secret(self.me, proj, "x", v)
        self.assertEqual(P.merge(self.me, "z", "a"), ["x->z/x"]); self.assertEqual(P.meta(self.me, "a")["z/x"]["from"], "z")
        with self.assertRaises(KeyboardInterrupt): P.merge(self.me, "a", "b", crash=crash)
        self.assertEqual(P.names(self.me, "b"), ["a/x", "x", "z/x"]); self.assertEqual((P.meta(self.me, "b")["z/x"]["from"], P.meta(self.me, "b")["z/x"]["orig"]), ("z", "x"))
        self.assertTrue(self.d("a").is_dir())
        P.set_secret(self.me, "b", "z/x", "z1-rotated")   # 崩在删源之前，主人把目标里刚迁入的那条轮换了
        self.assertEqual((P.meta(self.me, "b")["z/x"]["from"], P.meta(self.me, "b")["z/x"]["orig"]), ("z", "x"))   # 指纹变了、出处还在：只认得出处
        self.assertEqual(P.merge(self.me, "a", "b"), [])
        self.assertEqual(P.names(self.me, "b"), ["a/x", "x", "z/x"]); self.assertFalse(os.path.lexists(self.d("a")))
        self.assertEqual([P.get_secret(self.me, "b", k) for k in ("x", "a/x", "z/x")], ["b1", "a1", "z1-rotated"])

    def test_clear_origin_drops_provenance_of_one_old_name_only(self):
        """拆项目后收尾：目标里从这个旧短名迁入的条目摘掉 from、orig（值、用途、指纹不动），别的出处的条目不动；返回摘掉的条数。
        没配过、没有对得上的返回 0；文件坏了照抛 SecretStoreError，一个字节不动。摘掉以后同一个短名再并一次，同名的不再被当成上一轮迁过的跳掉。"""
        P = self.P
        for proj, kv in (("a", {"k1": "a1", "k2": "a2"}), ("b", {"k1": "b1"}), ("c", {"k1": "c1"})):
            for k, v in kv.items(): P.set_secret(self.me, proj, k, v, purpose="for " + proj)
        P.merge(self.me, "a", "b"); P.merge(self.me, "c", "b")
        before = P.meta(self.me, "b")
        self.assertEqual([before[k].get("from") for k in ("a/k1", "k2", "c/k1")], ["a", "a", "c"], "前提：两个出处的迁入条目，k1 是目标原生的")
        self.assertEqual(P.clear_origin(self.me, "b", "a"), 2)
        after = P.meta(self.me, "b")
        keep = lambda m: {n: v for n, v in m.items() if n not in ("from", "orig")}
        for k in ("a/k1", "k2"):
            self.assertNotIn("from", after[k]); self.assertNotIn("orig", after[k]); self.assertEqual(keep(after[k]), keep(before[k]), k)
        self.assertEqual((after["c/k1"].get("from"), after["c/k1"].get("orig")), ("c", "k1"), "别的出处的溯源标记留着")
        self.assertNotIn("from", after["k1"])
        self.assertEqual([P.get_secret(self.me, "b", k) for k in ("k1", "a/k1", "k2", "c/k1")], ["b1", "a1", "a2", "c1"])
        self.assertEqual((mode_of(self.f("b")), mode_of(self.d("b"))), (0o600, 0o700))
        self.assertEqual(P.clear_origin(self.me, "b", "a"), 0, "重跑不重复")
        self.assertEqual((P.clear_origin(self.me, "never-set", "a"), P.clear_origin(self.me, "b", "nobody")), (0, 0))
        self.write("d", None, raw="{broken")
        with self.assertRaises(P.SecretStoreError) as cm: P.clear_origin(self.me, "d", "a")
        self.assertEqual(cm.exception.code, "corrupt"); self.assertEqual(self.f("d").read_text(encoding="utf-8"), "{broken", "坏文件一个字节不动")
        P.set_secret(self.me, "a", "k1", "a1-again")   # a 的目录第一轮已经清掉，这里是新项目 a 自己新配的
        self.assertEqual(P.merge(self.me, "a", "b"), ["k1->a/k1-2"], "摘掉出处以后再并：同名的改名保留，不当成迁过的跳掉")
        self.assertEqual([P.get_secret(self.me, "b", k) for k in ("a/k1", "a/k1-2")], ["a1", "a1-again"])
        self.assertEqual(P.merge(self.me, "a", "b"), [], "这一轮再敲一遍还是这一条，不生成 a/k1-3")

    def test_health_reports_a_broken_root_and_names_a_project_dir_taken_by_a_file(self):
        """根目录坏了所有项目都受影响，/status 要看得到：根目录是普通文件、软链接、读不出，都报 (project-secrets, 原因和修法)，不带密钥值；
        根目录不在是没配过，健康。目录的位置上是个普通文件（根目录、单个项目的都一样）：说的是“不是目录”，不误报 chmod 700。"""
        P = self.P
        self.assertEqual(P.health(self.me), [])   # 根目录不在：没配过
        self.seed("bad", "good"); real = self.root.with_name("kept-root")
        def back():   # 真目录挪回来、权限恢复，后面的用例照常
            if self.root.is_symlink() or (self.root.exists() and not self.root.is_dir()): os.unlink(self.root)
            elif self.root.is_dir(): shutil.rmtree(self.root)
            if real.exists(): shutil.move(str(real), str(self.root))
            if self.root.is_dir(): os.chmod(self.root, 0o700)
        self.addCleanup(back)
        shutil.move(str(self.root), str(real)); self.root.write_text("not a directory", encoding="utf-8")
        rows = P.health(self.me)
        self.assertEqual([p for p, _ in rows], ["project-secrets"]); self.assertIn("密钥根目录 " + str(self.root) + " 不是目录", rows[0][1])
        for no in ("chmod 700", "bad-val-plain", "good-val"): self.assertNotIn(no, rows[0][1])
        with self.assertRaises(P.SecretStoreError) as cm: P.get_secret(self.me, "good", "codeup_token")   # 读单个项目：说的也是根目录
        self.assertEqual((cm.exception.code, cm.exception.path), ("root_not_dir", str(self.root))); self.assertIn(str(self.root), str(cm.exception))
        text = self.e.b.status_text(self.e.ev("/status"))
        self.assertIn("· 密钥根目录 " + str(self.root) + " 不是目录", text); self.assertNotIn("服务正常。", text)
        for v in ("bad-val-plain", "good-val"): self.assertNotIn(v, text)
        os.unlink(self.root); self.root.symlink_to(real, target_is_directory=True)
        rows = P.health(self.me); self.assertEqual([p for p, _ in rows], ["project-secrets"]); self.assertIn("密钥根目录 " + str(self.root) + " 是软链接", rows[0][1])
        os.unlink(self.root); shutil.move(str(real), str(self.root)); os.chmod(self.root, 0o000)
        with self.assertRaises(OSError): os.listdir(self.root)   # 前提：真的读不出
        rows = P.health(self.me)
        self.assertEqual([p for p, _ in rows], ["project-secrets"]); self.assertIn("密钥根目录 " + str(self.root) + " 读不出", rows[0][1])
        self.assertIn("chmod 700 " + str(self.root), rows[0][1])
        os.chmod(self.root, 0o700); self.assertEqual(P.health(self.me), [])
        self.d("stray2").write_text("not a directory", encoding="utf-8")
        with self.assertRaises(P.SecretStoreError) as cm: P.get_secret(self.me, "stray2", "codeup_token")
        self.assertEqual(cm.exception.code, "dir_not_dir"); self.assertIn("项目 stray2 的密钥目录", str(cm.exception))
        self.assertIn("不是目录", str(cm.exception)); self.assertNotIn("chmod 700", str(cm.exception))

    def root_closed(self, proj, code, uid=None, hint=None):
        """根目录坏了：每个入口都以 code 失败关闭、不回退主机令牌、/status 也报根目录，错误路径指向根目录；set_secret 绝不碰/新建盐。"""
        P = self.P
        self.unlink_salt()
        got = []
        for name, fn in (("get_secret", lambda: P.get_secret(self.me, proj, "codeup_token", uid=uid)),
                   ("set_secret", lambda: P.set_secret(self.me, proj, "new_key", "new-val", uid=uid)),
                   ("remove_secret", lambda: P.remove_secret(self.me, proj, "codeup_token", uid=uid)),
                   ("merge", lambda: P.merge(self.me, proj, "dst", uid=uid)),
                   ("clear_origin", lambda: P.clear_origin(self.me, proj, "old", uid=uid)),
                   ("forget", lambda: P.forget(self.me, proj, uid=uid)),
                   ("_drop_dir", lambda: P._drop_dir(self.me, proj, uid=uid)),
                   ("_ensure_dir", lambda: P._ensure_dir(self.me, "newproj", uid=uid))):
            with self.assertRaises(P.SecretStoreError) as cm: fn()
            self.assertEqual(cm.exception.code, code, str(cm.exception))
            self.assertEqual(cm.exception.path, str(self.root))
            if hint: self.assertIn(hint, str(cm.exception))
            if name == "set_secret": self.assertFalse(os.path.lexists(self.salt), "坏根目录下 set_secret 绝不碰/新建盐")
            got.append(cm.exception)
        calls = []
        host = types.SimpleNamespace(secret_name="codeup_token", git_token=lambda cfg=None: calls.append(1) or "host-token")
        with self.assertRaises(P.SecretStoreError) as cm: P.resolve_codeup_token(self.me, proj, platform=host, uid=uid)
        self.assertEqual(cm.exception.code, code); self.assertEqual(calls, [], "根目录坏了不回退主机令牌")
        self.assertEqual(cm.exception.path, str(self.root))
        if hint: self.assertIn(hint, str(cm.exception))
        rows = P.health(self.me, uid=uid)
        self.assertEqual([p for p, _ in rows], ["project-secrets"])
        if hint: self.assertIn(hint, rows[0][1])
        self.assertFalse(any("victim-secret" in m or "new-val" in m for m in [str(x) for x in got] + [rows[0][1]]), "文案不带密钥值")
        return got

    def test_bad_root_symlink_fails_closed_everywhere(self):
        """根目录是软链接指向实例外完好目录：读写、取令牌、删条目、并项目、撤项目、体检全部 root_symlink 失败关闭，目标里不增不删。"""
        P = self.P
        P.set_secret(self.me, "victim", "codeup_token", "victim-secret")
        outside = Path(self.e.base) / "outside-project-secrets"
        if os.path.lexists(outside): shutil.rmtree(outside)
        shutil.move(str(self.root), str(outside))
        (outside / "victim" / "owner.txt").write_text("keep", encoding="utf-8")
        self.root.symlink_to(outside, target_is_directory=True)
        def restore():
            if self.root.is_symlink(): os.unlink(self.root)
            elif os.path.lexists(self.root): shutil.rmtree(self.root) if self.root.is_dir() else os.unlink(self.root)
            if os.path.lexists(outside): shutil.move(str(outside), str(self.root))
            if os.path.lexists(self.root): os.chmod(self.root, 0o700)
        self.addCleanup(restore)
        def snap():
            return sorted((str(p.relative_to(outside)), p.is_dir(), p.read_bytes() if p.is_file() else b"") for p in outside.rglob("*"))
        before = snap()
        rows = P.health(self.me)
        self.assertEqual([p for p, _ in rows], ["project-secrets"])
        self.assertIn("密钥根目录 " + str(self.root) + " 是软链接", rows[0][1])
        self.root_closed("victim", "root_symlink")
        self.assertIn("软链接", P.health(self.me)[0][1])
        self.assertEqual(snap(), before, "软链接根目录外的文件既没被写也没被删")
        self.assertFalse(os.path.lexists(outside / "newproj"), "没有往软链接目标里建目录")

    def test_bad_root_modes_fail_closed(self):
        """根目录权限过宽（组/其他位或特殊位）：所有入口 root_too_open、带 chmod 700 修复提示；0o000 仍是 root_unreadable。"""
        P = self.P
        P.set_secret(self.me, "victim", "codeup_token", "victim-secret")
        before = self.f("victim").read_bytes()
        try:
            for m in (0o777, 0o755, 0o750, 0o770, 0o1700):
                os.chmod(self.root, m)
                hint = "chmod 700 " + str(self.root)
                got = self.root_closed("victim", "root_too_open", hint=hint)
                self.assertIn(f"权限是 {m:04o}", str(got[0]))
                self.assertIn("chmod 700 " + str(self.root), P.health(self.me)[0][1])
                self.assertEqual(self.f("victim").read_bytes(), before, "宽权限根目录下不写盘")
                self.assertFalse(os.path.lexists(self.root / "dst"))
            os.chmod(self.root, 0o000)
            with self.assertRaises(P.SecretStoreError) as cm: P.get_secret(self.me, "victim", "codeup_token")
            self.assertEqual((cm.exception.code, cm.exception.path), ("root_unreadable", str(self.root)))
            self.unlink_salt()
            with self.assertRaises(P.SecretStoreError) as cm: P.set_secret(self.me, "victim", "k2", "v")
            self.assertEqual(cm.exception.code, "root_unreadable")
            self.assertFalse(os.path.lexists(self.salt), "坏根目录下 set_secret 绝不碰/新建盐")
            with self.assertRaises(P.SecretStoreError) as cm: P.forget(self.me, "victim")
            self.assertEqual(cm.exception.code, "root_unreadable")
            rows = P.health(self.me)
            self.assertEqual([p for p, _ in rows], ["project-secrets"])
            self.assertIn("密钥根目录 " + str(self.root) + " 读不出", rows[0][1])
            self.assertIn("chmod 700 " + str(self.root), rows[0][1])
        finally:
            os.chmod(self.root, 0o700)
        self.assertEqual(self.f("victim").read_bytes(), before)

    def test_bad_root_owner_fails_closed(self):
        """根目录属主不符（探测 uid 不同）：所有入口 root_owner 失败关闭，带 chown 修复提示。"""
        P = self.P
        P.set_secret(self.me, "victim", "codeup_token", "victim-secret")
        other = os.getuid() + 1
        hint = f"chown {other}:"
        got = self.root_closed("victim", "root_owner", uid=other, hint=hint)
        self.assertIn(f"chown {other}:{os.getgid()}", str(got[0]))
        self.assertIn(f"chown {other}:{os.getgid()}", P.health(self.me, uid=other)[0][1])
        self.assertEqual(P.get_secret(self.me, "victim", "codeup_token"), "victim-secret")
        self.assertEqual(P.health(self.me), [])

    def test_forget_removes_a_stray_file_and_reports_an_undeletable_directory(self):
        """撤项目时坏文件照删：项目目录的位置上是个普通文件也删掉。目录删不掉（里面留着主人自己的东西、没权限）抛带路径和人话的
        SecretStoreError，不甩裸 OSError，不假装删了（认识的 secrets.json 已经删掉，主人自己的东西不动）；修好后重跑不重复。"""
        P = self.P
        self.root.mkdir(mode=0o700)
        os.chmod(self.root, 0o700)
        self.d("stray").write_text("not a directory", encoding="utf-8")
        self.assertEqual(P.forget(self.me, "stray"), ["stray/？（文件坏了）"]); self.assertFalse(os.path.lexists(self.d("stray")))
        P.set_secret(self.me, "kept", "k", "v"); (self.d("kept") / "notes.txt").write_text("owner's own file", encoding="utf-8")
        with self.assertRaises(P.SecretStoreError) as cm: P.forget(self.me, "kept")
        self.assertEqual((cm.exception.code, cm.exception.project, cm.exception.path), ("drop_failed", "kept", str(self.d("kept"))))
        self.assertIn(str(self.d("kept")), str(cm.exception)); self.assertIn("挪走", str(cm.exception))
        self.assertFalse(os.path.lexists(self.f("kept"))); self.assertEqual((self.d("kept") / "notes.txt").read_text(encoding="utf-8"), "owner's own file")
        P.set_secret(self.me, "src", "k1", "v1"); P.set_secret(self.me, "dst", "k1", "d1"); (self.d("src") / "notes.txt").write_text("mine", encoding="utf-8")
        with self.assertRaises(P.SecretStoreError) as cm: P.merge(self.me, "src", "dst")   # 并项目删不掉源目录：同一个人话，不甩 OSError
        self.assertEqual((cm.exception.code, cm.exception.path), ("drop_failed", str(self.d("src"))))
        self.assertEqual(P.names(self.me, "dst"), ["k1", "src/k1"]); self.assertTrue(self.d("src").is_dir())
        os.unlink(self.d("src") / "notes.txt"); self.assertEqual(P.merge(self.me, "src", "dst"), []); self.assertFalse(os.path.lexists(self.d("src")))
        self.assertEqual(P.names(self.me, "dst"), ["k1", "src/k1"])
        os.chmod(self.d("dst"), 0o500)
        with self.assertRaises(P.SecretStoreError) as cm: P.forget(self.me, "dst")   # 没权限删：原因里写 Permission denied
        self.assertEqual(cm.exception.code, "drop_failed"); self.assertIn("Permission denied", str(cm.exception))
        os.chmod(self.d("dst"), 0o700)

    def test_file_modes_ignore_umask(self):
        """umask 收不掉密钥文件的位：umask 0o777 下 fsio.write(…, 0o600)、fsio.create_atomic 写出来的、set_secret 存的、新建的盐，落盘都是严格的 0600。"""
        P = self.P
        P.set_secret(self.me, "p", "codeup_token", "v"); self.unlink_salt()
        old = os.umask(0o777); self.addCleanup(os.umask, old)
        w, c = self.root / "w.bin", self.root / "c.bin"
        self.tk.fsio.write(str(w), "x", 0o600); self.assertEqual(mode_of(w), 0o600)
        self.tk.fsio.create_atomic(str(c), "x"); self.assertEqual(mode_of(c), 0o600)
        with self.assertRaises(FileExistsError): self.tk.fsio.create_atomic(str(c), "y")
        r = P.set_secret(self.me, "q", "codeup_token", "v")
        self.assertEqual(mode_of(self.f("q")), 0o600); self.assertEqual(mode_of(self.d("q")), 0o700)
        self.assertRegex(r["fp"], r"^sha256:[0-9a-f]{12}$"); self.assertEqual(mode_of(self.salt), 0o600)
        self.assertEqual(P.get_secret(self.me, "q", "codeup_token"), "v")

    def test_first_set_secret_on_a_fresh_instance_ignores_umask(self):
        """全新实例（project-secrets/ 还没建）在 umask 0o777 下第一次 set_secret：根目录建出来就是 0700（umask 收不掉位，不是 0000 后甩裸 PermissionError），
        项目目录 0700、密钥文件 0600、盐 0600，读得回来；根目录已经在（别的项目建的）时不动它。"""
        P = self.P
        self.assertFalse(os.path.lexists(self.root)); self.assertFalse(os.path.lexists(self.salt))   # 前提：全新
        old = os.umask(0o777); self.addCleanup(os.umask, old)
        r = P.set_secret(self.me, "p", "codeup_token", "v")
        self.assertEqual([mode_of(x) for x in (self.root, self.d("p"), self.f("p"), self.salt)], [0o700, 0o700, 0o600, 0o600])
        self.assertRegex(r["fp"], r"^sha256:[0-9a-f]{12}$"); self.assertEqual(P.get_secret(self.me, "p", "codeup_token"), "v")
        P.set_secret(self.me, "q", "codeup_token", "v")
        self.assertEqual([mode_of(x) for x in (self.root, self.d("q"), self.f("q"))], [0o700, 0o700, 0o600]); self.assertEqual(P.health(self.me), [])

    def test_resolve_codeup_token_full_table_and_never_reads_salt(self):
        """唯一真源全表：项目覆盖赢主机、项目无保留名回退主机、项目坏了/0644/软链/空值抛 SecretStoreError 且主机令牌文件 0 次打开；
        非法项目名不查项目文件直接回退主机；全程不创建、不读取盐文件。"""
        P, host_file = self.P, self.root.parent / "host-token"
        host_file.write_text("host-tok\n", encoding="utf-8")
        cfg = {"platforms": {"codeup": {"token": str(host_file)}}}
        P.set_secret(self.me, "p", "codeup_token", "proj-tok")
        P.set_secret(self.me, "q", "other", "x"); self.unlink_salt()
        self.assertEqual(P.resolve_codeup_token(self.me, "p", cfg=cfg), ("proj-tok", "project", "p"))
        self.assertFalse(self.salt.exists(), "取令牌绝不创建盐文件")
        self.assertEqual(P.resolve_codeup_token(self.me, "q", cfg=cfg), ("host-tok", "host", "q"))
        self.assertFalse(self.salt.exists())
        self.assertEqual(P.resolve_codeup_token(self.me, "bad-missing", cfg={"platforms": {"codeup": {"token": str(self.root.parent / "no-file")}}}), ("", "none", "bad-missing"))
        self.seed()
        def bad_file(obj=None, raw=None, mode=0o600):
            if os.path.lexists(self.d("bad")): shutil.rmtree(self.d("bad"))
            return self.write("bad", obj, mode=mode, raw=raw)
        def bad_link():
            if os.path.lexists(self.d("bad")): shutil.rmtree(self.d("bad"))
            p = bad_file(); p.unlink(); p.symlink_to(host_file)
        def bad_mode(): return bad_file({"version": 1, "secrets": {"codeup_token": self.good()}}, mode=0o644)
        for make, code in ((lambda: bad_file(raw="{bad"), "corrupt"), (bad_mode, "too_open"), (bad_link, "symlink"),
                           (lambda: bad_file({"version": 1, "secrets": {"codeup_token": {"value": " ", "fp": FP}}}), "shape")):
            make()
            real_open = open
            def no_host(file, *a, **k):
                if str(file) == str(host_file): raise AssertionError("项目密钥坏了却打开了主机令牌文件")
                return real_open(file, *a, **k)
            with mock.patch("builtins.open", no_host), mock.patch("io.open", no_host):
                with self.assertRaises(P.SecretStoreError) as cm: P.resolve_codeup_token(self.me, "bad", cfg=cfg)
            self.assertEqual(cm.exception.code, code)
        if os.path.lexists(self.d("bad")): shutil.rmtree(self.d("bad"))
        self.seed(); self.unlink_salt()
        with mock.patch.object(P, "_read", side_effect=AssertionError("非法短名不查项目文件")):
            self.assertEqual(P.resolve_codeup_token(self.me, "../x", cfg=cfg), ("host-tok", "host", "../x"))
        self.assertFalse(self.salt.exists())

    def test_resolve_project_follows_project_aliases(self):
        """旧短名经 members（projects.json 里的 aliases）归到新项目：写、读、元信息、取令牌、删都落在新项目的目录里，旧短名自己不建目录。"""
        P = self.P
        pj = Path(self.e.inst) / "state" / "projects.json"
        was = pj.read_bytes() if pj.exists() else None; self.addCleanup(self._restore_projects, pj, was)
        pj.write_text(json.dumps({"new": {"aliases": ["old"]}}), encoding="utf-8")
        self.assertEqual(P.resolve_project(self.me, "old"), "new"); self.assertEqual(P.resolve_project(self.me, "other"), "other")
        P.set_secret(self.me, "old", "codeup_token", "v-old")
        self.assertFalse(os.path.lexists(self.d("old"))); self.assertEqual(mode_of(self.d("new")), 0o700)
        self.assertEqual(P.get_secret(self.me, "old", "codeup_token"), "v-old"); self.assertEqual(P.get_secret(self.me, "new", "codeup_token"), "v-old")
        self.assertEqual(P.names(self.me, "old"), ["codeup_token"]); self.assertEqual(P.meta(self.me, "old"), P.meta(self.me, "new"))
        self.assertEqual(P.resolve_codeup_token(self.me, "old", platform=types.SimpleNamespace(secret_name="codeup_token", git_token=lambda cfg=None: "host")), ("v-old", "project", "new"))
        os.chmod(self.f("new"), 0o644)
        with self.assertRaises(P.SecretStoreError) as cm: P.get_secret(self.me, "old", "codeup_token")   # 归到同一个目录：坏就是坏，不当成没配
        self.assertEqual((cm.exception.code, cm.exception.project), ("too_open", "new"))
        os.chmod(self.f("new"), 0o600)
        self.assertTrue(P.remove_secret(self.me, "old", "codeup_token")); self.assertEqual(P.names(self.me, "new"), [])

    @staticmethod
    def _restore_projects(pj, was):
        if was is None:
            if pj.exists(): os.unlink(pj)
        else: pj.write_bytes(was)

    # ---- 5. /status 体检 ----
    def test_status_lists_bad_projects_without_values(self):
        self.seed("projbad", "projgood"); P = self.P
        text = self.e.b.status_text(self.e.ev("/status"))
        self.assertNotIn("projbad", text); self.assertNotIn("projgood", text)   # 健康的不报
        os.chmod(self.f("projbad"), 0o644)
        self.assertEqual([(p, "chmod 600" in m) for p, m in P.health(self.me)], [("projbad", True)])
        text = self.e.b.status_text(self.e.ev("/status"))
        self.assertIn("项目 projbad 的密钥文件权限是 0644", text); self.assertIn("chmod 600 " + str(self.f("projbad")), text)
        self.assertNotIn("projbad-val-plain", text); self.assertNotIn("projgood-val", text); self.assertNotIn("projgood", text)
        self.assertNotIn("服务正常。", text)
        self.f("projbad").write_text(""); os.chmod(self.f("projbad"), 0o600)
        text = self.e.b.status_text(self.e.ev("/status"))
        self.assertIn("项目 projbad 的密钥文件损坏", text); self.assertNotIn("服务正常。", text); self.assertNotIn("projbad-val-plain", text)
        os.unlink(self.f("projbad")); os.rmdir(self.d("projbad")); self.d("projbad").symlink_to(self.d("projgood"), target_is_directory=True)
        self.assertIn("项目 projbad 的密钥目录是软链接", self.e.b.status_text(self.e.ev("/status")))


    # ---- 6. 主人 CLI 与负责人申请 ----
    def cli(self, *args, stdin="", **env):
        return subprocess.run([sys.executable, str(Path(self.e.inst) / "tasks.py"), *args], input=stdin, capture_output=True, text=True,
                              env=self.e.clean_env(**env), cwd=str(self.e.inst), timeout=60)

    def test_owner_cli_set_list_remove_and_rejections(self):
        P = self.P
        r = self.cli("secret", "set", "proj", "k1", "--note", "用于演示", stdin="VAL-PLAIN-ONE\n")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("已写入项目 proj 密钥 k1", r.stdout); self.assertIn("sha256:", r.stdout)
        self.assertNotIn("VAL-PLAIN-ONE", r.stdout + r.stderr)
        self.assertEqual(P.get_secret(self.me, "proj", "k1"), "VAL-PLAIN-ONE")
        self.assertEqual(P.meta(self.me, "proj")["k1"]["purpose"], "用于演示")
        r = self.cli("secret", "list", "proj")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("k1", r.stdout); self.assertIn(P.meta(self.me, "proj")["k1"]["fp"], r.stdout)
        self.assertIn("用于演示", r.stdout); self.assertNotIn("VAL-PLAIN-ONE", r.stdout)
        good = Path(self.e.base) / "secret-file"
        good.write_text("VAL-FILE-TWO\n", encoding="utf-8"); good.chmod(0o600)
        r = self.cli("secret", "set", "proj", "k2", "--from-file", str(good))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr); self.assertEqual(P.get_secret(self.me, "proj", "k2"), "VAL-FILE-TWO")
        self.assertNotIn("VAL-FILE-TWO", r.stdout + r.stderr)
        good.chmod(0o644)
        r = self.cli("secret", "set", "proj", "k3", "--from-file", str(good))
        self.assertEqual(r.returncode, 1); self.assertIn("--from-file", r.stdout); self.assertFalse(P.names(self.me, "proj").count("k3"))
        good.chmod(0o600)
        link = Path(self.e.base) / "secret-link"; link.symlink_to(good)
        r = self.cli("secret", "set", "proj", "k3", "--from-file", str(link))
        self.assertEqual(r.returncode, 1); self.assertIn("--from-file", r.stdout); self.assertNotIn("k3", P.names(self.me, "proj"))
        for args in (("secret", "set", "proj", "k3", "--value", "PLAIN-BAD"), ("secret", "set", "proj", "k3", "PLAIN-BAD")):
            r = self.cli(*args)
            self.assertEqual(r.returncode, 1); self.assertIn("禁止在命令行参数中传密钥值", r.stdout); self.assertNotIn("PLAIN-BAD", r.stdout)
            self.assertNotIn("k3", P.names(self.me, "proj"))
        r = self.cli("secret", "set", "proj", "k3", stdin="   \n")
        self.assertEqual(r.returncode, 1); self.assertIn("密钥值不能为空", r.stdout)
        r = self.cli("secret", "set", "proj", "k3", stdin="SHOULD-NOT-STORE", FCB_TASK_ID="1")
        self.assertEqual(r.returncode, 1); self.assertIn("只允许主人在本机终端执行", r.stdout)
        r = self.cli("secret", "rm", "proj", "k1")
        self.assertEqual(r.returncode, 0, r.stdout); self.assertIn("已删除项目 proj 密钥 k1", r.stdout)
        self.assertIsNone(P.get_secret(self.me, "proj", "k1"))
        r = self.cli("secret", "remove", "proj", "not-there")
        self.assertEqual(r.returncode, 1); self.assertIn("没有名为 not-there", r.stdout)
        self.assertEqual(self.cli("secret", "remove", "proj", "k2").returncode, 0)
        r = self.cli("secret", "list", "proj")
        self.assertEqual(r.returncode, 0); self.assertIn("还没有项目密钥", r.stdout)

    def test_help_documents_secret_command_and_args(self):
        """ops.help_text('secret') 和总帮助里 secret 的说明及 --do/--project/--name/--why 都不是空白，也不漏 i18n: 坏键。"""
        ops = self.tk.ops
        def desc(text, flag):
            line = next((x for x in text.splitlines() if x.strip().startswith(flag + "：") or x.strip().startswith(flag + ":")), "")
            self.assertTrue(line, f"帮助缺 {flag}：{text}")
            body = line.split("：", 1)[1] if "：" in line else line.split(":", 1)[1]
            for tail in ("（必填）", "(required)"):
                if body.endswith(tail): body = body[:-len(tail)]
            return body.strip()
        one = ops.help_text("secret")
        self.assertTrue(one.splitlines()[1].strip(), "secret 命令主说明不能为空：" + one)
        for flag in ("--do", "--project", "--name", "--why"):
            self.assertTrue(desc(one, flag), f"{flag} 说明是空的：{one}")
        self.assertNotIn("i18n:", one)
        all_help = ops.help_text()
        self.assertIn("tasks.py secret", all_help)
        self.assertNotIn("i18n:", all_help)
        for flag in ("--do", "--project", "--name", "--why"):
            self.assertTrue(desc(all_help, flag), f"总帮助里 {flag} 说明是空的：{all_help}")

    def test_unknown_project_cli_set_list_reject_and_create_nothing(self):
        """未知项目 typo-proj：主人终端 secret set / list 都退出 1 且不创建任何目录（也不建盐）；remove 无残余目录同样拒，有残余目录仍允许清掉。"""
        P = self.P
        before = sorted(x.name for x in self.root.iterdir()) if self.root.exists() else []
        r = self.cli("secret", "set", "typo-proj", "k", stdin="VAL-NOPE\n")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("没有已登记的项目 typo-proj", r.stdout); self.assertIn("/projects", r.stdout)
        self.assertNotIn("VAL-NOPE", r.stdout + r.stderr)
        r = self.cli("secret", "list", "typo-proj")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("没有已登记的项目 typo-proj", r.stdout)
        r = self.cli("secret", "remove", "typo-proj", "k")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("没有已登记的项目 typo-proj", r.stdout)
        after = sorted(x.name for x in self.root.iterdir()) if self.root.exists() else []
        self.assertEqual(before, after); self.assertFalse(os.path.lexists(self.salt))
        self.assertFalse(os.path.lexists(self.root / "typo-proj"))
        P.set_secret(self.me, "typo-proj", "k", "v")   # 撤/并项目留下的残余目录仍允许清掉
        r = self.cli("secret", "remove", "typo-proj", "k")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("已删除项目 typo-proj 密钥 k", r.stdout)
        self.assertIsNone(P.get_secret(self.me, "typo-proj", "k"))

    def test_unknown_subcommand_prints_usage_and_exits_1(self):
        """主人终端未知子命令打印用法（含 remove|rm）并退出 1，不报“项目短名、密钥名或密钥值不合法”。"""
        r = self.cli("secret", "frobnicate")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        out = r.stdout + r.stderr
        self.assertIn("tasks.py secret set", out); self.assertIn("remove|rm", out)
        self.assertNotIn("项目短名、密钥名或密钥值不合法", out)

    def test_ask_requires_why_and_name_and_sends_nothing(self):
        """secret --do ask 缺 --why（或空白）或 --name：当场拒并返回 psecret.ask.why_required，绝不发出用途为空的权限请求。"""
        self.e.meminfo(64, 60)
        lead_task = self.e.wake_lead()
        perms = self.tk._mod("perms")
        n = len(perms.load(self.tk)["reqs"])
        for req in ({"do": "ask", "project": "proj", "name": "fresh_key"},
                    {"do": "ask", "project": "proj", "name": "fresh_key", "why": "   "},
                    {"do": "ask", "project": "proj", "why": "调用支付接口"},
                    {"do": "ask", "project": "proj", "name": "   ", "why": "调用支付接口"}):
            r = self.e.b.task_cmd({"task": lead_task["id"], "type": "task"}, "secret", req)
            self.assertIn("err", r, r); self.assertIn("必须写清 --name", r["err"])
        self.assertEqual(len(perms.load(self.tk)["reqs"]), n, "缺 --why/--name 当场退回，不发权限请求")

    def test_approved_secret_receipt_has_no_printf_or_echo(self):
        """_ex_psecret 批准回执不含 printf/echo（不把值写在命令行参数上），给的是 --from-file 安全写法。"""
        self.e.meminfo(64, 60)
        lead_task = self.e.wake_lead()
        r = self.e.b.task_cmd({"task": lead_task["id"], "type": "task"}, "secret",
                              {"do": "ask", "project": "proj", "name": "deploy_key", "why": "部署用"})
        self.assertIn("ok", r, r); pid = "p" + r["ok"].split("（p")[-1].split("）")[0]
        reply = self.e.b.perm_decide(pid, "once")
        self.assertIn("批准了", reply)
        self.assertIn("secret set proj deploy_key --from-file", reply)
        self.assertNotIn("printf", reply); self.assertNotIn("echo ", reply)

    def test_cli_help_and_missing_args_show_usage(self):
        """主人本机 tasks.py secret：--help/-h 退出 0 并打印主机和成员用法；缺参数（裸命令、list 缺项目、set/remove 缺名、--note/--from-file 缺值）退出 1 并打印用法。"""
        marker = "tasks.py secret set"
        markers = (marker, "tasks.py secret list", "remove|rm",
                   "tasks.py secret --do list", "tasks.py secret --do ask --name", "--why", "tasks.py help secret")
        for args in (("secret", "--help"), ("secret", "-h")):
            r = self.cli(*args)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            out = r.stdout + r.stderr
            for m in markers: self.assertIn(m, out)
        for args in (("secret",), ("secret", "list"), ("secret", "set", "proj"), ("secret", "remove", "proj"),
                     ("secret", "set", "proj", "k", "--note"), ("secret", "set", "proj", "k", "--from-file")):
            r = self.cli(*args)
            self.assertNotEqual(r.returncode, 0, f"{args} 应该失败：{r.stdout}{r.stderr}")
            self.assertIn(marker, r.stdout + r.stderr, f"{args} 缺参时要打印用法")

    def test_member_secret_list_ask_and_executor(self):
        self.e.meminfo(64, 60)
        lead_task = self.e.wake_lead()
        P = self.P
        P.set_secret(self.me, "proj", "pay_key", "VAL-EXISTING-9", note="支付签名")
        r = self.e.b.task_cmd({"task": lead_task["id"], "type": "task"}, "secret", {"do": "list", "project": "proj"})
        self.assertIn("ok", r, r)
        self.assertIn("pay_key", r["ok"]); self.assertIn("sha256:", r["ok"])
        self.assertNotIn("VAL-EXISTING-9", r["ok"])
        r = self.e.b.task_cmd({"task": lead_task["id"], "type": "task"}, "secret",
                              {"do": "ask", "project": "proj", "name": "fresh_key", "why": "调用支付接口"})
        self.assertIn("ok", r, r); pid = "p" + r["ok"].split("（p")[-1].split("）")[0]
        perms = self.tk._mod("perms")
        req = perms.get(self.tk, pid)
        self.assertEqual(req["status"], "pending")
        self.assertEqual(req["kind"], "改配置"); self.assertFalse(req["can_always"]); self.assertEqual(req["subject"], "")
        self.assertEqual(req["exec"]["type"], "psecret"); self.assertEqual(req["exec"]["ref"], "proj/fresh_key")
        spec = req["exec"]["spec"]
        self.assertEqual((spec["project"], spec["name"], spec["purpose"], spec["task"]), ("proj", "fresh_key", "调用支付接口", lead_task["id"]))
        self.assertEqual(spec["who"], self.tk.members.display(self.tk.members.of_task(self.tk, lead_task)))
        self.assertIn("调用支付接口", req["title"] + "\n".join(req["lines"]))
        self.assertNotIn("VAL-EXISTING-9", json.dumps(req, ensure_ascii=False))
        reply = self.e.b.perm_decide(pid, "once")
        self.assertIn("批准了", reply); self.assertIn("secret set proj fresh_key --from-file", reply)
        self.assertNotIn("printf", reply); self.assertNotIn("echo ", reply)
        self.assertEqual(perms.get(self.tk, pid)["status"], "allowed")
        self.assertNotIn("fresh_key", P.names(self.me, "proj"), "批准只给命令，不写值")
        r = self.e.b.task_cmd({"task": lead_task["id"], "type": "task"}, "secret",
                              {"do": "ask", "project": "proj", "name": "pay_key", "why": "轮换"})
        self.assertIn("ok", r, r); pid2 = "p" + r["ok"].split("（p")[-1].split("）")[0]
        req2 = perms.get(self.tk, pid2)
        self.assertIn(P.meta(self.me, "proj")["pay_key"]["fp"], "\n".join(req2["lines"]))
        self.assertIn("更换已有密钥", "\n".join(req2["lines"]))
        reply2 = self.e.b.perm_decide(pid2, "deny")
        self.assertIn("主人拒绝了", reply2); self.assertEqual(perms.get(self.tk, pid2)["status"], "denied")
        n = len(perms.load(self.tk)["reqs"])
        for name in ("codeup_token", "api_secret", "some_token"):
            r = self.e.b.task_cmd({"task": lead_task["id"], "type": "task"}, "secret", {"do": "ask", "project": "proj", "name": name, "why": "x"})
            self.assertIn("err", r, r); self.assertIn("保留名", r["err"])
        self.assertEqual(len(perms.load(self.tk)["reqs"]), n, "保留名当场退回，不发权限请求")
        ctx = {"by": "测试", "project": "", "write": True, "notify": lambda s: None, "creator": {}}
        ok, msg = self.tk.members.command(self.tk._me(), "member", {"do": "add", "name": "小兵", "repo": str(self.e.repo), "intro": "普通成员", "objective": "干活"}, ctx)
        self.assertTrue(ok, msg)
        plain = self.e.task(owner=False, member="小兵", thing="小兵-活", status="running")
        r = self.e.b.task_cmd({"task": plain["id"], "type": "task"}, "secret", {"do": "ask", "project": "proj", "name": "fresh_key", "why": "x"})
        self.assertIn("err", r, r); self.assertIn("主负责人", r["err"])
        r = self.e.b.task_cmd({"task": plain["id"], "type": "task"}, "secret", {"do": "list", "project": "proj"})
        self.assertIn("ok", r, r); self.assertNotIn("VAL-EXISTING-9", r["ok"])
        log = (Path(self.e.inst) / "state" / "decisions.jsonl").read_text(encoding="utf-8")
        self.assertIn('"psecret"', log); self.assertNotIn("VAL-EXISTING-9", log)


class English(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.shim = _Shim()
        cls.e = A.Inst(cls.shim, cfg_patch=lambda cfg: cfg.update(language="en"))
        cls.addClassCleanup(cls.shim.run_cleanups)
        cls.tk, cls.me, cls.P = cls.e.t, cls.e.t._me(), cls.e.t.psecrets
        cls.f = Path(cls.e.inst) / "state" / "project-secrets" / "p" / FILE

    def cli(self, *args):
        return subprocess.run([sys.executable, str(Path(self.e.inst) / "tasks.py"), *args], capture_output=True, text=True,
                              env=self.e.clean_env(), cwd=str(self.e.inst), timeout=60)

    def test_cli_help_is_english(self):
        """英文实例 tasks.py secret --help/-h：包含主机和成员用法及 help secret 指引，且没有汉字。"""
        markers = ("tasks.py secret set", "tasks.py secret list", "remove|rm",
                   "tasks.py secret --do list", "tasks.py secret --do ask --name", "--why", "tasks.py help secret")
        for args in (("secret", "--help"), ("secret", "-h")):
            r = self.cli(*args)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            out = r.stdout + r.stderr
            for m in markers: self.assertIn(m, out)
            self.assertIsNone(CJK.search(out), out)

    def test_errors_are_english(self):
        P = self.P
        tmp = str(Path(self.e.inst))   # 文案里的路径前缀先剥掉：TMPDIR 里有中文目录名不算文案夹中文
        P.set_secret(self.me, "p", "codeup_token", "v")
        for m in (0o644, 0o700):
            os.chmod(self.f, m)
            with self.assertRaises(P.SecretStoreError) as cm: P.get_secret(self.me, "p", "codeup_token")
            msg = str(cm.exception)
            self.assertIn("has mode %04o, wider than 0600" % m, msg); self.assertIn("no fallback to the owner's Codeup token", msg)
            self.assertIn("The owner should run chmod 600 " + str(self.f) + " on the host.", msg); self.assertFalse(CJK.search(msg.replace(tmp, "<tmp>")), msg)
        line = [ln for ln in self.e.b.status_text(self.e.ev("/status")).splitlines() if "secret file of project p" in ln]
        self.assertEqual(len(line), 1); self.assertFalse(CJK.search(line[0].replace(tmp, "<tmp>")), line[0])
        os.chmod(self.f, 0o600)

    def test_root_errors_are_english(self):
        """英文实例的 root_too_open / root_owner：带正确的 chmod/chown 修复命令、零汉字。"""
        P = self.P
        root = Path(self.e.inst) / "state" / "project-secrets"
        tmp = str(Path(self.e.inst))
        P.set_secret(self.me, "p", "codeup_token", "v")
        try:
            os.chmod(root, 0o755)
            with self.assertRaises(P.SecretStoreError) as cm: P.get_secret(self.me, "p", "codeup_token")
            msg = str(cm.exception)
            self.assertEqual(cm.exception.code, "root_too_open")
            self.assertIn("has mode 0755", msg); self.assertIn("run chmod 700 " + str(root), msg)
            self.assertFalse(CJK.search(msg.replace(tmp, "<tmp>")), msg)
            rows = P.health(self.me)
            self.assertEqual([p for p, _ in rows], ["project-secrets"])
            self.assertIn("run chmod 700 " + str(root), rows[0][1])
            self.assertFalse(CJK.search(rows[0][1].replace(tmp, "<tmp>")), rows[0][1])
        finally:
            os.chmod(root, 0o700)
        other = os.getuid() + 1
        with self.assertRaises(P.SecretStoreError) as cm: P.get_secret(self.me, "p", "codeup_token", uid=other)
        msg = str(cm.exception)
        self.assertEqual(cm.exception.code, "root_owner")
        self.assertIn("run chown %d:%d %s" % (other, os.getgid(), root), msg)
        self.assertFalse(CJK.search(msg.replace(tmp, "<tmp>")), msg)
        rows = P.health(self.me, uid=other)
        self.assertEqual([p for p, _ in rows], ["project-secrets"])
        self.assertIn("run chown %d:%d %s" % (other, os.getgid(), root), rows[0][1])
        self.assertFalse(CJK.search(rows[0][1].replace(tmp, "<tmp>")), rows[0][1])


if __name__ == "__main__":
    unittest.main()
