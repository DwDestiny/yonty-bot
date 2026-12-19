"""scrub.py：脱敏边界统一按 ASCII 收口，中文紧邻多段路径不漏遮、单段斜杠和纯中文列举不误遮、长串不卡顿。

Input:  纯字符串：中文紧邻的绝对路径、邮箱、家目录/~/飞书 ID/@用户名/令牌/认证/密钥行，以及长串
Output: unittest 结果
Pos:    app/scrub.py 的行为测试；不读盘、不联网、不调真程序，内容全是虚构的
"""
import os
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
import scrub  # noqa: E402


def s(text, lang="zh"):
    return scrub.scrub(text, lang, "/srv/i", "/srv/s", "/home/x")


class PathBoundaryTest(unittest.TestCase):
    def test_cjk_adjacent_absolute_paths_are_masked(self):
        for text, want in (("见/etc/hosts", "见<路径>"), ("位置在/srv/app/config.yaml", "位置在<路径>"),
                           ("读/var/log/a.log", "读<路径>"), ("读/srv/data/a.txt", "读<路径>"), ("中/etc/hosts", "中<路径>")):
            with self.subTest(text=text): self.assertEqual(s(text), want)
        for text in ("a/etc/hosts", "7/var/log/a.log", "x/srv/data/a.txt"):
            with self.subTest(text=text): self.assertEqual(s(text), text, "左边界仍是 ASCII 单词字符时不算独立路径")

    def test_pure_chinese_slash_lists_are_never_masked(self):
        for text in ("主人/同事/主控", "允许/拒绝", "首页/组件", "中/英", "一/二/三", "读/写/执行",
                     "权限：允许/拒绝。", "请说主人/同事/主控都行"):
            with self.subTest(text=text): self.assertEqual(s(text), text)

    def test_space_or_punctuation_before_chinese_path_still_masked(self):
        self.assertEqual(s("见 /中文/路径 完"), "见 <路径> 完")
        self.assertEqual(s("位置：（/中文/路径）"), "位置：（<路径>）")
        self.assertEqual(s("at /srv/private dir/prod-credential.txt then"), "at <路径> then")

    def test_cjk_adjacent_single_segment_slash_keeps_but_multi_segment_masks(self):
        for text in ("元/kg", "中文/English", "是/yes", "主人/同事/主控", "允许/拒绝", "见/etc"):
            with self.subTest(text=text): self.assertEqual(s(text), text)
        for text, want in (("见/etc/hosts", "见<路径>"), ("读/srv/data/a.txt", "读<路径>"),
                           ("负责人是/home/alice/x", "负责人是<家目录>"), ("看/var/log/app.log", "看<路径>")):
            with self.subTest(text=text): self.assertEqual(s(text), want)
        self.assertEqual(s("见 /etc"), "见 <路径>", "斜杠前是空白时单段照旧遮")
        self.assertEqual(s("( /tmp/a)"), "( <家目录>)", "斜杠前是 ASCII 标点时单段照旧遮")


class EmailBoundaryTest(unittest.TestCase):
    def test_mixed_chinese_and_english_neighbours(self):
        for text, want in (("联系alice@example.com发信", "联系<邮箱>发信"),
                           ("发起人：王芳@example.com（已处理）", "发起人：<邮箱>（已处理）"),
                           ("张三@qq.com发信", "<邮箱>发信"),
                           ("联系张三@qq.com，", "<邮箱>，"),
                           ("mail foo@bar.com end", "mail <邮箱> end")):
            with self.subTest(text=text): self.assertEqual(s(text), want)

    def test_non_email_at_forms_are_left_alone(self):
        for text in ("foo@bar", "x@bob", "a@b"):
            with self.subTest(text=text): self.assertEqual(s(text), text)
        self.assertEqual(s("xalice@example.com"), "<邮箱>", "紧挨英文前面仍是本地段的一部分，整段遮")
        self.assertEqual(s("hello_world@example.com"), "<邮箱>")


