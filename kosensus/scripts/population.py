"""기준 연도별 인구 가중치. 페르소나 100만 명은 그대로 두고 한 사람을 몇 명으로 셀지만 바꾼다.

성×연령대(20세 이상)와, 자료가 있으면 시도 비율까지 그 해 인구에 맞춘다(레이킹). 19세는 20대와 같은 가중치.
2024 는 페르소나 원본이라 모두 1. 새 연도는 data/population.json 에 더하면 선택지에 나온다.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

_D = json.loads((Path(__file__).resolve().parents[1] / "data" / "population.json").read_text(encoding="utf-8"))
YEARS = sorted(int(y) for y in _D["years"])
LATEST = YEARS[-1]
_CACHE: dict = {}


def info(year: int) -> dict:
    return _D["years"][str(year)]


def base_year(filters: dict | None) -> int:
    return int((filters or {}).get("base_year") or LATEST)


def _col(pool, key):
    c = pool.cols[key]
    return np.frombuffer(c, dtype=np.uint16 if c.typecode == "H" else np.uint8)


def pool_weights(pool, year: int) -> np.ndarray:
    """페르소나 전원의 가중치(평균 1)."""
    year = min(max(int(year), YEARS[0]), LATEST)
    key = (id(pool), year)
    if key in _CACHE:
        return _CACHE[key]
    w = np.ones(pool.n)
    d = info(year)
    if d.get("sex_age"):
        sexes, ages = pool.values["sex"], pool.values["age_band"]
        cell = _col(pool, "sex").astype(int) * len(ages) + _col(pool, "age_band")
        want = np.array([d["sex_age"][s][_D["ages"].index(a)] for s in sexes for a in ages], float)
        margins = [(cell, want / want.sum())]
        if d.get("province"):
            names = list(d["province"])
            lut = np.array([names.index("전남광주" if v in ("전남", "광주") else v) for v in pool.values["province"]])
            want = np.array([d["province"][k] for k in names], float)
            margins.append((lut[_col(pool, "province")], want / want.sum()))
        adult = _col(pool, "age") >= 20
        for _ in range(50 if len(margins) > 1 else 1):
            worst = 0.0
            for g, t in margins:
                cur = np.bincount(g[adult], weights=w[adult], minlength=len(t))
                f = t / (cur / cur.sum())
                worst = max(worst, float(np.abs(f - 1).max()))
                w *= f[g]
            if worst < 1e-7:
                break
        w /= w.mean()
    _CACHE[key] = w
    return w


def respondent_weights(people, year: int, quotas: list | None = None) -> np.ndarray:
    """응답자 가중치. 직군 할당이 있으면 할당 비율을 지키면서 그 안에서만 인구 가중치를 쓴다."""
    pw = pool_weights(people.pool, year)[people.idx]
    if not quotas:
        return pw
    w = people.set_quotas(quotas)
    lab = people.codes["quota"]
    out = np.zeros(people.n)
    for qi in range(len(quotas)):
        g = lab == qi
        if g.any():
            out[g] = pw[g] * (w[g].sum() / pw[g].sum())
    return out


def fit_weights(survey: dict, people, year: int, quotas: list | None = None) -> dict:
    """문항별 규칙을 맞출 때 쓸 가중치. rubric.target_year(그 비율이 나온 조사 연도)가 기준 연도보다 앞이면
    그 해 인구에서 비율을 맞추고, 집계만 기준 연도 인구로 한다. 그래야 인구 변화가 결과에 나타난다."""
    out = {}
    for q in survey["questions"]:
        ty = (q.get("rubric") or {}).get("target_year")
        if ty:
            y = min(max(int(ty), YEARS[0]), year)
            if y != year:
                out[q["id"]] = respondent_weights(people, y, quotas)
    return out
