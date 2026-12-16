"""전수 응답 엔진. 조건에 맞는 페르소나 **전원**(조건이 없으면 100만 명)의 가상 응답을 만든다.

- 응답 규칙(rubric)은 Claude 가 문항마다 쓴다. 여기서는 그 규칙을 모든 사람에게 한꺼번에 계산할 뿐(AI 호출 없음).
- numpy 로 문항 단위 벡터 계산을 해서 100만 명 × 70여 문항도 수십 초 안에 끝난다.
- 같은 (설문, 조건, 시드)면 항상 같은 결과.
- 직군 할당(quotas)은 표본을 뽑는 대신 가중치로 반영한다(할당 비율에 맞게 집단별 가중).

응답 코드: SKIP(-2) = 분기로 해당 없음, NA(-1) = 무응답.
복수응답은 고른 보기의 비트를 모은 정수(보기 순서대로 0번 비트부터).
주관식은 주제 번호(themes 순서)와 예시 번호 두 배열.
"""
from __future__ import annotations

import numpy as np

from simulate import validate

SKIP = -2
NA = -1


class PersonaArrays:
    """PersonaPool 의 열을 numpy 배열로(선택된 사람만)."""

    def __init__(self, pool, idx: np.ndarray):
        self.pool = pool
        self.idx = idx
        self.n = len(idx)
        self.codes = {}
        self.values = {}
        for col in list(pool.columns) + ["age_band"]:
            arr = np.frombuffer(pool.cols[col], dtype=np.uint16 if pool.cols[col].typecode == "H" else np.uint8)
            self.codes[col] = arr[idx].astype(np.int32)
            if col != "age":
                self.values[col] = list(pool.values[col])
        self.values["quota"] = []
        self.codes["quota"] = np.full(self.n, -1, dtype=np.int32)
        # 학력 3단계(실측 자료의 학력 구분과 같음): 중졸 이하 / 고졸 / 대졸 이상(전문대 포함)
        e3 = {"무학": 0, "초등학교": 0, "중학교": 0, "고등학교": 1}
        ev = self.values["education_level"]
        lut = np.array([e3.get(v, 2) for v in ev], dtype=np.int32)
        self.values["edu3"] = ["중졸 이하", "고졸", "대졸 이상"]
        self.codes["edu3"] = lut[self.codes["education_level"]]

    def set_quotas(self, quotas: list[dict]) -> np.ndarray:
        """할당 집단 표시와 가중치. 어느 할당에도 안 드는 사람은 가중치 0."""
        names = self.values["occupation"]
        occ = self.codes["occupation"]
        grp = self.values["occupation_group"]
        ogc = self.codes["occupation_group"]
        label = np.full(self.n, -1, dtype=np.int32)
        for qi, qt in enumerate(quotas):
            ok = np.ones(self.n, dtype=bool)
            if qt.get("occupation_group"):
                allowed = np.array([g in qt["occupation_group"] for g in grp])
                ok &= allowed[ogc]
            kws = qt.get("occupation_keywords") or []
            if kws:
                hit = np.array([any(k in nm for k in kws) for nm in names])
                ok &= hit[occ]
            label[(label == -1) & ok] = qi
        self.codes["quota"] = label
        self.values["quota"] = [qt.get("label", f"할당{i + 1}") for i, qt in enumerate(quotas)]
        w = np.zeros(self.n, dtype=np.float64)
        members = label >= 0
        m = members.sum()
        for qi, qt in enumerate(quotas):
            g = label == qi
            if g.any():
                w[g] = float(qt["share"]) / (g.sum() / m)
        return w

    def attr(self, name: str) -> tuple[np.ndarray, list]:
        return self.codes[name], self.values[name]

    def get(self, name: str, i: int):
        if name == "age":
            return int(self.codes["age"][i])
        c = int(self.codes[name][i])
        return self.values[name][c] if c >= 0 else ""

    def who(self, i: int) -> str:
        return f"{self.get('sex', i)}·{self.get('age', i)}세·{self.get('province', i)}·{self.get('occupation', i)}"


