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

import numpy as np  # noqa: E402

from personas import PersonaPool  # noqa: E402
from simulate import lint, validate  # noqa: E402
from engine import SKIP, PersonaArrays, select_np, simulate_all  # noqa: E402
from stats import stat_question  # noqa: E402

POOL = PersonaPool()


def run(survey, filters=None, seed=1, quotas=None):
    idx = select_np(POOL, filters or {})
    people = PersonaArrays(POOL, idx)
    w = people.set_quotas(quotas) if quotas else np.ones(people.n)
    return simulate_all(survey, people, seed), w, people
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

    def test_select_np_matches_python(self):
        f = {"sex": ["여자"], "age_band": ["30대", "40대"], "occupation_keywords": ["행정"], "occupation_exclude": ["전직"]}
        self.assertEqual(list(select_np(POOL, f)), POOL.select(f))

    def test_all_means_one_million(self):
        self.assertEqual(len(select_np(POOL, {"mode": "general"})), 1_000_000)

    def test_quota_weights(self):
        f = {"mode": "expert", "occupation_keywords": ["토목", "행정"]}
        q = [{"label": "A", "share": 0.3, "occupation_keywords": ["토목"]},
             {"label": "B", "share": 0.7, "occupation_keywords": ["행정"]}]
        people = PersonaArrays(POOL, select_np(POOL, f))
        w = people.set_quotas(q)
        lab = people.codes["quota"]
        self.assertAlmostEqual(w[lab == 0].sum() / w.sum(), 0.3, places=6)
        self.assertAlmostEqual(w[lab == 1].sum() / w.sum(), 0.7, places=6)


class SelectorTest(unittest.TestCase):
    def test_form_has_all_groups_with_default_all(self):
        import selector
        form = selector.build_form(POOL)
        for name in ("기준연도", "대상직업", "지역", "성별", "혼인상태", "연령대", "학력", "직업군", "가구형태"):
            self.assertIn(f'data-name="{name}"', form)
        self.assertNotIn("표본수", form)
        self.assertGreaterEqual(form.count('data-value="전체" aria-pressed="true"'), 7)
        self.assertIn("전남광주", form)
        self.assertNotIn("<script", form)

    def test_parse(self):
        import selector
        f = selector.parse_answer("설문 응답자 details — 응답자유형: 전문가 · 지역: 서울, 전남광주 · 성별: 전체 · "
                                  "연령대: 전체, 30대 · 직업군: IT/데이터/정보통신, 사무/행정/회계/기획")
        self.assertEqual(f["mode"], "expert")
        self.assertEqual(f["province"], ["서울", "전남", "광주"])
        self.assertNotIn("sex", f)
        self.assertEqual(f["age_band"], ["30대"])
        self.assertEqual(f["occupation_group"], ["IT/데이터/정보통신", "사무/행정/회계/기획"])
        self.assertEqual(POOL.check_filters({k: v for k, v in f.items() if k != "mode"}), [])

    def test_parse_year_and_job(self):
        import selector
        f = selector.parse_answer("설문 응답자 details — 기준연도: 2025 · 대상직업: 질문지 대상 직업만 · 성별: 여자")
        self.assertEqual((f["base_year"], f["mode"], f["sex"]), (2025, "expert", ["여자"]))
        self.assertTrue(POOL.check_filters({"base_year": 2019}))
        form = selector.build_form(POOL)
        for name in ("기준연도", "대상직업", "고르는 방법"):
            self.assertIn(name, form)

    def test_population_weights(self):
        import population as P
        ab, sx, age = (P._col(POOL, k) for k in ("age_band", "sex", "age"))
        self.assertTrue((P.pool_weights(POOL, 2024) == 1).all())
        for y in (2025, 2026):
            w, d = P.pool_weights(POOL, y), P.info(y)["sex_age"]
            tot = sum(map(sum, d.values()))
            a = age >= 20
            for si, s in enumerate(POOL.values["sex"]):
                for ai in range(6):
                    got = w[a & (sx == si) & (ab == ai)].sum() / w[a].sum()
                    self.assertAlmostEqual(got, d[s][ai] / tot, places=5)

    def test_population_education_and_job_changes(self):
        import population as P
        a = P._col(POOL, "age") >= 20
        job, ab = P.job_codes(POOL), P._col(POOL, "age_band")
        hi = np.isin(P._col(POOL, "education_level"), [POOL.values["education_level"].index(v) for v in ("4년제 대학교", "대학원")])
        up = []
        for y in P.YEARS:
            w = P.pool_weights(POOL, y)
            up.append(w[a & hi].sum() / w[a].sum())
            m = a & (ab == 2)  # 40대 취업률은 공식 고용률 변화만큼
            r0 = (job[m] > 0).mean()
            em = P._D["employment"]
            self.assertAlmostEqual(w[m & (job > 0)].sum() / w[m].sum(), r0 + (em[str(y)][2] - em["2024"][2]) / 100, places=4)
            self.assertGreater(w.sum() ** 2 / (w ** 2).sum() / POOL.n, 0.95)
            self.assertAlmostEqual(w.mean(), 1.0, places=6)
        self.assertTrue(up[0] < up[1] < up[2])
        self.assertIn("province", P.info(2025))

    def test_target_year_lets_population_shift_result(self):
        import population as P
        q = {"id": "Q", "section": "S", "type": "single", "text": "t",
             "options": [{"code": 1, "label": "a"}, {"code": 2, "label": "b"}],
             "rubric": {"target": {"1": 0.5, "2": 0.5},
                        "drivers": [{"attribute": "age_band", "option_weights": {"70대 이상": {"1": 4}}}]}}
        people = PersonaArrays(POOL, np.arange(POOL.n))
        w = P.respondent_weights(people, 2026)
        share = lambda s: float(w[simulate_all(s, people, 1, w, P.fit_weights(s, people, 2026))["Q"] == 1].sum() / w.sum())  # noqa: E731
        s = survey([q])
        self.assertAlmostEqual(share(s), 0.5, places=2)
        q["rubric"]["target_year"] = 2024
        self.assertGreater(share(s), 0.505)

    def test_priors_respect_base_year(self):
        from priors import Priors
        self.assertLessEqual(max(i["y"] for i in Priors(max_year=2024).items), 2024)

    def test_parse_all_defaults(self):
        import selector
        f = selector.parse_answer("지역: 전국 전체 · 성별: 전체 · 혼인상태: 전체")
        self.assertEqual(f, {"mode": "general", "base_year": 2026})
        self.assertEqual(len(select_np(POOL, f)), 1_000_000)


