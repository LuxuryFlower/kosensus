"""설문 정의(survey.json)의 응답 규칙(rubric)으로 표본 페르소나의 가상 응답을 만든다.

LLM 을 부르지 않는다. 같은 (설문, 조건, 표본 수, 시드)면 항상 같은 결과가 나온다.
응답 규칙은 Claude 가 문항마다 써 넣는다(references/rubric_guide.md).
"""
from __future__ import annotations

import math
import random

SKIP = "__skip__"          # 분기로 해당 없음
QUESTION_TYPES = {"likert", "single", "multi", "numeric", "open"}
PERSONA_ATTRS = {"sex", "age_band", "province", "region_group", "occupation_group",
                 "education_level", "marital_status", "family_group", "occupation", "quota"}


def _sigmoid(x: float) -> float:
    if x < -40:
        return 0.0
    if x > 40:
        return 1.0
    return 1.0 / (1.0 + math.exp(-x))


def _logit(p: float) -> float:
    p = min(max(p, 1e-6), 1 - 1e-6)
    return math.log(p / (1 - p))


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


# ---------------- 계산 도우미 ----------------
def _attr_add(drivers: list, person: dict, key: str = "weights") -> float:
    s = 0.0
    for d in drivers or []:
        s += float((d.get(key) or {}).get(person.get(d.get("attribute")), 0.0))
    return s


def _answer_keys(ans) -> list[str]:
    if ans is None or ans == SKIP:
        return []
    if isinstance(ans, list):
        return [str(a) for a in ans]
    if isinstance(ans, dict):
        return [str(ans.get("theme"))]
    return [str(ans)]


def _answer_add(drivers: list, answers: dict, key: str = "weights") -> float:
    s = 0.0
    for d in drivers or []:
        for k in _answer_keys(answers.get(d.get("question"))):
            s += float((d.get(key) or {}).get(k, 0.0))
    return s


def _option_adds(r: dict, person: dict, answers: dict, latent: dict, codes: list[str]) -> dict:
    add = {c: 0.0 for c in codes}
    for d in r.get("drivers", []):
        ow = (d.get("option_weights") or {}).get(person.get(d.get("attribute")), {})
        for c, w in ow.items():
            if c in add:
                add[c] += float(w)
    for d in r.get("answer_drivers", []):
        for k in _answer_keys(answers.get(d.get("question"))):
            for c, w in ((d.get("option_weights") or {}).get(k, {})).items():
                if c in add:
                    add[c] += float(w)
    for l in r.get("latent", []):
        z = latent.get(l.get("factor"), 0.0)
        for c, w in (l.get("option_loadings") or {}).items():
            if c in add:
                add[c] += float(w) * z
    return add


def _gumbel(rng: random.Random) -> float:
    u = rng.random()
    while u <= 0.0:
        u = rng.random()
    return -math.log(-math.log(u))


def _asked(q: dict, answers: dict) -> bool:
    cond = q.get("ask_if")
    if not cond:
        return True
    conds = cond["all"] if "all" in cond else [cond]
    for c in conds:
        keys = _answer_keys(answers.get(c["question"]))
        want = {str(v) for v in c.get("in", [])}
        if not keys or not (set(keys) & want):
            return False
    return True


# ---------------- 문항 유형별 응답 ----------------
def _likert(q, r, person, answers, latent, rng):
    sc = q["scale"]
    lo, hi = int(sc["min"]), int(sc["max"])
    dk = q.get("dk")
    if dk:
        p = _sigmoid(_logit(float(r.get("dk_rate", 0.05)))
                     + _attr_add(r.get("dk_drivers"), person)
                     + _answer_add(r.get("dk_answer_drivers"), answers))
        if rng.random() < p:
            return int(dk["code"])
    x = float(r["mean"])
    x += _attr_add(r.get("drivers"), person)
    x += _answer_add(r.get("answer_drivers"), answers)
    for l in r.get("latent", []):
        x += float(l.get("loading", 0.0)) * latent.get(l.get("factor"), 0.0)
    x += rng.gauss(0.0, float(r.get("sd", 0.9)))
    return int(min(max(round(x), lo), hi))


