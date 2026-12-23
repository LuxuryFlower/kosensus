"""기준 연도별 인구 가중치. 페르소나 100만 명은 그대로 두고 한 사람을 몇 명으로 셀지만 바꾼다.

성×연령대(20세 이상)·시도는 그 해 인구 비율에 맞추고, 학력·취업 여부·직업 구성은 2024 대비 변화만 옮긴다(레이킹).
19세는 같은 성별 20대의 평균 가중치를 쓴다. 2024 는 페르소나 원본이라 모두 1. 새 연도는 data/population.json 에 더하면 선택지에 나온다.
"""
from __future__ import annotations

import json
import re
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


EDU5 = {"무학": 0, "초등학교": 0, "중학교": 1, "고등학교": 2, "2~3년제 전문대학": 3}
_G = {"은퇴/고령 비경제활동": 0, "전업주부/가사 비경제활동": 0, "학생/취업준비": 0, "기타 비경제활동": 0,
      "IT/데이터/정보통신": 1, "교육/문화/예술": 1, "마케팅/광고/전문서비스": 1, "법률/세무/부동산/금융전문": 1, "의료/보건": 1,
      "언론/콘텐츠/출판/미디어": 1, "전문기술/연구/엔지니어": 1, "자영업/사업자/임원": 1, "사무/행정/회계/기획": 2,
      "공공/군/소방/경찰": 3, "미용/숙박/레저서비스": 3, "복지/돌봄/가사서비스": 3, "조리/식품/가공": 3, "판매/영업/상담/서비스": 3,
      "건설/설비/전기/용접": 4, "생산/기계/제조/기능": 4, "운전/운송/물류": 4, "농림어업": 4, "경비/청소/환경노무": 5}
_JOB_RE = [  # 표준직업분류 대분류에 맞춘 이름 규칙(위에서부터)
    (r"^무직$|현재 구직중", 0),
    (r"단순|청소원|미화원|수거원|건물 경비원|아파트 경비원|가사 도우미|육아 도우미|택배원|배달원|집배원|포장원|선별원|주방 보조원|준비원|"
     r"주차 (관리|안내)원|검침원|점검원|매장 정리원|검표원|감시원|건물 관리원", 5),
    (r"사무원|비서|사무 보조원|전화 상담원|방문 고객 상담원|입력원|데스크 안내원", 2),
    (r"상점 경영자|상점 일선|판매원|영업원|모집인|설계사|경비원|경호|조리사|간병인|돌봄|요양 보호사", 3),
    (r"보육교사|사회복지사|상담 전문가|관리자|기술자|연구원|전문가", 1),
    (r"조작원|운전원|기관사|수리원|정비원|설치원|조립원|배관공|용접", 4)]


def job_codes(pool) -> np.ndarray:
    """페르소나 직업명 -> 6 분류(비취업, 관리·전문, 사무, 서비스·판매, 기능·장치조작, 단순노무)."""
    names = pool.values["occupation"]
    lut = np.array([next((c for r, c in _JOB_RE if re.search(r, n)), -1) for n in names])
    out = lut[_col(pool, "occupation")]
    grp = np.array([_G[g] for g in pool.values["occupation_group"]])[_col(pool, "occupation_group")]
    return np.where(out >= 0, out, grp)


def _change_margins(pool, year: int, age_share: np.ndarray, adult: np.ndarray) -> list:
    """2024 대비 변화만 옮기는 목표들 -> [(칸 번호, 목표 비율, 대상 마스크)].

    학력: 연령대 안의 학력 비율 × 사회조사 변화율. 취업: 연령대별 취업률 + 공식 고용률 변화(%p).
    직업: 취업자 안의 직업 비율 × 사회조사 변화율.
    """
    ch, em = _D.get("change"), _D.get("employment")
    if not ch or not em:
        return []
    band = _col(pool, "age_band").astype(int)
    job = job_codes(pool)
    work = adult & (job > 0)

    def scaled(x, k, b, share, key, mask):
        g = b * k + x
        cur = np.bincount(g[mask], minlength=len(share) * k).reshape(-1, k).astype(float)
        cur /= cur.sum(1, keepdims=True)
        t = cur * np.clip(np.array(ch[key][str(year)]) / np.array(ch[key]["2024"]), 0.75, 1.33)
        return g, (t / t.sum(1, keepdims=True) * share[:, None]).ravel(), mask
    edu = np.array([EDU5.get(v, 4) for v in pool.values["education_level"]])[_col(pool, "education_level")]
    out = [scaled(edu, 5, band, age_share, "edu", adult)]
    b5 = np.minimum(band, 4)
    s5 = np.append(age_share[:4], age_share[4:].sum())
    n5 = np.bincount(b5[adult], minlength=5)
    rate = np.bincount(b5[work], minlength=5) / n5 + (np.array(em[str(year)]) - np.array(em["2024"])) / 100
    out.append((b5 * 2 + (job > 0), np.column_stack([(1 - rate) * s5, rate * s5]).ravel(), adult))
    emp3 = np.bincount([0, 0, 1, 1, 2], weights=rate * s5)
    out.append(scaled(np.maximum(job - 1, 0), 5, band // 2, emp3 / emp3.sum(), "job", work))
    return out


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
        margins = [(g, t, adult) for g, t in margins] + _change_margins(pool, year, margins[0][1].reshape(len(sexes), -1).sum(0), adult)
        for _ in range(60):
            worst = 0.0
            for g, t, m in margins:
                cur = np.bincount(g[m], weights=w[m], minlength=len(t))
                f = np.divide(t, cur / cur.sum(), out=np.ones(len(t)), where=cur > 0)
                worst = max(worst, float(np.abs(f - 1).max()))
                w[m] *= f[g[m]]
            if worst < 1e-7:
                break
        young = _col(pool, "age") < 20  # 19세: 같은 성별 20대의 평균 가중치
        sx, bd = _col(pool, "sex"), _col(pool, "age_band")
        for k in range(len(sexes)):
            w[young & (sx == k)] = w[adult & (sx == k) & (bd == 0)].mean()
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
