"""문항별 예상 오차(90% 범위). 실측 자료가 얼마나 가까운지로 폭을 정한다.

폭 = q * sqrt(p(1-p)). q 는 실제 조사끼리의 차이(같은 질문)와 블라인드 시험의 오차(비슷한 질문)에서 구한 90% 분위값.
전국 성인 전체 비율에만 해당한다. 집단별 값·조건을 좁힌 응답자·중복 응답·숫자·주관식은 검증하지 않았다.
"""
from __future__ import annotations

import datetime as dt
import math

from priors import Priors, _norm, _order_note, cosine

Q_SAME = [(1, 0.144), (2, 0.156), (5, 0.210), (12, 0.284)]  # 실측과의 연도 차 -> q (2024년까지의 회차 쌍)
Q_SIMILAR = 0.30
MIN_SIM, SAME_SIM = 0.30, 0.90  # 질문 글자만의 유사도(보기 제외)
NATIONAL = 1_000_000
LABEL = {"same": "근거 강함", "similar": "근거 보통", "none": "판단 보류"}


def _opts(q):
    if q["type"] == "likert":
        sc = q["scale"]
        return [sc.get("labels", {}).get(str(i), str(i)) for i in range(int(sc["min"]), int(sc["max"]) + 1)]
    return [o["label"] for o in q.get("options", [])]


def assess(survey: dict, national: bool = True, priors: Priors | None = None) -> dict:
    """문항 id -> {level, q, why}"""
    year = int(survey.get("year") or dt.date.today().year)
    P = priors or Priors(max_year=year)
    out = {}
    for q in survey["questions"]:
        if q["type"] not in ("likert", "single") or q.get("ask_if"):
            out[q["id"]] = {"level": "none", "q": None, "why": "이 유형(중복·숫자·주관식·분기 문항)은 실제 조사와 대조한 적이 없음"}
            continue
        if not national:
            out[q["id"]] = {"level": "none", "q": None, "why": "전국 성인 전체가 아닌 조건은 실제 조사와 대조한 적이 없음"}
            continue
        opts, tv = _opts(q), P.text_vec(q.get("text", ""))
        hits = [(cosine(tv, P.text_vec(it["t"])), it) for _, it in P.search(q.get("text", ""), opts, 60)]
        same = [it for s, it in hits if (s >= SAME_SIM or _norm(it["t"]) == _norm(q["text"])) and it["y"] <= year
                and len(it["o"]) == len(opts) and _order_note(opts, it["o"]).startswith(("이 문항과 같음", "이 문항과 반대"))]
        if same:
            it = max(same, key=lambda i: i["y"])
            qq = next((v for g, v in Q_SAME if year - it["y"] <= g), None)
            if qq:
                out[q["id"]] = {"level": "same", "q": qq, "why": f"같은 질문의 {it['src']} {it['y']}년 실측이 있음"}
                continue
        if q.get("priors_query"):  # 검색어로 찾은 것은 '비슷한 질문'까지만 인정한다
            pv = P.text_vec(q["priors_query"])
            hits += [(cosine(pv, P.text_vec(it["t"])), it) for _, it in P.search(q["priors_query"], opts, 60)]
        s, it = max(hits, key=lambda x: x[0]) if hits else (0, None)
        if s >= MIN_SIM:
            out[q["id"]] = {"level": "similar", "q": Q_SIMILAR, "why": f"비슷한 질문만 있음: {it['src']} {it['y']}년 “{it['t'][:40]}”"}
        else:
            out[q["id"]] = {"level": "none", "q": None, "why": "비슷한 질문의 실측이 없음"}
    return out


def interval(p: float, q: float) -> tuple[float, float]:
    h = q * math.sqrt(max(p * (1 - p), 0.0196))
    return max(0.0, p - h), min(1.0, p + h)