def _single(q, r, person, answers, latent, rng):
    codes = _codes(q)
    add = _option_adds(r, person, answers, latent, codes)
    best, best_v = codes[0], -1e18
    for c in codes:
        v = float(r["base_logits"].get(c, 0.0)) + add[c] + _gumbel(rng)
        if v > best_v:
            best, best_v = c, v
    return int(best)


def _multi(q, r, person, answers, latent, rng):
    codes = _codes(q)
    add = _option_adds(r, person, answers, latent, codes)
    score = {c: _logit(float(r["select_rates"].get(c, 0.1))) + add[c] for c in codes}
    chosen = [c for c in codes if rng.random() < _sigmoid(score[c])]
    exclusive = [str(c) for c in (r.get("exclusive") or q.get("exclusive") or [])]
    ex_hit = [c for c in chosen if c in exclusive]
    if ex_hit:
        chosen = [max(ex_hit, key=lambda c: score[c])]
    min_sel = int(q.get("min_select", 1))
    if len(chosen) < min_sel:
        noisy = sorted(codes, key=lambda c: -(score[c] + _gumbel(rng)))
        for c in noisy:
            if c not in chosen and not (chosen and c in exclusive):
                chosen.append(c)
                if c in exclusive or len(chosen) >= min_sel:
                    break
    max_sel = q.get("max_select")
    if max_sel and len(chosen) > int(max_sel):
        chosen = sorted(chosen, key=lambda c: -(score[c] + _gumbel(rng)))[: int(max_sel)]
    return sorted(int(c) for c in chosen)


def _numeric(q, r, person, answers, latent, rng):
    dist = r.get("dist", "normal")
    if dist == "lognormal":
        v = float(r["center"])
        for d in r.get("drivers", []):
            f = (d.get("factors") or {}).get(person.get(d.get("attribute")))
            if f:
                v *= float(f)
        v *= math.exp(rng.gauss(0.0, float(r.get("spread", 0.4))))
    else:
        v = float(r["center"]) + _attr_add(r.get("drivers"), person, "shifts")
        v += _answer_add(r.get("answer_drivers"), answers, "shifts")
        for l in r.get("latent", []):
            v += float(l.get("loading", 0.0)) * latent.get(l.get("factor"), 0.0)
        v += rng.gauss(0.0, float(r.get("spread", 1.0)))
    if "min" in r:
        v = max(v, float(r["min"]))
    if "max" in r:
        v = min(v, float(r["max"]))
    step = float(r.get("round", 1))
    v = round(v / step) * step
    return int(v) if step >= 1 else round(v, 4)


def _open(q, r, person, answers, latent, rng):
    rate = _sigmoid(_logit(float(r.get("response_rate", 0.3)))
                    + _attr_add(r.get("rate_drivers"), person))
    if rng.random() >= rate:
        return None
    themes = r["themes"]
    best, best_v = None, -1e18
    for t in themes:
        v = math.log(max(float(t.get("weight", 1.0)), 1e-6))
        v += _attr_add(t.get("drivers"), person)
        v += _answer_add(t.get("answer_drivers"), answers)
        v += _gumbel(rng)
        if v > best_v:
            best, best_v = t, v
    ex = best.get("examples") or [best.get("label", "")]
    return {"theme": best["id"], "text": ex[rng.randrange(len(ex))]}


HANDLERS = {"likert": _likert, "single": _single, "multi": _multi,
            "numeric": _numeric, "open": _open}


def simulate(survey: dict, people: list[dict], seed: int) -> list[dict]:
    errs = validate(survey)
    if errs:
        raise ValueError("설문 정의 오류:\n- " + "\n- ".join(errs))
    factors = survey.get("latent_factors", [])
    out = []
    for person in people:
        pid = person["pid"]
        latent = {}
        for f in factors:
            g = random.Random(f"{seed}|{pid}|latent|{f['id']}").gauss(0.0, 1.0)
            latent[f["id"]] = g + _attr_add(f.get("drivers"), person)
        answers: dict = {}
        for q in survey["questions"]:
            if not _asked(q, answers):
                answers[q["id"]] = SKIP
                continue
            r = q["rubric"]
            rng = random.Random(f"{seed}|{pid}|{q['id']}")
            if rng.random() < float(r.get("nonresponse_rate", 0.0)):
                answers[q["id"]] = None
                continue
            answers[q["id"]] = HANDLERS[q["type"]](q, r, person, answers, latent, rng)
        out.append({"person": person, "answers": answers})
    return out