class SimTest(unittest.TestCase):
    F = {"province": ["세종"]}  # 시험은 작은 지역 전원(약 7천 명)으로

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
        ans, w, _ = run(s, self.F)
        st = stat_question(s["questions"][0], ans, w)
        self.assertAlmostEqual(st["mean"], 3.9, delta=0.05)
        self.assertAlmostEqual(st["dk_rate"], 0.1, delta=0.02)

    def test_skip_exclusive_max(self):
        s = survey([
            {"id": "Q1", "section": "S", "type": "single", "text": "x",
             "options": [{"code": 1, "label": "예"}, {"code": 2, "label": "아니오"}],
             "rubric": {"base_logits": {"1": 0, "2": 0}}},
            {"id": "Q2", "section": "S", "type": "multi", "text": "y", "ask_if": {"question": "Q1", "in": [1]},
             "max_select": 2, "exclusive": [4],
             "options": [{"code": c, "label": str(c)} for c in (1, 2, 3, 4)],
             "rubric": {"select_rates": {"1": 0.8, "2": 0.8, "3": 0.8, "4": 0.2}}}])
        ans, w, _ = run(s, self.F)
        a1, a2 = ans["Q1"], ans["Q2"]
        self.assertTrue(np.all(a2[a1 == 2] == SKIP))
        b = a2[a1 == 1]
        cnt = sum(((b >> k) & 1) for k in range(4))
        self.assertTrue(np.all((cnt >= 1) & (cnt <= 2)))
        has4 = ((b >> 3) & 1) == 1
        self.assertTrue(np.all(b[has4] == 8))  # 배타 보기는 혼자

    def test_answer_driver_and_latent(self):
        s = survey([
            {"id": "Q1", "section": "S", "type": "likert", "text": "x", "scale": AGREE,
             "rubric": {"mean": 3, "sd": 0.5, "latent": [{"factor": "F", "loading": 1.0}]}},
            {"id": "Q2", "section": "S", "type": "likert", "text": "y", "scale": AGREE,
             "rubric": {"mean": 3, "sd": 0.5, "latent": [{"factor": "F", "loading": 1.0}]}},
            {"id": "Q3", "section": "S", "type": "single", "text": "z",
             "options": [{"code": 1, "label": "a"}, {"code": 2, "label": "b"}],
             "rubric": {"base_logits": {"1": 0, "2": 0},
                        "answer_drivers": [{"question": "Q1", "option_weights": {"5": {"1": 5}}}]}}],
            latent=[{"id": "F", "label": "f"}])
        ans, w, _ = run(s, self.F)
        self.assertGreater(np.corrcoef(ans["Q1"], ans["Q2"])[0, 1], 0.4)  # 공통 요인으로 상관
        self.assertGreater((ans["Q3"][ans["Q1"] == 5] == 1).mean(), 0.95)  # 앞 문항 연관

    def test_open_and_numeric(self):
        s = survey([
            {"id": "Q1", "section": "S", "type": "numeric", "text": "n",
             "rubric": {"center": 10, "spread": 2, "min": 0, "round": 1, "nonresponse_rate": 0.1}},
            {"id": "Q2", "section": "S", "type": "open", "text": "o",
             "rubric": {"response_rate": 0.3, "themes": [{"id": "T1", "label": "a", "weight": 3, "examples": ["가", "나"]},
                                                          {"id": "T2", "label": "b", "weight": 1, "examples": ["다"]}]}}])
        ans, w, people = run(s, self.F)
        st = stat_question(s["questions"][0], ans, w)
        self.assertAlmostEqual(st["median"], 10, delta=0.5)
        self.assertAlmostEqual(st["nonresponse"] / st["asked"], 0.1, delta=0.02)
        st2 = stat_question(s["questions"][1], ans, w, people=people)
        self.assertAlmostEqual(st2["answered"] / st2["asked"], 0.3, delta=0.03)
        self.assertGreater(st2["themes"]["T1"]["count"], st2["themes"]["T2"]["count"])
        self.assertTrue(st2["themes"]["T1"]["examples"])

    def test_deterministic(self):
        s = survey([{"id": "Q1", "section": "S", "type": "likert", "text": "x", "scale": AGREE, "rubric": {"mean": 3}}])
        a1, _, _ = run(s, self.F, seed=5)
        a2, _, _ = run(s, self.F, seed=5)
        self.assertTrue(np.array_equal(a1["Q1"], a2["Q1"]))


