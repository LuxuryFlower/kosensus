"""전수 응답(numpy 배열)의 가중 집계. 보고서·stats 명령이 같이 쓴다.

가중치 w: 일반은 모두 1, 직군 할당이 있으면 할당 비율에 맞춘 가중치.
'n'(인원)은 실제 페르소나 수, 비율·평균은 가중치로 계산한다.
"""
from __future__ import annotations

import math
from collections import OrderedDict

import numpy as np

from engine import NA, SKIP

Z95 = 1.96


def _wmean_ci(x: np.ndarray, w: np.ndarray):
    if len(x) == 0 or w.sum() <= 0:
        return None, None, None
    m = float(np.average(x, weights=w))
    var = float(np.average((x - m) ** 2, weights=w))
    neff = w.sum() ** 2 / (w ** 2).sum()
    moe = Z95 * math.sqrt(var / neff) if neff > 1 else 0.0
    return m, math.sqrt(var), moe


def _wquantile(x: np.ndarray, w: np.ndarray, q: float):
    o = np.argsort(x)
    cw = np.cumsum(w[o])
    return float(x[o][np.searchsorted(cw, q * cw[-1])]) if len(x) else None


def stat_question(q: dict, ans: dict, w: np.ndarray, mask: np.ndarray | None = None,
                  people=None, rng_examples: int = 3) -> dict:
    a = ans[q["id"]]
    if mask is not None:
        a, w = a[mask], w[mask]
    t = q["type"]
    if t == "numeric":
        asked = ~np.isinf(a)
        answered = asked & ~np.isnan(a)
    else:
        asked = a != SKIP
        answered = asked & (a != NA)
    st = {"id": q["id"], "type": t, "asked": int(asked.sum()), "answered": int(answered.sum()),
          "asked_share": float(w[asked].sum() / w.sum()) if w.sum() else 0.0,
          "nonresponse": int(asked.sum() - answered.sum())}
    aw = w[answered]
    av = a[answered]
    W = float(aw.sum())
    if t == "likert":
        sc = q["scale"]
        lo, hi = int(sc["min"]), int(sc["max"])
        dk_code = int(q["dk"]["code"]) if q.get("dk") else None
        is_dk = (av == dk_code) if dk_code is not None else np.zeros(len(av), dtype=bool)
        sv, sw = av[~is_dk], aw[~is_dk]
        dist = OrderedDict((p, float(sw[sv == p].sum())) for p in range(lo, hi + 1))
        dk_w = float(aw[is_dk].sum())
        m, sd, moe = _wmean_ci(sv.astype(float), sw)
        tot = float(sw.sum())
        k = 1 if hi - lo + 1 <= 3 else 2
        st.update(points=list(dist), dist=dist, dk_n=dk_w, n=int(len(sv)), wn=tot, mean=m, sd=sd, moe=moe, top_k=k,
                  top2=(sum(dist[p] for p in range(hi - k + 1, hi + 1)) / tot) if tot else None,
                  bottom2=(sum(dist[p] for p in range(lo, lo + k)) / tot) if tot else None,
                  dk_rate=(dk_w / W) if W else None)
    elif t in ("single", "multi"):
        props = OrderedDict()
        for bi, o in enumerate(q["options"]):
            c = int(o["code"])
            hit = (av == c) if t == "single" else (((av >> bi) & 1) == 1)
            cw = float(aw[hit].sum())
            p = cw / W if W else 0.0
            neff = (W ** 2 / (aw ** 2).sum()) if W else 0
            props[c] = {"count": cw, "n": int(hit.sum()), "p": p,
                        "moe": Z95 * math.sqrt(p * (1 - p) / neff) if neff else 0.0}
        st.update(n=int(len(av)), props=props)
        if t == "multi" and W:
            bits = np.zeros(len(av))
            for bi in range(len(q["options"])):
                bits += (av >> bi) & 1
            st["avg_selected"] = float(np.average(bits, weights=aw))
    elif t == "numeric":
        m, sd, moe = _wmean_ci(av, aw)
        st.update(n=int(len(av)), mean=m, sd=sd, moe=moe,
                  median=_wquantile(av, aw, .5), p25=_wquantile(av, aw, .25), p75=_wquantile(av, aw, .75),
                  min=float(av.min()) if len(av) else None, max=float(av.max()) if len(av) else None,
                  whole=bool(np.all(np.mod(av, 1) == 0)) if len(av) else True)
    elif t == "open":
        themes = OrderedDict()
        ex = ans[q["id"] + "__ex"]
        if mask is not None:
            ex = ex[mask]
        sel_idx = np.where(answered)[0] if mask is None else None
        for j, th in enumerate(q["rubric"]["themes"]):
            hit = av == j
            examples = []
            if people is not None and mask is None and hit.any():
                rows = sel_idx[hit][: rng_examples * 4]
                seen = set()
                for r in rows:
                    e = int(ex[r])
                    text = (th.get("examples") or [th.get("label", "")])[e]
                    if text in seen:
                        continue
                    seen.add(text)
                    examples.append({"text": text, "who": people.who(int(r))})
                    if len(examples) >= rng_examples:
                        break
            themes[th["id"]] = {"label": th.get("label", th["id"]), "count": float(aw[hit].sum()),
                                "n": int(hit.sum()), "examples": examples}
        st.update(n=int(len(av)), wn=W, themes=themes)
    return st


def group_stats(q: dict, ans: dict, w: np.ndarray, people, attr: str) -> list[dict]:
    codes, values = people.attr(attr)
    out = []
    present = sorted(set(codes[codes >= 0].tolist()), key=lambda c: str(values[c]))
    for c in present:
        m = (codes == c) & (w > 0)
        if not m.any():
            continue
        s = stat_question(q, ans, w, m)
        s["group"] = values[c]
        out.append(s)
    return out
