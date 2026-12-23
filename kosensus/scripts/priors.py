"""실측 근거 찾기: 새 문항과 비슷한 실제 설문 문항(KGSS·통계청 사회조사)의 성별·연령별 응답.

Claude 가 응답 규칙(특히 성별·연령 차이의 방향과 크기)을 정할 때 고정관념 대신 실측을 보게 한다.
외부 호출 없음. 글자 2~3그램 TF-IDF 유사도로만 찾는다.
"""
from __future__ import annotations

import json
import lzma
import math
import re
from pathlib import Path

DEFAULT = Path(__file__).resolve().parents[1] / "data" / "priors_kr.json.xz"
SEX_W = {"남자": 0.4956, "여자": 0.5044}
AGES = ["20대", "30대", "40대", "50대", "60대", "70대 이상"]


def _grams(text: str) -> list[str]:
    s = re.sub(r"\s+", "", str(text))
    s = re.sub(r"[()\[\]:：,.·\-~?!\"'“”‘’]", "", s)
    return [s[i:i + 2] for i in range(len(s) - 1)] + [s[i:i + 3] for i in range(len(s) - 2)]


def ngram_vec(text: str, idf: dict | None = None) -> dict:
    v: dict = {}
    for g in _grams(text):
        v[g] = v.get(g, 0.0) + 1.0
    if idf is not None:
        v = {g: c * idf.get(g, 1.0) for g, c in v.items()}
    return v


def cosine(a: dict, b: dict) -> float:
    if not a or not b:
        return 0.0
    if len(a) > len(b):
        a, b = b, a
    dot = sum(x * b.get(g, 0.0) for g, x in a.items())
    na = math.sqrt(sum(x * x for x in a.values()))
    nb = math.sqrt(sum(x * x for x in b.values()))
    return dot / (na * nb) if na and nb else 0.0


class Priors:
    def __init__(self, path: str | Path | None = None, max_year: int | None = None):
        p = Path(path) if path else DEFAULT
        self.data = json.loads(lzma.decompress(p.read_bytes()).decode("utf-8"))
        self.items = [it for it in self.data["items"] if max_year is None or it["y"] <= max_year]
        self.idf, self.vecs = self._index([it["t"] for it in self.items])
        self.oidf, self.ovecs = self._index([" ".join(it["o"]) for it in self.items])

    @staticmethod
    def _index(texts: list[str]):
        docs = [ngram_vec(t) for t in texts]
        df: dict = {}
        for d in docs:
            for g in d:
                df[g] = df.get(g, 0) + 1
        n = len(docs)
        idf = {g: math.log((n + 1) / (c + 1)) + 1.0 for g, c in df.items()}
        return idf, [{g: c * idf[g] for g, c in d.items()} for d in docs]

    def text_vec(self, text: str) -> dict:
        return ngram_vec(text, self.idf)

    def search(self, text: str, options=None, k: int = 5, min_sim: float = 0.08) -> list[tuple[float, dict]]:
        """질문 글자 85% + 보기 글자 15%. 합쳐서 재면 '매우 그렇다' 같은 흔한 보기만 겹쳐도 무관한 문항이 위로 온다."""
        q, o = self.text_vec(text), ngram_vec(" ".join(options or []), self.oidf)
        wo = 0.15 if options else 0.0
        scored = []
        for v, ov, it in zip(self.vecs, self.ovecs, self.items):
            s = cosine(q, v)
            scored.append(((1 - wo) * s + (wo * cosine(o, ov) if wo and s > 0 else 0.0), it))
        scored.sort(key=lambda x: -x[0])
        return [(s, it) for s, it in scored[:k] if s >= min_sim]


    def search_question(self, q: dict, options, k: int) -> list[tuple[float, dict]]:
        """질문 글자와 검색어(priors_query, 있으면) 가운데 더 가까운 쪽으로 찾는다."""
        best: dict = {}
        for text in (q.get("text", ""), q.get("priors_query")):
            for s, it in self.search(text, options, k) if text else []:
                if s > best.get(id(it), (0.0, None))[0]:
                    best[id(it)] = (s, it)
        return sorted(best.values(), key=lambda x: -x[0])[:k]


def overall(it: dict) -> list[float]:
    if it.get("all"):
        return it["all"]
    sex = it["sex"]
    keys = [k for k in SEX_W if k in sex] or list(sex)
    w = [SEX_W.get(k, 1.0) for k in keys]
    k0 = len(sex[keys[0]])
    out = [sum(sex[key][i] * wi for key, wi in zip(keys, w)) / sum(w) for i in range(k0)]
    return out


def pos(d: list[float]) -> float:
    """보기 위치 평균, 0 = 첫 보기, 1 = 마지막 보기."""
    k = len(d)
    if k < 2:
        return 0.0
    s = sum(d) or 1.0
    return sum(i * x for i, x in enumerate(d)) / s / (k - 1)


def _label(it: dict, g: str) -> str:
    if g == "60대" and "70대 이상" not in it.get("age", {}) and it["src"] != "KGSS":
        return "60세 이상"
    return g