class TargetTest(unittest.TestCase):
    """rubric.target: 전체 비율을 정확히 맞추고, drivers 는 집단 차이만 만든다."""

    def test_likert_target_and_direction(self):
        q = {"id": "Q1", "type": "likert", "text": "t", "section": "S", "scale": AGREE,
             "rubric": {"target": {"1": 0.87, "2": 0.10, "3": 0.02, "4": 0.01, "5": 0.0}, "sd": 0.9,
                        "drivers": [{"attribute": "age_band", "weights": {"70대 이상": 0.8, "20대": -0.3}},
                                    {"attribute": "sex", "weights": {"여자": 0.1}},
                                    {"attribute": "edu3", "weights": {"대졸 이상": 0.2}}]}}
        s = survey([q])
        self.assertEqual(validate(s), [])
        self.assertEqual(lint(s), [])
        ans, w, people = run(s, {"province": ["세종"]})
        a = ans["Q1"]
        self.assertAlmostEqual(float((a == 1).mean()), 0.87, delta=0.005)
        self.assertEqual(int((a == 5).sum()), 0)
        ac, av = people.attr("age_band")
        old, young = a[ac == av.index("70대 이상")], a[ac == av.index("20대")]
        self.assertGreater(old.mean(), young.mean())

    def test_single_target(self):
        q = {"id": "Q1", "type": "single", "text": "t", "section": "S",
             "options": [{"code": 1, "label": "a"}, {"code": 2, "label": "b"}, {"code": 3, "label": "c"}],
             "rubric": {"target": {"1": 0.6, "2": 0.3, "3": 0.1},
                        "drivers": [{"attribute": "sex", "option_weights": {"여자": {"2": 0.8}}}],
                        "no_group_diff": {"age_band": "근거", "edu3": "근거"}}}
        s = survey([q])
        self.assertEqual(validate(s), [])
        self.assertEqual(lint(s), [])
        ans, w, people = run(s, {"province": ["세종"]})
        a = ans["Q1"]
        for c, p in ((1, 0.6), (2, 0.3), (3, 0.1)):
            self.assertAlmostEqual(float((a == c).mean()), p, delta=0.012)
        sc, sv = people.attr("sex")
        self.assertGreater((a[sc == sv.index("여자")] == 2).mean(), (a[sc == sv.index("남자")] == 2).mean())

    def test_target_errors_and_lint(self):
        q = {"id": "Q1", "type": "likert", "text": "t", "section": "S", "scale": AGREE,
             "rubric": {"target": {"1": 0.5, "2": 0.2, "9": 0.1}}}
        errs = validate(survey([q]))
        self.assertTrue(any("없는 보기" in e for e in errs) and any("합이 1" in e for e in errs))
        q2 = {"id": "Q2", "type": "single", "text": "t", "section": "S",
              "options": [{"code": 1, "label": "a"}, {"code": 2, "label": "b"}],
              "rubric": {"target": {"1": 0.5, "2": 0.5}, "drivers": [{"attribute": "sex", "weights": {"여자": 0.3}}]}}
        w = lint(survey([q2]))
        self.assertTrue(any("option_weights" in x for x in w))
        self.assertTrue(any("집단 차이 미기재" in x for x in w))


