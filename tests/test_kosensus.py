"""kosensus 시험. 표준 라이브러리만: python -m unittest discover -s tests"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "kosensus" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from personas import PersonaPool  # noqa: E402
from simulate import SKIP, simulate, validate  # noqa: E402
import report  # noqa: E402

POOL = PersonaPool()
AGREE = {"min": 1, "max": 5, "labels": {"1": "전혀", "5": "매우"}}


def survey(qs, latent=None):
    return {"title": "t", "sections": [{"id": "S", "title": "s"}], "latent_factors": latent or [], "questions": qs}


class PoolTest(unittest.TestCase):
    def test_size_and_columns(self):
        self.assertEqual(POOL.n, 1_000_000)
        p = POOL.person(0)
        for k in ("sex", "age", "age_band", "province", "occupation"):
            self.assertIn(k, p)

    def test_filters(self):
        idx = POOL.select({"sex": ["여자"], "age_band": ["30대"], "province": ["서울"]})
        self.assertTrue(0 < len(idx) < 50_000)
        for i in idx[:200]:
            p = POOL.person(i)
            self.assertEqual((p["sex"], p["age_band"], p["province"]), ("여자", "30대", "서울"))

    def test_bad_filter_value(self):
        with self.assertRaises(ValueError):
            POOL.select({"province": ["서울특별시"]})
        with self.assertRaises(ValueError):
            POOL.select({"mode": "expert"})

    def test_keywords_and_age(self):
        idx = POOL.select({"occupation_keywords": ["토목"], "occupation_exclude": ["전직"], "age_min": 30, "age_max": 39})
        for i in idx:
            p = POOL.person(i)
            self.assertIn("토목", p["occupation"])
            self.assertNotIn("전직", p["occupation"])
            self.assertTrue(30 <= p["age"] <= 39)

    def test_sample_deterministic(self):
        a, _ = POOL.sample({"sex": ["남자"]}, 50, 7)
        b, _ = POOL.sample({"sex": ["남자"]}, 50, 7)
        c, _ = POOL.sample({"sex": ["남자"]}, 50, 8)
        self.assertEqual([p["pid"] for p in a], [p["pid"] for p in b])
        self.assertNotEqual([p["pid"] for p in a], [p["pid"] for p in c])

    def test_quota(self):
        f = {"mode": "expert", "occupation_keywords": ["토목", "행정"],
             "quotas": [{"label": "A", "share": 0.3, "occupation_keywords": ["토목"]},
                        {"label": "B", "share": 0.7, "occupation_keywords": ["행정"]}]}
        people, _ = POOL.sample(f, 100, 1)
        self.assertEqual(sum(p["quota"] == "A" for p in people), 30)
        self.assertEqual(sum(p["quota"] == "B" for p in people), 70)


class SelectorTest(unittest.TestCase):
    def test_form_has_all_groups_with_default_all(self):
        import selector
        form = selector.build_form(POOL)
        for name in ("응답자유형", "지역", "성별", "혼인상태", "연령대", "학력", "직업군", "가구형태", "표본수"):
            self.assertIn(f'data-name="{name}"', form)
        self.assertGreaterEqual(form.count('data-value="전체" aria-pressed="true"'), 7)
        self.assertIn("전남광주", form)
        self.assertNotIn("<script", form)

    def test_parse(self):
        import selector
        f, n = selector.parse_answer("설문 응답자 details — 응답자유형: 전문가 · 지역: 서울, 전남광주 · 성별: 전체 · "
                                     "연령대: 전체, 30대 · 직업군: IT/데이터/정보통신, 사무/행정/회계/기획 · 표본수: 500")
        self.assertEqual(n, 500)
        self.assertEqual(f["mode"], "expert")
        self.assertEqual(f["province"], ["서울", "전남", "광주"])
        self.assertNotIn("sex", f)
        self.assertEqual(f["age_band"], ["30대"])
        self.assertEqual(f["occupation_group"], ["IT/데이터/정보통신", "사무/행정/회계/기획"])
        self.assertEqual(POOL.check_filters({k: v for k, v in f.items() if k != "mode"}), [])

    def test_parse_all_defaults(self):
        import selector
        f, n = selector.parse_answer("지역: 전국 전체 · 성별: 전체 · 표본수: 300")
        self.assertEqual(f, {"mode": "general"})
        self.assertEqual(n, 300)


class SimTest(unittest.TestCase):
    people = POOL.sample({}, 400, 3)[0]

    def test_validate_catches(self):
        s = survey([{"id": "Q1", "section": "S", "type": "single", "text": "x",
                     "options": [{"code": 1, "label": "a"}, {"code": 2, "label": "b"}],
                     "rubric": {"base_logits": {"1": 0}}},
                    {"id": "Q2", "section": "S", "type": "likert", "text": "y", "scale": AGREE,
                     "ask_if": {"question": "Q9", "in": [1]}, "rubric": {"mean": 3,
                                                                       "drivers": [{"attribute": "income", "weights": {}}]}}])
        errs = "\n".join(validate(s))
        self.assertIn("빠진 보기", errs)
        self.assertIn("앞에 없는 문항", errs)
        self.assertIn("income", errs)

    def test_likert_mean_and_dk(self):
        s = survey([{"id": "Q1", "section": "S", "type": "likert", "text": "x", "scale": AGREE,
                     "dk": {"code": 9, "label": "모름"}, "rubric": {"mean": 3.9, "sd": 0.8, "dk_rate": 0.1}}])
        rows = simulate(s, self.people, 1)
        st = report.stat_question(s["questions"][0], rows)
        self.assertAlmostEqual(st["mean"], 3.9, delta=0.15)
        self.assertAlmostEqual(st["dk_rate"], 0.1, delta=0.04)

    def test_skip_exclusive_max(self):
        s = survey([
            {"id": "Q1", "section": "S", "type": "single", "text": "x",
             "options": [{"code": 1, "label": "예"}, {"code": 2, "label": "아니오"}],
             "rubric": {"base_logits": {"1": 0, "2": 0}}},
            {"id": "Q2", "section": "S", "type": "multi", "text": "y", "ask_if": {"question": "Q1", "in": [1]},
             "max_select": 2, "exclusive": [4],
             "options": [{"code": c, "label": str(c)} for c in (1, 2, 3, 4)],
             "rubric": {"select_rates": {"1": 0.8, "2": 0.8, "3": 0.8, "4": 0.2}}}])
        rows = simulate(s, self.people, 1)
        for r in rows:
            a1, a2 = r["answers"]["Q1"], r["answers"]["Q2"]
            if a1 == 2:
                self.assertEqual(a2, SKIP)
            else:
                self.assertTrue(1 <= len(a2) <= 2)
                if 4 in a2:
                    self.assertEqual(a2, [4])

    def test_answer_driver_and_latent(self):
        s = survey([
            {"id": "Q1", "section": "S", "type": "likert", "text": "x", "scale": AGREE,
             "rubric": {"mean": 3, "sd": 0.5, "latent": [{"factor": "F", "loading": 1.0}]}},
            {"id": "Q2", "section": "S", "type": "likert", "text": "y", "scale": AGREE,
             "rubric": {"mean": 3, "sd": 0.5, "latent": [{"factor": "F", "loading": 1.0}]}}],
            latent=[{"id": "F", "label": "f"}])
        rows = simulate(s, self.people, 1)
        xs = [r["answers"]["Q1"] for r in rows]
        ys = [r["answers"]["Q2"] for r in rows]
        mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
        cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
        vx = sum((x - mx) ** 2 for x in xs)
        vy = sum((y - my) ** 2 for y in ys)
        self.assertGreater(cov / (vx * vy) ** 0.5, 0.4)  # 공통 요인으로 상관이 생긴다

    def test_deterministic(self):
        s = survey([{"id": "Q1", "section": "S", "type": "likert", "text": "x", "scale": AGREE, "rubric": {"mean": 3}}])
        self.assertEqual(simulate(s, self.people, 5), simulate(s, self.people, 5))


class CliTest(unittest.TestCase):
    def test_example_end_to_end(self):
        ex = ROOT / "examples"
        with tempfile.TemporaryDirectory() as d:
            cli = [sys.executable, str(SCRIPTS / "kosensus.py")]
            subprocess.run(cli + ["validate", "--survey", str(ex / "ai_service_survey.json")], check=True,
                           capture_output=True)
            subprocess.run(cli + ["run", "--survey", str(ex / "ai_service_survey.json"),
                                  "--filters", str(ex / "filters_general.json"), "--n", "200", "--seed", "1",
                                  "--out", d], check=True, capture_output=True)
            out = Path(d) / "r.html"
            subprocess.run(cli + ["report", "--results", str(Path(d) / "results.json"),
                                  "--notes", str(ex / "ai_service_notes.json"), "--out", str(out)],
                           check=True, capture_output=True)
            html = out.read_text(encoding="utf-8")
            self.assertIn("실제 응답이 아닌 가상 응답", html)
            self.assertIn("Nemotron-Personas-Korea", html)
            self.assertIn("data:text/csv;base64,", html)
            for head in ("01 / 조사 개요", "02 / 전반적인 조사결과 요약", "03 / 세부 조사 결과", "04 / 참고자료"):
                self.assertIn(head, html)
            self.assertIn("[Base: 전체 응답자, N=200", html)
            self.assertIn("분기 해당자(문1 ①②③ 응답자)", html)


class SafetyTest(unittest.TestCase):
    """공개 저장소에 API 관련 자료가 들어가지 않게 막는다."""
    PATTERNS = [r"AKIA[0-9A-Z]{16}", r"sk-[A-Za-z0-9_-]{20,}", r"nvapi-", r"(?i)bedrock", r"(?i)aws_(access|secret)",
                r"(?i)api[_-]?key\s*[=:]", r"(?i)secret[_-]?key", r"(?i)bearer\s+[A-Za-z0-9._-]{10,}", r"ghp_[A-Za-z0-9]{20,}"]

    def tracked_text_files(self):
        out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True).stdout.split()
        files = [ROOT / f for f in out] if out else [p for p in ROOT.rglob("*") if p.is_file() and ".git" not in p.parts]
        return [f for f in files if f.suffix in {".py", ".md", ".json", ".txt", ".html", ".yml", ".yaml", ".cfg", ".toml", ""}
                and f.name not in {"test_kosensus.py"}]

    def test_no_secrets(self):
        import re
        for f in self.tracked_text_files():
            text = f.read_text(encoding="utf-8", errors="ignore")
            for pat in self.PATTERNS:
                self.assertIsNone(re.search(pat, text), f"{f.relative_to(ROOT)} 에 {pat}")

    def test_scripts_make_no_network_calls(self):
        import re
        for f in SCRIPTS.glob("*.py"):
            text = f.read_text(encoding="utf-8")
            self.assertIsNone(re.search(r"^\s*(import|from)\s+(urllib|requests|http|socket|boto3|botocore|anthropic|openai)\b",
                                        text, re.M), f.name)


if __name__ == "__main__":
    unittest.main()