class HomeTildeIdUserBoundaryTest(unittest.TestCase):
    def test_home_and_tilde_with_cjk_neighbours(self):
        for text, want in (("负责人是/home/x", "负责人是<家目录>"), ("目录/home/张三/名单", "目录<家目录>"),
                           ("见~/work/张三合同.pdf", "见<家目录>"), ("路径/root/a", "路径<家目录>"),
                           ("用/tmp/x/y打开", "用<家目录>")):
            with self.subTest(text=text): self.assertEqual(s(text), want)
        self.assertEqual(s("a/home/x"), "a/home/x", "紧挨 ASCII 单词字符的不是独立家目录路径")
        self.assertEqual(s("~/x/y", "en"), "<home>")

    def test_feishu_ids_with_cjk_neighbours(self):
        for text, want in (("令牌cli_a1b2c3d4e5f6g7h8调用接口失败", "令牌<ID>调用接口失败"),
                           ("群ou_abcdef1234里", "群<ID>里"), ("（oc_abcdef1234）", "（<ID>）")):
            with self.subTest(text=text): self.assertEqual(s(text), want)
        for text in ("xcli_a1b2c3d4e5f6g7h8", "cli_args", "ou_abc"):
            with self.subTest(text=text): self.assertEqual(s(text), text)

    def test_user_boundaries(self):
        for text, want in (("群里的 @张三 说今天上线", "群里的 <用户名> 说今天上线"),
                           ("@李Tom 说", "<用户名> 说"), ("邮件给 @ops 组", "邮件给 <用户名> 组")):
            with self.subTest(text=text): self.assertEqual(s(text), want)
        for text in ("a@bob", "7@bob", "_@bob", "foo@bar"):
            with self.subTest(text=text): self.assertEqual(s(text), text)

    def test_token_auth_named_boundaries(self):
        tokens = ("sk-abcdef123456", "ghp_ABCDEFGHIJKLMNOPQRST", "AKIAABCDEFGHIJKLMNOP",
                  "xoxb-12345678-abcdefgh", "AIza" + "a" * 32, "eyJabcdefghij.abcdefghij.abcde")
        for tok in tokens:
            for pre, suf in (("", ""), ("前", "后"), ("（", "）")):
                with self.subTest(tok=tok, pre=pre, suf=suf):
                    out = s(pre + tok + suf)
                    self.assertNotIn(tok, out); self.assertIn("***", out)
        for tok in tokens:
            with self.subTest(tok=tok): self.assertIn(tok, s("a" + tok), "紧挨 ASCII 单词字符的不是单独令牌")
        self.assertEqual(s("认证Basic a|b!c"), "认证Basic ***")
        self.assertEqual(s("头是Bearer abc$def"), "头是Bearer ***")
        self.assertEqual(s("xBearer abc"), "xBearer abc")
        self.assertEqual(s("前 token=abcdef后"), "前 token=***")
        self.assertEqual(s("KeyError: 'x' token=abcdef"), "KeyError: 'x' token=***")
        self.assertEqual(s("KeyError: 'x'"), "KeyError: 'x'")


class LongRunPerformanceTest(unittest.TestCase):
    def test_long_runs_stay_linear(self):
        samples = ('.' * 100000, 'a' * 100000, '张' * 100000, '主人/同事/主控' * 12000,
                   '/a' * 50000, '联系alice@example.com发信' * 3000, '见/etc/hosts' * 8000)
        for text in samples:
            t0 = time.perf_counter(); s(text); dt = time.perf_counter() - t0
            with self.subTest(head=text[:12], n=len(text)): self.assertLess(dt, 2.0, f"{dt:.2f}s")


class SecretFormatAlignmentTest(unittest.TestCase):
    """sec64：密钥格式覆盖对齐 hooks/git/fcb-githook 的 SCAN（私钥、AWS/阿里云/腾讯云等），正常中文和路径不误伤。"""

    def test_cloud_and_private_key_formats_are_masked(self):
        samples = (
            "-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA\n-----END RSA PRIVATE KEY-----",
            "-----BEGIN OPENSSH PRIVATE KEY-----",
            "AKIA" + "ABCDEFGHIJKLMNOP",
            "ASIA" + "ABCDEFGHIJKLMNOP",
            "LTAI" + "abcdefghijkl123456",
            "AKID" + "a" * 32,
            "glpat-" + "a" * 24,
            "npm_" + "a" * 36,
            "sk-ant-" + "a" * 24,
            "rk_live_" + "a" * 20,
            "xoxs-abcdefghij",
        )
        for tok in samples:
            with self.subTest(tok=tok[:18]):
                out = s("前" + tok + " 后")
                self.assertNotIn(tok, out)
                self.assertIn("***", out)

    def test_gitlab_token_with_underscore_is_masked_as_a_whole(self):
        tok = "glpat-abcdefghij_klmnopqrstuvwxyz"
        self.assertEqual(s("前" + tok + " 后"), "前*** 后")
        self.assertEqual(s("前glpat-" + "a" * 19 + " 后"), "前glpat-" + "a" * 19 + " 后", "不到 20 个字符的不算令牌")

    def test_normal_chinese_and_short_prefixes_stay_visible(self):
        for text in ("主人/同事/主控", "允许/拒绝", "元/kg", "中文/English", "见/etc/hosts", "AKIA1234", "LTAI短", "AKID短"):
            with self.subTest(text=text):
                if text == "见/etc/hosts": self.assertEqual(s(text), "见<路径>")
                else: self.assertEqual(s(text), text)

    def test_connection_string_password_is_masked(self):
        out = s("数据库 postgres://user:supersecret@db.example.com/app 连上了")
        self.assertNotIn("supersecret", out)
        self.assertIn("postgres://***", out)


if __name__ == "__main__":
    unittest.main()
