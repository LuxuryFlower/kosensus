"""설문 정의(survey.json) 검사. 응답 계산은 engine.py(전수, numpy)가 한다.

응답 규칙은 Claude 가 문항마다 써 넣는다(references/rubric_guide.md).
"""
from __future__ import annotations

import re


QUESTION_TYPES = {"likert", "single", "multi", "numeric", "open"}
PERSONA_ATTRS = {"sex", "age_band", "province", "region_group", "occupation_group",
                 "education_level", "edu3", "marital_status", "family_group", "occupation", "quota"}


def _codes(q: dict) -> list[str]:
    return [str(o["code"]) for o in q.get("options", [])]


def _check_target(where: str, t, codes: list[str]) -> list[str]:
    if not isinstance(t, dict):
        return [f"{where} rubric.target 은 {{보기 번호: 비율}}"]
    errs = []
    bad = [c for c in t if c not in codes]
    if bad:
        errs.append(f"{where} rubric.target 에 없는 보기 번호: {bad}")
    try:
        tot = sum(float(v) for v in t.values())
        if abs(tot - 1.0) > 0.02:
            errs.append(f"{where} rubric.target 합이 1 이 아님({tot:.3f})")
    except (TypeError, ValueError):
        errs.append(f"{where} rubric.target 값은 숫자")
    return errs


GROUP_ATTRS = ("sex", "age_band", "edu3")


def lint(survey: dict) -> list[str]:
    """오류는 아니지만 정확도를 떨어뜨리는 것. validate 가 함께 보여 준다.

    성별·연령 차이를 아예 적지 않으면 집단 비교가 0 이 된다(실측과 비교했을 때 방향 오답의 주원인).
    차이가 없다고 판단했으면 rubric.no_group_diff = {"sex": "근거"} 처럼 근거를 적는다.
    """
    out = []
    for q in survey.get("questions") or []:
        if q.get("type") not in ("likert", "single"):
            continue
        r = q.get("rubric") or {}
        if q.get("type") == "single":
            bad = [d.get("attribute") for d in r.get("drivers", []) if "weights" in d and "option_weights" not in d]
            if bad:
                out.append(f"[{q.get('id')}] single 문항의 drivers 는 option_weights 로 써야 효과가 있음(weights 는 무시됨): {', '.join(map(str, bad))}")
            r = dict(r, drivers=[d for d in r.get("drivers", []) if "option_weights" in d])
        have = {d.get("attribute") for d in r.get("drivers", [])}
        nd = r.get("no_group_diff") or {}
        if "education_level" in have:
            have.add("edu3")
        have |= set((r.get("group_targets") or {}).keys())
        miss = [a for a in GROUP_ATTRS if a not in have and a not in nd]
        if miss:
            out.append(f"[{q.get('id')}] 집단 차이 미기재: {', '.join(miss)} (drivers 를 쓰거나 no_group_diff 에 근거)")
    return out