class FactorAndGroupTargetTest(unittest.TestCase):
    def test_factor_loadings_make_correlation(self):
        mk = lambda qid, lam: {"id": qid, "type": "likert", "text": "t", "section": "S", "scale": AGREE,  # noqa: E731
                               "rubric": {"target": {"1": 0.1, "2": 0.25, "3": 0.3, "4": 0.25, "5": 0.1},
                                          "factor_loadings": {"F2": lam},
                                          "no_group_diff": {"sex": "x", "age_band": "x", "edu3": "x"}}}
        s = survey([mk("Q1", 0.6), mk("Q2", 0.6), mk("Q3", -0.5)])
        self.assertEqual(validate(s), [])
        ans, w, people = run(s, {"province": ["세종"]})
        r12 = np.corrcoef(ans["Q1"], ans["Q2"])[0, 1]
        r13 = np.corrcoef(ans["Q1"], ans["Q3"])[0, 1]
        self.assertGreater(r12, 0.25)
        self.assertLess(r12, 0.4)
        self.assertLess(r13, -0.18)
        self.assertAlmostEqual(float((ans["Q1"] == 3).mean()), 0.3, delta=0.01)

    def test_builtin_factor_spaces_are_separate(self):
        mk = lambda qid, f: {"id": qid, "type": "likert", "text": "t", "section": "S", "scale": AGREE,  # noqa: E731
                             "rubric": {"target": {"1": 0.1, "2": 0.25, "3": 0.3, "4": 0.25, "5": 0.1},
                                        "factor_loadings": {f: 0.7},
                                        "no_group_diff": {"sex": "x", "age_band": "x", "edu3": "x"}}}
        s = survey([mk("Q1", "F1"), mk("Q2", "S1"), mk("Q3", "T1"), mk("Q4", "S1")])
        self.assertEqual(validate(s), [])
        ans, w, people = run(s, {"province": ["세종"]})
        r = lambda a, b: np.corrcoef(ans[a], ans[b])[0, 1]  # noqa: E731
        self.assertLess(abs(r("Q1", "Q2")), 0.05)
        self.assertLess(abs(r("Q2", "Q3")), 0.05)
        self.assertGreater(r("Q2", "Q4"), 0.3)

    def test_retrieval_ignores_generic_scale_labels(self):
        from priors import Priors
        lab = ["전혀 그렇지 않다", "그렇지 않다", "보통이다", "그렇다", "매우 그렇다"]
        P = Priors()
        top = [it["t"] for _, it in P.search("나는 요즘 행복하다", lab, 5)]
        self.assertTrue(all("행복" in t for t in top), top)
        q = {"text": "우리 사회에서 법원을 신뢰한다", "priors_query": "기관별 신뢰 정도 - 법원"}
        self.assertIn("법원", P.search_question(q, lab, 5)[0][1]["t"])

    def test_confidence_levels(self):
        import confidence
        from priors import Priors
        it = next(i for i in Priors().items if i["src"] == "사회통합실태조사" and i["y"] == 2025 and i["t"] == "정치 관심도")
        same = {"id": "A", "type": "single", "text": it["t"], "options": [{"code": i + 1, "label": o} for i, o in enumerate(it["o"])]}
        odd = {**same, "id": "B", "text": "ZXQ-9 펌웨어 갱신 주기"}
        s = {"year": 2026, "questions": [same, odd]}
        c = confidence.assess(s)
        self.assertEqual((c["A"]["level"], c["B"]["level"]), ("same", "none"))
        self.assertEqual(confidence.assess(s, national=False)["A"]["level"], "none")
        lo, hi = confidence.interval(0.5, c["A"]["q"])
        self.assertAlmostEqual(hi - lo, 0.144, places=3)

    def test_group_targets_likert_and_single(self):
        q1 = {"id": "Q1", "type": "likert", "text": "t", "section": "S", "scale": AGREE,
              "rubric": {"target": {"1": 0.2, "2": 0.2, "3": 0.2, "4": 0.2, "5": 0.2},
                         "group_targets": {"age_band": {"20대": 0.35, "70대 이상": 0.7}},
                         "no_group_diff": {"sex": "x", "edu3": "x"}}}
        q2 = {"id": "Q2", "type": "single", "text": "t", "section": "S",
              "options": [{"code": 1, "label": "a"}, {"code": 2, "label": "b"}],
              "rubric": {"target": {"1": 0.5, "2": 0.5},
                         "group_targets": {"sex": {"남자": {"1": 0.65, "2": 0.35}}},
                         "no_group_diff": {"age_band": "x", "edu3": "x"}}}
        s = survey([q1, q2])
        self.assertEqual(validate(s), [])
        self.assertEqual(lint(s), [])
        ans, w, people = run(s, {"province": ["세종", "대전"]})
        ac, av = people.attr("age_band")
        a = ans["Q1"]
        pos = lambda m: float(((a[m] - 1) / 4).mean())  # noqa: E731
        self.assertAlmostEqual(pos(ac == av.index("20대")), 0.35, delta=0.02)
        self.assertAlmostEqual(pos(ac == av.index("70대 이상")), 0.7, delta=0.02)
        self.assertAlmostEqual(float((a == 1).mean()), 0.2, delta=0.01)
        sc, sv = people.attr("sex")
        b = ans["Q2"]
        self.assertAlmostEqual(float((b[sc == sv.index("남자")] == 1).mean()), 0.65, delta=0.02)
        self.assertAlmostEqual(float((b == 1).mean()), 0.5, delta=0.02)