def describe(it: dict) -> str:
    pct = lambda d: "/".join(f"{round(x * 100)}" for x in d)  # noqa: E731
    lines = [f"  - [{it['src']} {it['y']}] {it['t']}",
             f"    보기: {' | '.join(it['o'])}",
             f"    전체 %: {pct(overall(it))}"]
    groups = [("성별", it.get("sex", {})), ("연령", it.get("age", {})), ("학력", it.get("edu", {}))]
    if it["ord"]:
        lines.append(f"    평균 위치(0='{it['o'][0]}' 쪽, 1='{it['o'][-1]}' 쪽):")
        for name, gs in groups:
            if gs:
                lines.append(f"      {name}: " + " ".join(f"{_label(it, g)} {pos(d):.2f}" for g, d in gs.items()))
    else:
        for name, gs in groups:
            if gs:
                lines.append(f"    {name} %: " + "; ".join(f"{_label(it, g)} {pct(d)}" for g, d in gs.items()))
    fl = it.get("fl")
    big = []
    if fl:
        big = [(f"F{i + 1}", v) for i, v in enumerate(fl) if abs(v) >= 0.05]
    big += [(k, v) for k, v in (it.get("fl2") or {}).items() if abs(v) >= 0.05]
    if big:
        lines.append("    공통 성향 부하(이 문항 보기 순서 기준): " + ", ".join(f"{k} {v:+.2f}" for k, v in big))
    return "\n".join(lines)


def _norm(o: str) -> str:
    return re.sub(r"[\s()·,.]", "", str(o))


def _order_note(q_opts: list, p_opts: list) -> str:
    """새 문항 보기와 실측 문항 보기의 순서 관계. 값을 옮길 때 뒤집어야 하는지 알려 준다."""
    a, b = [_norm(x) for x in q_opts], [_norm(x) for x in p_opts]
    if a == b:
        return "이 문항과 같음(값을 그대로 옮겨도 됨)"
    if a == b[::-1]:
        return "이 문항과 반대(비율은 뒤집고, 평균 위치는 1 − 값)"
    common = [x for x in a if x in b]
    if len(common) >= 2:
        idx = [b.index(x) for x in common]
        if idx == sorted(idx):
            return f"보기 {len(common)}개가 같은 순서로 겹침(나머지는 다름: 번호를 맞춰 옮길 것)"
        if idx == sorted(idx, reverse=True):
            return f"보기 {len(common)}개가 반대 순서로 겹침(번호를 맞춰 뒤집어 옮길 것)"
    return "보기가 다름(값을 그대로 옮기지 말 것: 방향·크기만 참고)"


def report(survey: dict, path=None, k: int = 6, year: int | None = None) -> str:
    P = Priors(path, year)
    out = ["실측 근거(비슷한 실제 설문 문항). 같은 문항의 과거 회차가 있으면 가장 최근 회차의 전체·집단별 비율을 그대로 쓰고(추세를 더 늘리지 않는다),",
           "공통 성향 부하는 작은 값까지 모두 옮긴다. 같은 문항이 없으면 성별·연령·학력 차이의 방향과 크기를 정할 때 참고한다. 유사도가 낮으면(0.3 미만) 주제만 비슷한 문항이다.",
           "출처: " + "; ".join(P.data["citation"].values())]
    labels = P.data.get("factor_labels") or []
    if labels:
        out.append("공통 성향 요인(KGSS 원자료, 인구특성 효과를 뺀 문항 간 상관에서 추출): "
                   + ", ".join(f"F{i + 1} {lab}" for i, lab in enumerate(labels)))
        out.append("S1~S8 은 통계청 사회조사, T1~T8 은 사회통합실태조사 원자료에서 같은 방식으로 뽑은 요인이다(F 와는 서로 다른 축).")
    out.append("")
    for q in survey["questions"]:
        if q.get("type") not in ("likert", "single", "multi"):
            continue
        opts = [str(x) for x in (q.get("scale", {}).get("labels", {}) or {}).values()] or \
               [o["label"] for o in q.get("options", [])]
        hits = P.search_question(q, opts, k * 12)
        out.append(f"[{q['id']}] {q.get('text', '')}")
        if not hits:
            out.append("  (비슷한 실측 문항 없음: 일반 지식으로 정하고 basis 에 그렇게 적는다)")
        # 같은 문항의 여러 회차는 한 묶음: 최근 2회차를 자세히, 그 앞은 전체 % 추세 한 줄
        groups, order = {}, []
        for s, it in hits:
            key = (it["src"], it.get("var") or it["t"], tuple(it["o"]))
            if key not in groups:
                if len(order) >= k:
                    continue
                groups[key] = []; order.append(key)
            groups[key].append((s, it))
        for key in order:
            g = sorted(groups[key], key=lambda x: -x[1]["y"])
            for s, it in g[:2]:
                out.append(describe(it) + f"\n    유사도 {s:.2f} | 보기 순서: {_order_note(opts, it['o'])}")
            if len(g) > 2:
                tr = " → ".join(f"{it['y']} " + "/".join(str(round(100 * v / sum(overall(it)))) for v in overall(it))
                                for _, it in sorted(g[2:], key=lambda x: x[1]["y"]))
                out.append(f"    같은 문항 그 앞 회차 전체 %: {tr}")
        out.append("")
    return "\n".join(out)
