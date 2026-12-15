"""설문 정의(survey.json) 검사. 응답 계산은 engine.py(전수, numpy)가 한다.

응답 규칙은 Claude 가 문항마다 써 넣는다(references/rubric_guide.md).
"""
from __future__ import annotations


QUESTION_TYPES = {"likert", "single", "multi", "numeric", "open"}
PERSONA_ATTRS = {"sex", "age_band", "province", "region_group", "occupation_group",
                 "education_level", "marital_status", "family_group", "occupation", "quota"}


def _codes(q: dict) -> list[str]:
    return [str(o["code"]) for o in q.get("options", [])]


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
        for l in r.get("latent", []):
            if l.get("factor") not in factors:
                errs.append(f"{where} latent factor '{l.get('factor')}' 이 latent_factors 에 없음")
        if t == "likert":
            sc = q.get("scale") or {}
            if not ("min" in sc and "max" in sc):
                errs.append(f"{where} scale.min/max 필요")
            if "mean" not in r:
                errs.append(f"{where} rubric.mean 필요")
        elif t in ("single", "multi"):
            codes = _codes(q)
            if len(codes) < 2:
                errs.append(f"{where} options 가 2개 이상 필요")
            key = "base_logits" if t == "single" else "select_rates"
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