def select_np(pool, filters: dict) -> np.ndarray:
    """조건에 맞는 행 번호(numpy). PersonaPool.select 와 같은 규칙, 훨씬 빠름."""
    from personas import LIST_FILTERS
    filters = filters or {}
    errors = pool.check_filters(filters)
    if errors:
        raise ValueError("\n".join(errors))
    ok = np.ones(pool.n, dtype=bool)
    for key in LIST_FILTERS:
        vals = filters.get(key)
        if vals:
            col = np.frombuffer(pool.cols[key], dtype=np.uint16 if pool.cols[key].typecode == "H" else np.uint8)
            allowed = np.zeros(len(pool.values[key]), dtype=bool)
            for v in vals:
                allowed[pool.values[key].index(v)] = True
            ok &= allowed[col]
    age = np.frombuffer(pool.cols["age"], dtype=np.uint16)
    if filters.get("age_min") is not None:
        ok &= age >= int(filters["age_min"])
    if filters.get("age_max") is not None:
        ok &= age <= int(filters["age_max"])
    kws = [k for k in (filters.get("occupation_keywords") or []) if k]
    exc = [k for k in (filters.get("occupation_exclude") or []) if k]
    if kws or exc:
        names = pool.values["occupation"]
        allowed = np.array([(not kws or any(k in nm for k in kws)) and not (exc and any(k in nm for k in exc))
                            for nm in names])
        ok &= allowed[np.frombuffer(pool.cols["occupation"], dtype=np.uint16)]
    return np.where(ok)[0]


def _lookup(people: PersonaArrays, attr: str, table: dict) -> np.ndarray:
    """속성값 -> 가감표를 사람별 값으로."""
    codes, values = people.attr(attr)
    t = np.zeros(max(len(values), 1), dtype=np.float64)
    for i, v in enumerate(values):
        if v in table:
            t[i] = float(table[v])
    out = np.zeros(people.n)
    ok = codes >= 0
    out[ok] = t[codes[ok]]
    return out


def _attr_add(drivers, people, key="weights") -> np.ndarray:
    s = np.zeros(people.n)
    for d in drivers or []:
        s += _lookup(people, d["attribute"], d.get(key) or {})
    return s


class Answers:
    """앞 문항 응답 보관. 문항 유형에 맞게 '응답 코드 -> 가감' 을 사람별로 바꾼다."""

    def __init__(self, survey: dict):
        self.q = {q["id"]: q for q in survey["questions"]}
        self.a: dict[str, np.ndarray] = {}
        self.theme_ids: dict[str, list] = {}

    def add(self, drivers, table_key="weights", n=0) -> np.ndarray:
        s = np.zeros(n)
        for d in drivers or []:
            s += self.value_map(d["question"], d.get(table_key) or {}, n)
        return s

    def value_map(self, qid: str, table: dict, n: int) -> np.ndarray:
        ans = self.a[qid]
        q = self.q[qid]
        out = np.zeros(n)
        if q["type"] == "multi":
            codes = [str(o["code"]) for o in q["options"]]
            for k, w in table.items():
                if k in codes:
                    bit = codes.index(k)
                    out += float(w) * ((ans >= 0) & (((ans >> bit) & 1) == 1))
        elif q["type"] == "open":
            ids = self.theme_ids[qid]
            for k, w in table.items():
                if k in ids:
                    out += float(w) * (ans == ids.index(k))
        else:
            for k, w in table.items():
                try:
                    out += float(w) * (ans == int(float(k)))
                except ValueError:
                    pass
        return out

    def option_adds(self, drivers, codes: list[str], n: int) -> np.ndarray:
        """answer_drivers 의 option_weights -> (n, 보기 수) 가감."""
        out = np.zeros((n, len(codes)))
        for d in drivers or []:
            for akey, ow in (d.get("option_weights") or {}).items():
                mask = self.value_map(d["question"], {akey: 1.0}, n)
                for c, w in ow.items():
                    if c in codes:
                        out[:, codes.index(c)] += float(w) * mask
        return out

    def asked(self, q: dict, n: int) -> np.ndarray:
        cond = q.get("ask_if")
        if not cond:
            return np.ones(n, dtype=bool)
        ok = np.ones(n, dtype=bool)
        for c in (cond["all"] if "all" in cond else [cond]):
            hit = np.zeros(n)
            for v in c.get("in", []):
                hit += self.value_map(c["question"], {str(v): 1.0}, n)
            ok &= hit > 0
        return ok


def _logit(p: float) -> float:
    p = min(max(float(p), 1e-6), 1 - 1e-6)
    return float(np.log(p / (1 - p)))


def _sigmoid(x):
    return 1.0 / (1.0 + np.exp(-np.clip(x, -40, 40)))


def _gumbel(rng, shape):
    u = rng.random(shape)
    return -np.log(-np.log(np.clip(u, 1e-12, 1 - 1e-12)))


def _opt_attr_adds(drivers, people, codes) -> np.ndarray:
    out = np.zeros((people.n, len(codes)))
    for d in drivers or []:
        for val, ow in (d.get("option_weights") or {}).items():
            for c, w in ow.items():
                if c in codes:
                    out[:, codes.index(c)] += _lookup(people, d["attribute"], {val: float(w)})
    return out


