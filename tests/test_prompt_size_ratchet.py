"""注入给三种角色的规则字数棘轮：不超过基线，只许减。

Input:  tests/prompt_size.py 的 measure（临时实例真拼，不连任何真服务）
Output: unittest 结果
Pos:    静态棘轮（slim）：基线只能往下改；瘦了身把基线调小，胖了先删内容
"""
import sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import prompt_size  # noqa: E402

# 基线（slim 第一轮后实测，瘦身前 zh 7553/4145/3974、en 20811/11404/10935）：zh ctrl 6759 lead 3741 member 3570；en ctrl 18574 lead 10399 member 9930。主幕僚补回旁听“涉及私密、拿不准的不插”和“里面有主人的发言也一样”（没有代码拦，不能删），ctrl 基线随之调到 zh 6811、en 18789。只许减。
BASELINE = {"zh": {"ctrl": 6811, "lead": 3741, "member": 3570}, "en": {"ctrl": 18789, "lead": 10399, "member": 9930}}


class PromptSizeRatchet(unittest.TestCase):
    def test_injected_rule_chars_do_not_exceed_baseline(self):
        got = prompt_size.measure(self)
        problems = []
        for lang in ("zh", "en"):
            for role in ("ctrl", "lead", "member"):
                if got[lang][role] > BASELINE[lang][role]:
                    problems.append(f"{lang} {role} 注入 {got[lang][role]} 字，超过基线 {BASELINE[lang][role]}")
        self.assertEqual([], problems, '；'.join(problems) + '。给人看的规则文字只许减：先删内容再把 tests/test_prompt_size_ratchet.py 的基线调小')


if __name__ == '__main__':
    unittest.main()