# ---------------- 검사 ----------------
def validate(survey: dict) -> list[str]:
    errs = []
    qs = survey.get("questions") or []
    if not qs:
        return ["questions 가 비어 있음"]
    ids = [q.get("id") for q in qs]
    if len(set(ids)) != len(ids):
        errs.append("문항 id 가 겹침")
    seen = set()
    factors = {f["id"] for f in survey.get("latent_factors", [])}
    sections = {s["id"] for s in survey.get("sections", [])}
    for q in qs:
        qid = q.get("id")
        t = q.get("type")
        where = f"[{qid}]"
        if t not in QUESTION_TYPES:
            errs.append(f"{where} type 은 {sorted(QUESTION_TYPES)} 중 하나")
            continue
        if sections and q.get("section") not in sections:
            errs.append(f"{where} section '{q.get('section')}' 이 sections 에 없음")
        r = q.get("rubric")
        if not isinstance(r, dict):
            errs.append(f"{where} rubric 없음")
            seen.add(qid)
            continue
        ty = r.get("target_year")
        if ty is not None and not (isinstance(ty, int) and 1990 <= ty <= 2100):
            errs.append(f"{where} rubric.target_year 는 연도(정수)")
        cond = q.get("ask_if")
        for c in (cond.get("all") if cond and "all" in cond else [cond] if cond else []):
            if c.get("question") not in seen:
                errs.append(f"{where} ask_if 가 앞에 없는 문항({c.get('question')})을 가리킴")
        for d in r.get("answer_drivers", []):
            if d.get("question") not in seen:
                errs.append(f"{where} answer_drivers 가 앞에 없는 문항({d.get('question')})을 가리킴")
        for d in r.get("drivers", []):
            if d.get("attribute") not in PERSONA_ATTRS:
                errs.append(f"{where} drivers 속성 '{d.get('attribute')}' 은 쓸 수 없음 ({sorted(PERSONA_ATTRS)})")
        fl = r.get("factor_loadings") or {}
        for k, v in fl.items():
            if k not in factors and not re.fullmatch(r"[FST][1-8]", str(k)):
                errs.append(f"{where} factor_loadings 의 '{k}' 는 latent_factors 에도 없고 F1~F8·S1~S8·T1~T8 도 아님")
            try:
                if abs(float(v)) > 0.95:
                    errs.append(f"{where} factor_loadings 값은 -0.95~0.95 (상관 단위)")
            except (TypeError, ValueError):
                errs.append(f"{where} factor_loadings 값은 숫자")
        if fl and q.get("type") != "likert":
            errs.append(f"{where} factor_loadings 는 likert 문항에만 쓴다")
        if fl and sum(float(v) ** 2 for v in fl.values() if isinstance(v, (int, float))) > 0.95:
            errs.append(f"{where} factor_loadings 제곱합이 0.95 를 넘음")
        for attr, groups in (r.get("group_targets") or {}).items():
            if attr not in PERSONA_ATTRS:
                errs.append(f"{where} group_targets 속성 '{attr}' 은 쓸 수 없음")
                continue
            for g, tv in (groups or {}).items():
                if q.get("type") == "likert" and not isinstance(tv, (int, float, dict)):
                    errs.append(f"{where} group_targets[{attr}][{g}] 는 평균 위치(0~1 숫자) 또는 보기별 비율")
                elif isinstance(tv, (int, float)) and not 0 <= float(tv) <= 1:
                    errs.append(f"{where} group_targets[{attr}][{g}] 평균 위치는 0~1")
                elif q.get("type") == "single" and not isinstance(tv, dict):
                    errs.append(f"{where} group_targets[{attr}][{g}] 는 보기별 비율 {{번호: 비율}}")
        for l in r.get("latent", []):
            if l.get("factor") not in factors:
                errs.append(f"{where} latent factor '{l.get('factor')}' 이 latent_factors 에 없음")
        if t == "likert":
            sc = q.get("scale") or {}
            if not ("min" in sc and "max" in sc):
                errs.append(f"{where} scale.min/max 필요")
            if "mean" not in r and not r.get("target"):
                errs.append(f"{where} rubric.mean 또는 rubric.target 필요")
            if r.get("target") and sc:
                errs += _check_target(where, r["target"], [str(v) for v in range(int(sc["min"]), int(sc["max"]) + 1)])
        elif t in ("single", "multi"):
            codes = _codes(q)
            if len(codes) < 2:
                errs.append(f"{where} options 가 2개 이상 필요")
            key = "base_logits" if t == "single" else "select_rates"
            if t == "single" and r.get("target"):
                errs += _check_target(where, r["target"], codes)
                key = "target"
            got = r.get(key) or {}
            miss = [c for c in codes if c not in got]
            extra = [c for c in got if c not in codes]
            if miss:
                errs.append(f"{where} rubric.{key} 에 빠진 보기: {miss}")
            if extra:
                errs.append(f"{where} rubric.{key} 에 없는 보기 번호: {extra}")
            for d in r.get("drivers", []):
                for _, ow in (d.get("option_weights") or {}).items():
                    bad = [c for c in ow if c not in codes]
                    if bad:
                        errs.append(f"{where} drivers 에 없는 보기 번호: {bad}")
        elif t == "numeric":
            if "center" not in r:
                errs.append(f"{where} rubric.center 필요")
        elif t == "open":
            if not r.get("themes"):
                errs.append(f"{where} rubric.themes 필요")
        seen.add(qid)
    return errs