def _latent_opts(latent_spec, z, codes, n) -> np.ndarray:
    out = np.zeros((n, len(codes)))
    for l in latent_spec or []:
        zz = z.get(l["factor"], np.zeros(n))
        for c, w in (l.get("option_loadings") or {}).items():
            if c in codes:
                out[:, codes.index(c)] += float(w) * zz
    return out


def _wquantile(x: np.ndarray, w: np.ndarray, qs) -> np.ndarray:
    o = np.argsort(x, kind="stable")
    cw = np.cumsum(w[o])
    cw = cw / cw[-1]
    return x[o][np.minimum(np.searchsorted(cw, qs, side="left"), len(x) - 1)]


def _target(r: dict, codes: list[str]):
    t = r.get("target")
    if not t:
        return None
    p = np.array([max(float(t.get(c, 0.0)), 0.0) for c in codes])
    return p / p.sum() if p.sum() > 0 else None


def simulate_all(survey: dict, people: PersonaArrays, seed: int, w: np.ndarray | None = None) -> dict:
    """{문항 id: 응답 배열} (+ 주관식은 '<id>__ex' 예시 번호).

    rubric.target(보기별 비율)이 있으면 전체 응답 비율을 그 값에 맞추고,
    drivers·latent 는 누가 어느 쪽으로 답하는지(집단 차이)만 정한다.
    """
    w = np.ones(people.n) if w is None else np.asarray(w, dtype=np.float64)
    errs = validate(survey)
    if errs:
        raise ValueError("설문 정의 오류:\n- " + "\n- ".join(errs))
    n = people.n
    z = {}
    for fi, f in enumerate(survey.get("latent_factors", [])):
        rng = np.random.default_rng([seed, 9001, fi])
        z[f["id"]] = rng.standard_normal(n) + _attr_add(f.get("drivers"), people)
    A = Answers(survey)
    out = {}
    for qi, q in enumerate(survey["questions"]):
        r = q["rubric"]
        t = q["type"]
        rng = np.random.default_rng([seed, qi])
        asked = A.asked(q, n)
        na = rng.random(n) < float(r.get("nonresponse_rate", 0.0))
        if t == "likert":
            sc = q["scale"]
            lo, hi = int(sc["min"]), int(sc["max"])
            x = float(r.get("mean", (lo + hi) / 2)) + _attr_add(r.get("drivers"), people) + A.add(r.get("answer_drivers"), "weights", n)
            for l in r.get("latent", []):
                x += float(l.get("loading", 0.0)) * z.get(l["factor"], 0.0)
            x += rng.standard_normal(n) * float(r.get("sd", 0.9))
            ans = np.clip(np.rint(x), lo, hi).astype(np.int64)
            tp = _target(r, [str(v) for v in range(lo, hi + 1)])
            if tp is not None:
                live = asked & ~na & (w > 0)
                if live.any():
                    cq = np.cumsum(tp)[:-1]
                    cuts = _wquantile(x[live], w[live], cq)
                    cuts[cq >= 1 - 1e-9] = np.inf  # 비율 0 인 끝 보기는 아무도 고르지 않게
                    ans = (lo + np.searchsorted(cuts, x, side="right")).astype(np.int64)
            if q.get("dk"):
                p = _sigmoid(_logit(r.get("dk_rate", 0.05)) + _attr_add(r.get("dk_drivers"), people)
                             + A.add(r.get("dk_answer_drivers"), "weights", n))
                ans[rng.random(n) < p] = int(q["dk"]["code"])
        elif t == "single":
            codes = [str(o["code"]) for o in q["options"]]
            L = np.array([float((r.get("base_logits") or {}).get(c, 0.0)) for c in codes])[None, :] \
                + _opt_attr_adds(r.get("drivers"), people, codes) \
                + A.option_adds(r.get("answer_drivers"), codes, n) \
                + _latent_opts(r.get("latent"), z, codes, n)
            tp = _target(r, codes)
            if tp is not None:
                live = asked & ~na & (w > 0)
                if live.any():
                    wl = w[live] / w[live].sum()
                    for _ in range(40):
                        Pm = np.exp(L - L.max(axis=1, keepdims=True))
                        Pm /= Pm.sum(axis=1, keepdims=True)
                        cur = (Pm[live] * wl[:, None]).sum(axis=0)
                        adj = np.log(np.clip(tp, 1e-6, 1.0) / np.clip(cur, 1e-9, 1.0))
                        L = L + adj[None, :]
                        if np.abs(cur - tp).max() < 2e-4:
                            break
            pick = np.argmax(L + _gumbel(rng, L.shape), axis=1)
            ans = np.array([int(c) for c in codes], dtype=np.int64)[pick]
        elif t == "multi":
            codes = [str(o["code"]) for o in q["options"]]
            k = len(codes)
            S = np.array([_logit(r["select_rates"].get(c, 0.1)) for c in codes])[None, :] \
                + _opt_attr_adds(r.get("drivers"), people, codes) \
                + A.option_adds(r.get("answer_drivers"), codes, n) \
                + _latent_opts(r.get("latent"), z, codes, n)
            chosen = rng.random((n, k)) < _sigmoid(S)
            noisy = S + _gumbel(rng, S.shape)
            excl = [codes.index(str(c)) for c in (r.get("exclusive") or q.get("exclusive") or []) if str(c) in codes]
            if excl:
                ex_mask = np.zeros(k, dtype=bool)
                ex_mask[excl] = True
                has_ex = (chosen & ex_mask[None, :]).any(axis=1)
                if has_ex.any():
                    sub = np.where(chosen[has_ex] & ex_mask[None, :], S[has_ex], -np.inf)
                    keep = np.argmax(sub, axis=1)
                    chosen[has_ex] = False
                    chosen[np.where(has_ex)[0], keep] = True
            min_sel = int(q.get("min_select", 1))
            short = chosen.sum(axis=1) < min_sel
            if short.any():
                rows = np.where(short)[0]
                order = np.argsort(-noisy[rows], axis=1)
                for j in range(min_sel):  # 보통 1번
                    c = order[:, j]
                    chosen[rows, c] = True
                if excl:  # 채워 넣은 것이 배타 보기면 그것만
                    for e in excl:
                        hit = rows[chosen[rows, e]]
                        if len(hit):
                            chosen[hit] = False
                            chosen[hit, e] = True
            max_sel = q.get("max_select")
            if max_sel:
                over = chosen.sum(axis=1) > int(max_sel)
                if over.any():
                    rows = np.where(over)[0]
                    sub = np.where(chosen[rows], noisy[rows], -np.inf)
                    top = np.argsort(-sub, axis=1)[:, : int(max_sel)]
                    chosen[rows] = False
                    chosen[rows[:, None], top] = True
            ans = (chosen.astype(np.int64) << np.arange(k, dtype=np.int64)[None, :]).sum(axis=1)
        elif t == "numeric":
            if r.get("dist") == "lognormal":
                v = np.full(n, float(r["center"]))
                for d in r.get("drivers", []):
                    f = _lookup(people, d["attribute"], d.get("factors") or {})
                    v *= np.where(f > 0, f, 1.0)
                v *= np.exp(rng.standard_normal(n) * float(r.get("spread", 0.4)))
            else:
                v = float(r["center"]) + _attr_add(r.get("drivers"), people, "shifts") \
                    + A.add(r.get("answer_drivers"), "shifts", n)
                for l in r.get("latent", []):
                    v += float(l.get("loading", 0.0)) * z.get(l["factor"], 0.0)
                v += rng.standard_normal(n) * float(r.get("spread", 1.0))
            if "min" in r:
                v = np.maximum(v, float(r["min"]))
            if "max" in r:
                v = np.minimum(v, float(r["max"]))
            step = float(r.get("round", 1))
            ans = np.round(v / step) * step  # float 배열
        elif t == "open":
            themes = r["themes"]
            A.theme_ids[q["id"]] = [th["id"] for th in themes]
            resp = rng.random(n) < _sigmoid(_logit(r.get("response_rate", 0.3)) + _attr_add(r.get("rate_drivers"), people))
            L = np.zeros((n, len(themes)))
            for j, th in enumerate(themes):
                L[:, j] = np.log(max(float(th.get("weight", 1.0)), 1e-6)) + _attr_add(th.get("drivers"), people) \
                    + A.add(th.get("answer_drivers"), "weights", n)
            pick = np.argmax(L + _gumbel(rng, L.shape), axis=1).astype(np.int64)
            nex = np.array([max(len(th.get("examples") or [1]), 1) for th in themes])
            ex = np.floor(rng.random(n) * nex[pick]).astype(np.int64)
            ans = np.where(resp, pick, NA)
            ex = np.where(resp, ex, NA)
            ex[~asked] = SKIP
            out[q["id"] + "__ex"] = ex
        else:
            raise ValueError(t)
        if t != "open":
            if t == "numeric":
                ans = ans.astype(np.float64)
                ans[na] = np.nan
                ans[~asked] = np.inf  # 해당 없음 표시
            else:
                ans = ans.astype(np.int64)
                ans[na] = NA
        if t != "numeric":
            ans[~asked] = SKIP
        A.a[q["id"]] = ans if t != "numeric" else np.where(np.isfinite(ans), ans, -1).astype(np.int64)
        out[q["id"]] = ans
    return out