class MergeTest(unittest.TestCase):
    def test_merge_averages_targets_and_drivers(self):
        import subprocess
        import tempfile
        mk = lambda t, w: survey([{"id": "Q1", "type": "likert", "text": "t", "section": "S", "scale": AGREE,  # noqa: E731
                                   "rubric": {"target": t, "drivers": [{"attribute": "sex", "weights": {"여자": w}}],
                                              "no_group_diff": {"age_band": "x", "edu3": "x"}}}])
        with tempfile.TemporaryDirectory() as d:
            a, b, o = Path(d) / "a.json", Path(d) / "b.json", Path(d) / "o.json"
            a.write_text(json.dumps(mk({"1": 0.2, "2": 0.2, "3": 0.2, "4": 0.2, "5": 0.2}, 0.4), ensure_ascii=False), encoding="utf-8")
            b.write_text(json.dumps(mk({"1": 0.4, "2": 0.3, "3": 0.1, "4": 0.1, "5": 0.1}, 0.0), ensure_ascii=False), encoding="utf-8")
            r = subprocess.run([sys.executable, str(SCRIPTS / "kosensus.py"), "merge", "--surveys", str(a), str(b), "--out", str(o)],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            q = json.loads(o.read_text(encoding="utf-8"))["questions"][0]["rubric"]
            self.assertAlmostEqual(q["target"]["1"], 0.3, places=3)
            self.assertAlmostEqual(q["drivers"][0]["weights"]["여자"], 0.2, places=6)


class PriorsTest(unittest.TestCase):
    def test_search_and_report(self):
        import priors
        P = priors.Priors()
        self.assertGreater(len(P.items), 1000)
        hits = P.search("정부를 얼마나 신뢰하십니까", ["매우 신뢰", "다소 신뢰", "별로 신뢰 안함", "전혀 신뢰 안함"], 3)
        self.assertTrue(hits)
        q = {"id": "Q1", "type": "likert", "text": "환경보호를 위해 재활용을 얼마나 자주 하십니까", "section": "S",
             "scale": {"min": 1, "max": 4, "labels": {"1": "항상", "4": "전혀"}}, "rubric": {}}
        out = priors.report(survey([q]), k=2)
        self.assertIn("[Q1]", out)
        self.assertIn("한국종합사회조사", out)


class CliTest(unittest.TestCase):
    def test_example_end_to_end(self):
        ex = ROOT / "examples"
        with tempfile.TemporaryDirectory() as d:
            cli = [sys.executable, str(SCRIPTS / "kosensus.py")]
            subprocess.run(cli + ["validate", "--survey", str(ex / "ai_service_survey.json")], check=True,
                           capture_output=True)
            subprocess.run(cli + ["run", "--survey", str(ex / "ai_service_survey.json"),
                                  "--filters", str(ex / "filters_seoul.json"), "--seed", "1",
                                  "--out", d], check=True, capture_output=True)
            out = Path(d) / "r.html"
            subprocess.run(cli + ["report", "--results", str(Path(d) / "results.json"),
                                  "--stats", "--notes", str(ex / "ai_service_notes.json"), "--out", str(out)],
                           check=True, capture_output=True)
            html = out.read_text(encoding="utf-8")
            self.assertIn("실제 응답이 아닌 가상 응답", html)
            self.assertIn("Nemotron-Personas-Korea", html)
            self.assertIn("data:text/csv;base64,", html)
            for head in ("01 / 조사 개요", "02 / 전반적인 조사결과 요약", "03 / 세부 조사 결과", "04 / 참고자료"):
                self.assertIn(head, html)
            self.assertIn("[Base: 전체 응답자, N=185,228", html)
            self.assertIn("조건에 맞는 페르소나 전원", html)
            self.assertIn("분기 해당자(문1 ①②③ 응답자)", html)


class ReasonsTest(unittest.TestCase):
    def setUp(self):
        import reasons
        self.r = reasons
        self.info = {"Q1": {1: {"label": "예", "p": 0.6, "n": 60, "traits": [("여자", 0.7, 0.5)], "related": [], "people": [0, 1]},
                            2: {"label": "아니오", "p": 0.4, "n": 40, "traits": [], "related": [], "people": [2]}}}
        self.ok = ("# 메모\nQ1|1|여자가 70%로 많고 자주 겪는 일이기 때문이다.|미리 준비하는 편이 낫다고 여긴다.|\"작년에 겪고 나서 생각이 바뀌었어요.|\"미리 해 두면 마음이 편합니다, 정말로요.\n"
                   "Q1|2|지금까지 불편을 겪은 일이 한 번도 없었다.|비용에 견줘 얻는 것이 적다고 본다.|\"저는 아직 필요를 느낀 적이 없습니다.")

    def errs(self, text):
        return " / ".join(self.r.check(self.info, self.r.parse(text)))

    def test_check(self):
        self.assertEqual(self.errs(self.ok), "")
        self.assertIn("Q1 2", self.errs(self.ok.split("\nQ1|2")[0]))            # 빠진 보기
        self.assertIn("33%", self.errs(self.ok.replace("70%", "33%")))           # 재료에 없는 숫자
        self.assertTrue(self.errs(self.ok.replace("비용에 견줘 얻는 것이 적다고 본다.", "미리 준비하는 편이 낫다고 여긴다.")))  # 되풀이

    def test_example_reason_report(self):
        ex = ROOT / "examples"
        with tempfile.TemporaryDirectory() as d:
            cli = [sys.executable, str(SCRIPTS / "kosensus.py")]
            res, out = str(Path(d) / "results.json"), Path(d) / "r.html"
            subprocess.run(cli + ["run", "--survey", str(ex / "ai_service_survey.json"), "--filters", str(ex / "filters_general.json"),
                                  "--seed", "1", "--out", d], check=True, capture_output=True)
            subprocess.run(cli + ["reasons", "--results", res, "--check", str(ex / "ai_service_reasons.txt")], check=True, capture_output=True)
            subprocess.run(cli + ["report", "--results", res, "--reasons", str(ex / "ai_service_reasons.txt"), "--out", str(out)],
                           check=True, capture_output=True)
            html = out.read_text(encoding="utf-8")
            self.assertEqual(html.count('class="rs-card"'), html.count('class="rs-why"'))   # 이유 없는 보기 없음
            for t in ("실제 사람의 답이 아닙니다", "AI가 쓴 글", "Nemotron-Personas-Korea", "02 / 문항별 결과와 이유", "딸이 깔아 줬는데"):
                self.assertIn(t, html)
            for t in ("표준편차", "신뢰구간", "교차 분석표"):
                self.assertNotIn(t, html)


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
