"""2026년 사회통합실태조사(한국행정연구원) 사전 예측 등록.

규칙(kosensus 0.4 의 '과거 회차 출발' 규칙 그대로): 2025년 값 + 최근 두 해 변화의 절반.
비교 기준(persistence): 2025년 값 그대로.
"""
import json, math, subprocess, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
KS = HERE.parents[1] / "kosensus" / "scripts" / "kosensus.py"
# 2025년 값과 그 전 해 값(발표 기사 기준, 10점 만점 평균). 2024 값이 기사에 없으면 None.
IND = [
    ("H1", "행복감(0~10)", 6.9, 6.8),
    ("H2", "삶에 대한 만족도(0~10)", 6.6, 6.5),
    ("H3", "일의 가치성(0~10)", 6.5, 6.4),
    ("H4", "걱정(0~10)", 3.8, 4.1),
    ("H5", "우울(0~10)", 3.3, 3.5),
    ("H6", "주관적 사회적 지위(0~10)", 5.8, 5.8),
]
AGE25 = {"20대": 7.1, "30대": 7.2, "40대": 7.0, "50대": 6.9, "60대": 6.7, "70대 이상": 6.7}  # 행복감, 60세 이상은 두 칸에 같은 값

def dist_for_mean(m, sd=1.9):
    """0~10 정수 척도에서 평균이 m 이 되는 이산 정규 분포(sd 고정, 평균을 이분법으로 맞춤)."""
    def mk(mu):
        p = [math.exp(-((k - mu) ** 2) / (2 * sd * sd)) for k in range(11)]
        s = sum(p); return [x / s for x in p]
    lo, hi = -5.0, 15.0
    for _ in range(60):
        mid = (lo + hi) / 2
        if sum(k * p for k, p in enumerate(mk(mid))) < m: lo = mid
        else: hi = mid
    return mk((lo + hi) / 2)

pred = {}
qs = []
for qid, label, v25, v24 in IND:
    p = round(v25 + 0.5 * (v25 - v24), 2)
    pred[qid] = {"지표": label, "2025 실측": v25, "kosensus 예측": p, "기준(2025 그대로)": v25}
    d = dist_for_mean(p)
    r = {"target": {str(k + 1): round(x, 4) for k, x in enumerate(d)},
         "basis": f"2025 {v25}, 2024 {v24}: 2025 + 변화의 절반", "no_group_diff": {"sex": "발표 자료에 성별 값 없음", "edu3": "발표 자료에 학력 값 없음"}}
    if qid == "H1":
        r["group_targets"] = {"age_band": {g: round((v + 0.5 * (v25 - v24)) / 10, 4) for g, v in AGE25.items()}}
    else:
        r["no_group_diff"]["age_band"] = "발표 자료에 연령별 값 없음(행복감만 있음)"
    qs.append({"id": qid, "type": "likert", "text": label, "section": "S1",
               "scale": {"min": 1, "max": 11, "labels": {str(k + 1): str(k) for k in range(11)}}, "rubric": r})
survey = {"title": "2026 사회통합실태조사 사전 예측", "sections": [{"id": "S1", "title": "주관적 웰빙"}], "questions": qs}
(HERE / "survey.json").write_text(json.dumps(survey, ensure_ascii=False, indent=1), encoding="utf-8")
subprocess.run([sys.executable, str(KS), "validate", "--survey", str(HERE / "survey.json")], check=True)
subprocess.run([sys.executable, str(KS), "run", "--survey", str(HERE / "survey.json"), "--seed", "1", "--out", "/tmp/prereg_run"], check=True)
sys.path.insert(0, str(KS.parent))
import kosensus as K, numpy as np
res = K.load_results("/tmp/prereg_run/results.json"); a = res["answers"]; ppl = res["people"]
ac, av = ppl.attr("age_band")
for qid in pred:
    pred[qid]["엔진 평균(100만 명)"] = round(float((a[qid] - 1).mean()), 2)
age = {}
for g in AGE25:
    m = ac == av.index(g)
    age[g] = round(float((a["H1"][m] - 1).mean()), 2)
age["60세 이상(60대·70대 이상 합산)"] = round(float((a["H1"][(ac == av.index("60대")) | (ac == av.index("70대 이상"))] - 1).mean()), 2)
out = {"등록일": "2026-12-16", "대상": "한국행정연구원 2026년 사회통합실태조사(19세 이상, 조사 2026년 하반기)",
       "예상 발표": "2027년 상반기(2025년판은 2026-04-07 발표)",
       "방법": "kosensus 0.4 과거 회차 출발 규칙: 2025년 값 + 최근 한 해 변화의 절반. 연령별 행복감은 group_targets.",
       "채점": "발표값과의 절대오차 평균을 kosensus 와 기준(2025 그대로)으로 각각 계산. 발표 자료에 있는 지표만 채점.",
       "전체 지표": pred, "연령별 행복감(kosensus)": age,
       "연령별 행복감 기준(2025 그대로)": {"19~29세": 7.1, "30대": 7.2, "40대": 7.0, "50대": 6.9, "60세 이상": 6.7}}
(HERE / "predictions.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
print(json.dumps(out, ensure_ascii=False, indent=1))
