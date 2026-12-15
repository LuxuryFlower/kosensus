"""가상 응답 결과(results.json)로 HTML 보고서 한 장을 만든다.

- 문항별 분포·평균·95% 신뢰구간, 집단별 비교, 예비조사 자동 점검
- Claude 가 쓴 해석(notes.json)이 있으면 함께 넣는다
- 외부 파일·인터넷 없이 열리는 단일 HTML (응답 원자료 CSV 내장)
"""
from __future__ import annotations

import base64
import csv
import html
import io
import json
import math
from collections import OrderedDict

from simulate import SKIP

Z95 = 1.96
LIKERT_COLORS = {  # 부정 빨강 ↔ 중립 회색 ↔ 긍정 파랑
    2: ["#dc3c3d", "#2370cd"],
    3: ["#dc3c3d", "#d9d9d9", "#2370cd"],
    4: ["#dc3c3d", "#f0a0a0", "#84b9f3", "#2370cd"],
    5: ["#dc3c3d", "#f0a0a0", "#d9d9d9", "#84b9f3", "#2370cd"],
    6: ["#c22f30", "#e46a6a", "#f2b3b3", "#a9cdf6", "#519ced", "#1b64be"],
    7: ["#c22f30", "#e46a6a", "#f2b3b3", "#d9d9d9", "#a9cdf6", "#519ced", "#1b64be"],
}
DK_COLOR = "#9a9a9a"
ATTR_LABEL = {"sex": "성별", "age_band": "연령대", "province": "시도", "region_group": "권역",
              "occupation_group": "직업군", "education_level": "학력",
              "marital_status": "혼인 상태", "family_group": "가구 형태", "occupation": "직업",
              "quota": "할당 집단"}


def esc(s) -> str:
    return html.escape("" if s is None else str(s))


def pct(x: float, d: int = 1) -> str:
    return f"{x * 100:.{d}f}%"


# ================= 통계 =================
def _mean_ci(vals):
    n = len(vals)
    if n == 0:
        return None, None, None
    m = sum(vals) / n
    if n < 2:
        return m, 0.0, 0.0
    sd = math.sqrt(sum((v - m) ** 2 for v in vals) / (n - 1))
    return m, sd, Z95 * sd / math.sqrt(n)


def _quantile(sorted_vals, q):
    if not sorted_vals:
        return None
    k = (len(sorted_vals) - 1) * q
    f, c = math.floor(k), math.ceil(k)
    if f == c:
        return sorted_vals[f]
    return sorted_vals[f] + (sorted_vals[c] - sorted_vals[f]) * (k - f)


def stat_question(q: dict, rows: list[dict]) -> dict:
    qid, t = q["id"], q["type"]
    asked = [r for r in rows if r["answers"].get(qid) != SKIP]
    answered = [r for r in asked if r["answers"].get(qid) is not None]
    st = {"id": qid, "type": t, "asked": len(asked), "answered": len(answered),
          "nonresponse": len(asked) - len(answered)}
    if t == "likert":
        sc = q["scale"]
        lo, hi = int(sc["min"]), int(sc["max"])
        dk = q.get("dk")
        dk_code = int(dk["code"]) if dk else None
        vals = [r["answers"][qid] for r in answered]
        dk_n = sum(1 for v in vals if v == dk_code) if dk else 0
        sv = [v for v in vals if v != dk_code]
        dist = OrderedDict((p, sum(1 for v in sv if v == p)) for p in range(lo, hi + 1))
        m, sd, moe = _mean_ci(sv)
        n = len(sv)
        k = 1 if hi - lo + 1 <= 3 else 2  # 3점 이하 척도는 맨 위·맨 아래 한 단계만
        st.update(points=list(dist.keys()), dist=dist, dk_n=dk_n, n=n, mean=m, sd=sd, moe=moe, top_k=k,
                  top2=(sum(dist[p] for p in range(hi - k + 1, hi + 1)) / n) if n else None,
                  bottom2=(sum(dist[p] for p in range(lo, lo + k)) / n) if n else None,
                  dk_rate=(dk_n / len(vals)) if vals else None)
    elif t in ("single", "multi"):
        n = len(answered)
        counts = OrderedDict((int(o["code"]), 0) for o in q["options"])
        for r in answered:
            a = r["answers"][qid]
            for c in (a if isinstance(a, list) else [a]):
                if c in counts:
                    counts[c] += 1
        props = OrderedDict()
        for c, k in counts.items():
            p = k / n if n else 0.0
            props[c] = {"count": k, "p": p,
                        "moe": Z95 * math.sqrt(p * (1 - p) / n) if n else 0.0}
        st.update(n=n, props=props)
        if t == "multi" and n:
            st["avg_selected"] = sum(len(r["answers"][qid]) for r in answered) / n
    elif t == "numeric":
        vals = sorted(float(r["answers"][qid]) for r in answered)
        m, sd, moe = _mean_ci(vals)
        st.update(n=len(vals), mean=m, sd=sd, moe=moe, median=_quantile(vals, .5),
                  p25=_quantile(vals, .25), p75=_quantile(vals, .75),
                  min=vals[0] if vals else None, max=vals[-1] if vals else None, values=vals)
    elif t == "open":
        themes = OrderedDict((th["id"], {"label": th.get("label", th["id"]), "count": 0, "examples": []})
                             for th in q["rubric"]["themes"])
        for r in answered:
            a = r["answers"][qid]
            th = themes.get(a["theme"])
            if th is None:
                continue
            th["count"] += 1
            if len(th["examples"]) < 3 and a["text"] not in [e["text"] for e in th["examples"]]:
                p = r["person"]
                th["examples"].append({"text": a["text"],
                                       "who": f"{p['sex']}·{p['age']}세·{p['province']}·{p['occupation']}"})
        st.update(n=len(answered), themes=themes)
    return st


def group_stats(q: dict, rows: list[dict], attr: str) -> list[dict]:
    groups: "OrderedDict[str, list]" = OrderedDict()
    for r in rows:
        groups.setdefault(r["person"].get(attr), []).append(r)
    out = []
    for g in sorted(groups, key=lambda x: str(x)):
        s = stat_question(q, groups[g])
        s["group"] = g
        out.append(s)
    return out


# ================= 자동 점검 =================
def pretest_checks(survey: dict, stats: dict) -> list[dict]:
    out = []
    for q in survey["questions"]:
        st = stats[q["id"]]
        tag = q.get("number") or q["id"]
        base = st["asked"]
        if q.get("ask_if") and base < 30:
            out.append({"q": tag, "kind": "분기 후 응답자 부족",
                        "msg": f"이 문항까지 오는 응답자가 {base}명입니다. 본조사 표본 규모에서 분석이 가능한지 확인하세요."})
        if q["type"] == "likert" and st.get("n"):
            if st["top2"] >= 0.85:
                out.append({"q": tag, "kind": "천장효과 예상",
                            "msg": f"가장 높은 쪽 응답이 {pct(st['top2'])}로 몰립니다. 변별력이 낮을 수 있어 표현 수위를 점검하세요."})
            if st["bottom2"] >= 0.85:
                out.append({"q": tag, "kind": "바닥효과 예상",
                            "msg": f"가장 낮은 쪽 응답이 {pct(st['bottom2'])}로 몰립니다. 대상자에게 너무 어려운 문항인지 확인하세요."})
            if st.get("dk_rate") is not None and st["dk_rate"] >= 0.25:
                out.append({"q": tag, "kind": "'판단 어려움' 과다",
                            "msg": f"판단 유보가 {pct(st['dk_rate'])}입니다. 설명문 보강이나 문항 대상 한정을 검토하세요."})
        if q["type"] in ("single", "multi") and st.get("n", 0) >= 50:
            labels = {int(o["code"]): o["label"] for o in q["options"]}
            low = [labels[c] for c, v in st["props"].items() if v["p"] < 0.03 and "기타" not in labels[c]]
            if low and len(low) <= 3:
                out.append({"q": tag, "kind": "선택이 적은 보기",
                            "msg": "3% 미만: " + ", ".join(low) + ". 통합하거나 기타로 묶는 것을 검토하세요."})
            for c, v in st["props"].items():
                if "기타" in labels[c] and v["p"] >= 0.10:
                    out.append({"q": tag, "kind": "'기타' 비중 큼",
                                "msg": f"기타가 {pct(v['p'])}입니다. 빠진 보기가 있는지 확인하세요."})
    return out


# ================= HTML 조각 =================
def stacked_bar(segments: list[tuple[str, float, str]], height: int = 22) -> str:
    """segments: (설명, 비율, 색). 너비는 비율대로, 마우스를 올리면 설명."""
    parts = []
    for label, p, color in segments:
        if p <= 0:
            continue
        txt = pct(p, 0) if p >= 0.07 else ""
        dark = color in ("#dc3c3d", "#2370cd", "#c22f30", "#1b64be", "#519ced", "#e46a6a", DK_COLOR)
        parts.append(
            f'<span class="seg" style="width:{p * 100:.3f}%;background:{color};color:{"#fff" if dark else "#191919"}" '
            f'title="{esc(label)}: {pct(p)}">{txt}</span>')
    return f'<div class="stack" style="height:{height}px">{"".join(parts)}</div>'


def hbar_rows(items: list[tuple[str, float, str]], scale_max: float | None = None) -> str:
    """items: (라벨, 비율, 보조문구)."""
    mx = scale_max or max([p for _, p, _ in items] + [0.01])
    rows = []
    for label, p, sub in items:
        w = p / mx * 100 if mx else 0
        rows.append(
            f'<div class="hrow" title="{esc(label)}: {pct(p)} {esc(sub)}"><div class="hl">{esc(label)}</div>'
            f'<div class="ht"><span class="hb" style="width:{w:.2f}%"></span></div>'
            f'<div class="hv">{pct(p)}<small>{esc(sub)}</small></div></div>')
    return '<div class="hbars">' + "".join(rows) + "</div>"


def likert_legend(q: dict) -> str:
    sc = q["scale"]
    lo, hi = int(sc["min"]), int(sc["max"])
    colors = LIKERT_COLORS.get(hi - lo + 1, LIKERT_COLORS[5])
    labels = sc.get("labels", {})
    items = [f'<span><i style="background:{colors[i]}"></i>{esc(labels.get(str(p), p))}</span>'
             for i, p in enumerate(range(lo, hi + 1))]
    if q.get("dk"):
        items.append(f'<span><i style="background:{DK_COLOR}"></i>{esc(q["dk"]["label"])}</span>')
    return '<div class="legend">' + "".join(items) + "</div>"


def likert_segments(q: dict, st: dict, include_dk: bool = True):
    sc = q["scale"]
    lo, hi = int(sc["min"]), int(sc["max"])
    colors = LIKERT_COLORS.get(hi - lo + 1, LIKERT_COLORS[5])
    labels = sc.get("labels", {})
    total = st["n"] + (st["dk_n"] if include_dk else 0)
    if not total:
        return []
    segs = [(str(labels.get(str(p), p)), st["dist"][p] / total, colors[i])
            for i, p in enumerate(range(lo, hi + 1))]
    if include_dk and q.get("dk"):
        segs.append((q["dk"]["label"], st["dk_n"] / total, DK_COLOR))
    return segs


def base_note(q: dict, st: dict) -> str:
    bits = [f"응답 {st.get('answered', 0)}명"]
    if q.get("ask_if"):
        bits.append("분기 문항")
    if st.get("nonresponse"):
        bits.append(f"무응답 {st['nonresponse']}명")
    if q["type"] == "multi":
        ms = q.get("max_select")
        bits.append(f"복수응답(최대 {ms}개)" if ms else "복수응답")
    return " · ".join(bits)


def render_likert_block(qs: list[dict], stats: dict) -> str:
    """같은 척도의 연속 문항은 한 묶음 그래프로. 한 문항이면 문장 칸 없이."""
    q0 = qs[0]
    hi = int(q0["scale"]["max"])
    rows = []
    single = len(qs) == 1
    for q in qs:
        st = stats[q["id"]]
        mean = f"{st['mean']:.2f}" if st["mean"] is not None else "-"
        moe = f"±{st['moe']:.2f}" if st["moe"] else ""
        label = "" if single else f'<div class="lq"><b>{esc(q.get("number", q["id"]))}</b> {esc(q["text"])}</div>'
        rows.append(
            f'<div class="lrow{" one" if single else ""}">{label}'
            f'{stacked_bar(likert_segments(q, st))}'
            f'<div class="lm"><b>{mean}</b><small>{moe}</small><br><small>상위 {pct(st["top2"]) if st["top2"] is not None else "-"}</small></div></div>')
    note = f"평균은 '{esc(q0['dk']['label'])}'을 뺀 {int(q0['scale']['min'])}~{hi}점 기준" if q0.get("dk") else \
        f"평균은 {int(q0['scale']['min'])}~{hi}점 기준"
    return (likert_legend(q0) + '<div class="lgrid">' + "".join(rows) + "</div>"
            + f'<p class="cap">{note}, 상위 = {"가장 높은 단계" if hi - int(q0["scale"]["min"]) + 1 <= 3 else "상위 두 단계"} 비율, ± = 95% 신뢰구간 · {base_note(q0, stats[q0["id"]])}</p>')


def render_table_likert(q, st) -> str:
    sc = q["scale"]
    labels = sc.get("labels", {})
    total = st["n"] + st["dk_n"]
    head = "".join(f"<th>{esc(labels.get(str(p), p))}</th>" for p in st["points"])
    cells = "".join(f"<td>{st['dist'][p]}<small>{pct(st['dist'][p] / total) if total else ''}</small></td>"
                    for p in st["points"])
    dk_h = f"<th>{esc(q['dk']['label'])}</th>" if q.get("dk") else ""
    dk_c = f"<td>{st['dk_n']}<small>{pct(st['dk_n'] / total) if total else ''}</small></td>" if q.get("dk") else ""
    return f'<table class="t"><tr>{head}{dk_h}<th>평균</th></tr><tr>{cells}{dk_c}' \
           f'<td>{st["mean"]:.2f}</td></tr></table>' if st["mean"] is not None else ""


def render_groups(q: dict, rows: list[dict], attrs: list[str]) -> str:
    blocks = []
    for attr in attrs:
        gs = [g for g in group_stats(q, rows, attr) if g.get("answered", 0) > 0]
        if len(gs) < 2:
            continue
        if q["type"] == "likert":
            vals = [g["mean"] for g in gs if g.get("mean") is not None and g["n"] >= 10]
            spread = (max(vals) - min(vals)) if len(vals) >= 2 else 0
            trs = "".join(
                f'<tr><td>{esc(g["group"])}</td><td>{g["n"]}</td>'
                f'<td>{g["mean"]:.2f}</td><td>{pct(g["top2"]) if g["top2"] is not None else "-"}</td>'
                f'<td><span class="mini" style="width:{(g["mean"] - int(q["scale"]["min"])) / (int(q["scale"]["max"]) - int(q["scale"]["min"])) * 100:.1f}%"></span></td></tr>'
                for g in gs if g.get("mean") is not None)
            flag = f' <em class="flag">집단 간 차이 {spread:.2f}점</em>' if spread >= 0.3 else ""
            blocks.append(f'<h5>{ATTR_LABEL.get(attr, attr)}{flag}</h5><table class="t g"><tr><th>집단</th><th>n</th>'
                          f'<th>평균</th><th>상위</th><th></th></tr>{trs}</table>')
        elif q["type"] in ("single", "multi"):
            labels = [(int(o["code"]), o["label"]) for o in q["options"]]
            head = "".join(f"<th title='{esc(l)}'>{esc(l[:14])}</th>" for _, l in labels)
            trs = ""
            maxgap = 0.0
            for c, _ in labels:
                ps = [g["props"][c]["p"] for g in gs if g["n"] >= 10]
                if len(ps) >= 2:
                    maxgap = max(maxgap, max(ps) - min(ps))
            for g in gs:
                tds = "".join(f'<td>{pct(g["props"][c]["p"], 0)}</td>' for c, _ in labels)
                trs += f'<tr><td>{esc(g["group"])}</td><td>{g["n"]}</td>{tds}</tr>'
            flag = f' <em class="flag">최대 차이 {maxgap * 100:.0f}%p</em>' if maxgap >= 0.10 else ""
            blocks.append(f'<h5>{ATTR_LABEL.get(attr, attr)}{flag}</h5><div class="scroll"><table class="t g"><tr><th>집단</th>'
                          f'<th>n</th>{head}</tr>{trs}</table></div>')
        elif q["type"] == "numeric":
            trs = "".join(f'<tr><td>{esc(g["group"])}</td><td>{g["n"]}</td><td>{g["mean"]:,.1f}</td>'
                          f'<td>{g["median"]:,.1f}</td></tr>' for g in gs if g.get("mean") is not None)
            blocks.append(f'<h5>{ATTR_LABEL.get(attr, attr)}</h5><table class="t g"><tr><th>집단</th><th>n</th>'
                          f'<th>평균</th><th>중앙값</th></tr>{trs}</table>')
    if not blocks:
        return ""
    return '<details class="grp"><summary>집단별로 보기</summary>' + "".join(blocks) + "</details>"


def render_question(q: dict, st: dict, rows: list[dict], attrs: list[str], note: str | None,
                    in_group: bool = False) -> str:
    t = q["type"]
    if in_group:  # 묶음 그래프에 이미 나온 문항: 표·집단 비교만 접어서
        inner = render_table_likert(q, st)
        grp = render_groups(q, rows, attrs).replace('<details class="grp"><summary>집단별로 보기</summary>', "").replace("</details>", "")
        return (f'<details class="grp item" id="{esc(q["id"])}"><summary>{esc(q.get("number", q["id"]))} 상세 표·집단별 보기</summary>'
                f'{inner}{grp}</details>')
    head = f'<div class="q" id="{esc(q["id"])}"><h4><b>{esc(q.get("number", q["id"]))}</b> {esc(q["text"])}</h4>'
    body = ""
    if t == "likert":
        body = render_likert_block([q], {q["id"]: st}) + render_table_likert(q, st)
    elif t in ("single", "multi"):
        items = [(o["label"], st["props"][int(o["code"])]["p"],
                  f' ({st["props"][int(o["code"])]["count"]}명)') for o in q["options"]]
        if t == "multi" or q.get("sort", True):
            items = sorted(items, key=lambda x: -x[1]) if t == "multi" else items
        body = hbar_rows(items, 1.0 if t == "single" else None)
        extra = f' · 1인 평균 {st["avg_selected"]:.1f}개 선택' if t == "multi" and st.get("avg_selected") else ""
        body += f'<p class="cap">{base_note(q, st)}{extra}' + (" · 응답자 대비 비율(합계 100% 넘음)" if t == "multi" else "") + "</p>"
    elif t == "numeric":
        if st["n"]:
            unit = esc(q.get("unit", ""))
            whole = all(float(v).is_integer() for v in st["values"])

            def f(x, mean=False):
                if whole and not mean and float(x).is_integer():
                    return f"{x:,.0f}"
                return f"{x:,.1f}"
            body = (f'<div class="kpis"><div><small>평균</small><b>{f(st["mean"], True)}{unit}</b><small>±{f(st["moe"], True)}</small></div>'
                    f'<div><small>중앙값</small><b>{f(st["median"])}{unit}</b></div>'
                    f'<div><small>사분위(25~75%)</small><b>{f(st["p25"])}~{f(st["p75"])}{unit}</b></div>'
                    f'<div><small>최소~최대</small><b>{f(st["min"])}~{f(st["max"])}{unit}</b></div></div>'
                    f'<p class="cap">{base_note(q, st)}</p>')
    elif t == "open":
        tot = st["n"] or 1
        items = [(v["label"], v["count"] / tot, f' ({v["count"]}명)') for v in st["themes"].values()]
        items.sort(key=lambda x: -x[1])
        quotes = "".join(
            f'<li>“{esc(e["text"])}”<small>{esc(e["who"])}</small></li>'
            for v in sorted(st["themes"].values(), key=lambda v: -v["count"]) for e in v["examples"][:2])
        body = (hbar_rows(items) + f'<p class="cap">주관식 응답 {st["n"]}명을 주제별로 묶음. 문장은 가상 응답 예시</p>'
                + (f'<ul class="quotes">{quotes}</ul>' if quotes else ""))
    if note:
        body += f'<div class="note">{esc(note)}</div>'
    if t != "open":
        body += render_groups(q, rows, attrs)
    return head + body + "</div>"


def composition(rows: list[dict]) -> str:
    n = len(rows)
    blocks = []
    dims = [("sex", None), ("age_band", None), ("region_group", None),
            ("occupation_group", 8), ("education_level", None)]
    if any(r["person"].get("quota") for r in rows):
        dims.insert(0, ("quota", None))
    for attr, top in dims:
        counts: dict = {}
        for r in rows:
            v = r["person"].get(attr)
            counts[v] = counts.get(v, 0) + 1
        items = sorted(counts.items(), key=lambda t: -t[1])
        if attr == "age_band":
            from personas import AGE_BANDS
            items = sorted(items, key=lambda t: AGE_BANDS.index(t[0]))
        if top and len(items) > top:
            rest = sum(k for _, k in items[top:])
            items = items[:top] + [("그 외", rest)]
        blocks.append(f'<div class="comp"><h5>{ATTR_LABEL[attr]}</h5>'
                      + hbar_rows([(str(v), k / n, f" ({k})") for v, k in items], 1.0) + "</div>")
    return '<div class="compgrid">' + "".join(blocks) + "</div>"


def auto_summary(survey: dict, stats: dict) -> list[str]:
    lik = [(q, stats[q["id"]]) for q in survey["questions"]
           if q["type"] == "likert" and stats[q["id"]].get("n", 0) >= 20 and stats[q["id"]]["top2"] is not None
           and int(q["scale"]["max"]) - int(q["scale"]["min"]) >= 3]
    out = []
    if lik:
        hi = sorted(lik, key=lambda t: -t[1]["top2"])[:3]
        lo = sorted(lik, key=lambda t: t[1]["top2"])[:3]
        out.append("상위 응답 비율이 가장 높은 척도 문항: " + ", ".join(
            f'{q.get("number", q["id"])}({pct(s["top2"], 0)})' for q, s in hi))
        out.append("상위 응답 비율이 가장 낮은 척도 문항: " + ", ".join(
            f'{q.get("number", q["id"])}({pct(s["top2"], 0)})' for q, s in lo))
        dk = sorted([t for t in lik if t[1].get("dk_rate")], key=lambda t: -t[1]["dk_rate"])[:3]
        if dk and dk[0][1]["dk_rate"] >= 0.1:
            out.append("판단 유보가 많은 문항: " + ", ".join(
                f'{q.get("number", q["id"])}({pct(s["dk_rate"], 0)})' for q, s in dk))
    return out


def raw_csv(survey: dict, rows: list[dict]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    pcols = ["pid", "sex", "age", "age_band", "province", "region_group", "occupation_group",
             "occupation", "education_level", "marital_status", "family_group"]
    qs = survey["questions"]
    w.writerow(pcols + [q.get("number", q["id"]) for q in qs])
    for r in rows:
        line = [r["person"].get(c) for c in pcols]
        for q in qs:
            a = r["answers"].get(q["id"])
            if a == SKIP:
                line.append("해당없음")
            elif a is None:
                line.append("")
            elif isinstance(a, list):
                line.append(";".join(str(x) for x in a))
            elif isinstance(a, dict):
                line.append(a["text"])
            else:
                line.append(a)
        w.writerow(line)
    return base64.b64encode(("﻿" + buf.getvalue()).encode("utf-8")).decode("ascii")


CSS = """
:root{--bg:#f6f7f9;--card:#fff;--ink:#191919;--ink2:#5c5c5c;--line:#e4e6ea;--bar:#2370cd;--track:#eef1f5;
--warnbg:#fff6e5;--warnline:#f2a600;--accent:#16306E}
@media (prefers-color-scheme:dark){:root{--bg:#121315;--card:#1c1d20;--ink:#efefef;--ink2:#a2a2a2;--line:#2e3035;
--bar:#519ced;--track:#2a2c31;--warnbg:#2d2614;--warnline:#d28e05;--accent:#8fb4ff}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);
font:15px/1.6 Pretendard,"Apple SD Gothic Neo","Malgun Gothic","Noto Sans KR",sans-serif}
.wrap{max-width:1040px;margin:0 auto;padding:32px 20px 80px}
header h1{font-size:26px;margin:0 0 4px;line-height:1.3}header .sub{color:var(--ink2);margin:0 0 18px}
.meta{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:10px;margin:0 0 18px}
.meta div{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px 12px}
.meta small{display:block;color:var(--ink2);font-size:12px}.meta .wide{grid-column:span 2}
.meta .wide b{font-size:13.5px;font-weight:500}.meta b{font-size:15px}
.warn{background:var(--warnbg);border-left:4px solid var(--warnline);border-radius:8px;padding:12px 16px;margin:0 0 22px}
.warn b{display:block;margin-bottom:2px}
nav.toc{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px 16px;margin:0 0 22px;font-size:14px}
nav.toc a{color:var(--accent);text-decoration:none;margin-right:14px;white-space:nowrap}
section{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:20px 22px;margin:0 0 18px}
section>h2{font-size:19px;margin:0 0 14px;color:var(--accent)}h3{font-size:16px;margin:22px 0 10px}
h4{font-size:15px;font-weight:500;margin:0 0 10px}h4 b{color:var(--accent);margin-right:4px}
h5{font-size:13px;margin:12px 0 6px;color:var(--ink2)}
.q{padding:16px 0;border-top:1px solid var(--line)}.q:first-of-type{border-top:0}
.stack{display:flex;width:100%;border-radius:4px;overflow:hidden;background:var(--track)}
.seg{display:flex;align-items:center;justify-content:center;font-size:11px;font-weight:600;border-right:2px solid var(--card);white-space:nowrap}
.seg:last-child{border-right:0}
.legend{display:flex;flex-wrap:wrap;gap:4px 14px;font-size:12px;color:var(--ink2);margin:0 0 8px}
.legend i{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:5px;vertical-align:-1px}
.lgrid{display:flex;flex-direction:column;gap:10px}
.lrow{display:grid;grid-template-columns:minmax(0,1.25fr) minmax(0,1.6fr) 84px;gap:12px;align-items:center}
.lrow.one{grid-template-columns:minmax(0,1fr) 84px}details.item{margin:6px 0 0 14px}
.lq{font-size:13.5px}.lq b{color:var(--accent);margin-right:3px}.lm{text-align:right;font-size:14px;line-height:1.25}
.lm small{color:var(--ink2);font-size:11px;margin-left:2px}
.hbars{display:flex;flex-direction:column;gap:5px}
.hrow{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.3fr) 118px;gap:10px;align-items:center;font-size:13.5px}
.ht{background:var(--track);border-radius:4px;height:14px;overflow:hidden}
.hb{display:block;height:100%;background:var(--bar);border-radius:0 4px 4px 0}
.hv{font-variant-numeric:tabular-nums}.hv small{color:var(--ink2);margin-left:2px}
.cap{color:var(--ink2);font-size:12px;margin:8px 0 0}
.note{margin:10px 0 0;padding:10px 12px;background:var(--track);border-radius:8px;font-size:14px}
table.t{border-collapse:collapse;font-size:12.5px;margin:10px 0 0;font-variant-numeric:tabular-nums}
.t th,.t td{border:1px solid var(--line);padding:4px 8px;text-align:center}.t th{background:var(--track);font-weight:600}
.t td small{display:block;color:var(--ink2);font-size:11px}.t.g td:first-child{text-align:left;white-space:nowrap}
.mini{display:inline-block;height:8px;background:var(--bar);border-radius:2px;min-width:2px;vertical-align:middle}
.t.g td:last-child{width:110px;text-align:left}.scroll{overflow-x:auto}
details.grp{margin:10px 0 0}details.item{margin:4px 0 0}details.grp summary{cursor:pointer;color:var(--accent);font-size:13px}
.flag{font-style:normal;background:var(--warnbg);border:1px solid var(--warnline);border-radius:10px;padding:0 7px;font-size:11px;color:var(--ink)}
.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:8px}.kpis div{border:1px solid var(--line);border-radius:8px;padding:8px 10px}
.kpis small{display:block;color:var(--ink2);font-size:12px}.kpis b{font-size:17px}
ul.quotes{margin:10px 0 0;padding-left:18px;font-size:13.5px}ul.quotes small{display:block;color:var(--ink2);font-size:11.5px}
ul.sum li{margin:4px 0}.checks td{text-align:left}.checks td:nth-child(-n+2){white-space:nowrap}
.compgrid{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:6px 28px}
.comp .hrow{grid-template-columns:110px 1fr 96px}
footer{color:var(--ink2);font-size:12.5px;line-height:1.7}a.dl{color:var(--accent)}
@media (max-width:720px){.meta .wide{grid-column:auto}.lrow{grid-template-columns:1fr 72px}.lrow .stack{grid-column:1/3;grid-row:2}
.lrow.one .stack{grid-column:1;grid-row:1}.checks td{font-size:12px}
.hrow{grid-template-columns:1fr 96px}.hrow .ht{grid-column:1/3;grid-row:2}.kpis{grid-template-columns:1fr 1fr}}
@media print{body{background:#fff}section{break-inside:avoid-page;border:0;padding:8px 0}details.grp{display:none}}
"""


def default_breakdown(filt: dict) -> list[str]:
    if filt.get("mode") != "expert":
        return ["sex", "age_band"]
    return ["quota", "age_band"] if filt.get("quotas") else ["age_band", "occupation_group"]


def build_html(res: dict, notes: dict | None = None) -> str:
    notes = notes or {}
    survey, rows, meta = res["survey"], res["responses"], res["meta"]
    filt = res.get("filters", {})
    stats = {q["id"]: stat_question(q, rows) for q in survey["questions"]}
    attrs = meta.get("breakdown") or default_breakdown(filt)
    qnotes = notes.get("questions", {})
    snotes = notes.get("sections", {})
    sec_title = OrderedDict((s["id"], s["title"]) for s in survey.get("sections", []))
    if not sec_title:
        sec_title["_"] = "문항별 결과"

    def cond_text():
        bits = []
        for k in ("sex", "age_band", "province", "region_group", "occupation_group",
                  "education_level", "marital_status", "family_group"):
            if filt.get(k):
                bits.append(f"{ATTR_LABEL[k]}: {', '.join(filt[k])}")
        if filt.get("age_min") is not None or filt.get("age_max") is not None:
            bits.append(f"나이: {filt.get('age_min', 19)}~{filt.get('age_max', 99)}세")
        if filt.get("occupation_keywords"):
            bits.append("직업 키워드: " + ", ".join(filt["occupation_keywords"]))
        if filt.get("occupation_exclude"):
            bits.append("제외 키워드: " + ", ".join(filt["occupation_exclude"]))
        if filt.get("quotas"):
            bits.append("할당: " + ", ".join(f'{q.get("label")} {float(q["share"]) * 100:.0f}%' for q in filt["quotas"]))
        return " / ".join(bits) or "조건 없음(전국 성인)"

    mode = filt.get("mode", "general")
    mode_txt = f"전문가 근사 — {filt.get('expert_label', '직업 조건으로 고른 집단')}" if mode == "expert" else "일반인(성인)"
    out = [f'<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8">'
           f'<meta name="viewport" content="width=device-width,initial-scale=1">'
           f'<title>{esc(survey.get("title", "설문"))} — kosensus 가상 응답 보고서</title><style>{CSS}</style></head>'
           f'<body><div class="wrap"><header><h1>{esc(survey.get("title", "설문"))}</h1>'
           f'<p class="sub">kosensus 가상 응답 시뮬레이션 보고서 · {esc(meta.get("created", ""))}</p></header>']
    out.append('<div class="meta">'
               f'<div><small>응답자 유형</small><b>{esc(mode_txt)}</b></div>'
               f'<div><small>표본</small><b>{meta["n"]:,}명</b><small>조건에 맞는 페르소나 {meta["pool_n"]:,}명 중 {"할당 " if filt.get("quotas") else ""}무작위</small></div>'
               f'<div class="wide"><small>조건</small><b>{esc(cond_text())}</b></div>'
               f'<div><small>문항 수</small><b>{len(survey["questions"])}개</b><small>시드 {meta["seed"]}</small></div></div>')
    out.append('<div class="warn"><b>실제 응답이 아닌 가상 응답입니다</b>'
               '통계 기반 합성 페르소나에 Claude 가 문항별로 정한 응답 규칙을 적용해 만든 결과입니다. '
               '실제 조사를 대신할 수 없으며, 논문·정책 근거 자료로 쓰면 안 됩니다. 문항 점검, 응답 분포 예상, '
               '분석 계획 수립 같은 예비조사 용도로 쓰세요.'
               + (f' 전문가 모드는 직업명이 비슷한 페르소나로 근사한 것으로, 실제 전문가 집단과 경력·소속 구성이 다를 수 있습니다.' if mode == "expert" else "")
               + "</div>")
    toc = ['<a href="#summary">요약</a>', '<a href="#checks">문항 점검</a>', '<a href="#who">응답자 구성</a>']
    toc += [f'<a href="#sec-{esc(k)}">{esc(v)}</a>' for k, v in sec_title.items()]
    toc.append('<a href="#method">방법·출처</a>')
    out.append('<nav class="toc">' + "".join(toc) + "</nav>")

    summary = notes.get("summary") or auto_summary(survey, stats)
    out.append('<section id="summary"><h2>핵심 요약</h2><ul class="sum">'
               + "".join(f"<li>{esc(s)}</li>" for s in summary) + "</ul>"
               + ('' if notes.get("summary") else '<p class="cap">자동 요약(해석 메모 없음)</p>') + "</section>")

    checks = pretest_checks(survey, stats)
    extra = notes.get("pretest", [])
    rows_html = "".join(f'<tr><td>{esc(c["q"])}</td><td>{esc(c["kind"])}</td><td>{esc(c["msg"])}</td></tr>' for c in checks)
    rows_html += "".join(f'<tr><td>{esc(c.get("q", "-"))}</td><td>{esc(c.get("kind", "검토 의견"))}</td>'
                         f'<td>{esc(c.get("msg", ""))}</td></tr>' for c in extra)
    out.append('<section id="checks"><h2>예비조사 문항 점검</h2>'
               + (f'<table class="t checks"><tr><th>문항</th><th>유형</th><th>내용</th></tr>{rows_html}</table>'
                  if rows_html else "<p>자동 점검에서 걸린 문항이 없습니다.</p>")
               + '<p class="cap">자동 점검: 천장·바닥효과(85% 이상), 판단 유보 25% 이상, 분기 후 30명 미만, 3% 미만 보기, 기타 10% 이상. '
                 '가상 응답 기준이므로 실제 예비조사로 다시 확인하세요.</p></section>')

    out.append(f'<section id="who"><h2>응답자 구성</h2>{composition(rows)}</section>')

    for sid, stitle in sec_title.items():
        qs = [q for q in survey["questions"] if q.get("section", "_") == sid]
        if not qs:
            continue
        out.append(f'<section id="sec-{esc(sid)}"><h2>{esc(stitle)}</h2>')
        if snotes.get(sid):
            out.append(f'<div class="note">{esc(snotes[sid])}</div>')
        i = 0
        while i < len(qs):
            q = qs[i]
            if q["type"] == "likert":
                j = i
                group = []
                while (j < len(qs) and qs[j]["type"] == "likert" and qs[j].get("scale") == q.get("scale")
                       and qs[j].get("dk") == q.get("dk") and qs[j].get("ask_if") == q.get("ask_if")):
                    group.append(qs[j])
                    j += 1
                if len(group) >= 2:
                    subs = "".join(render_question(g, stats[g["id"]], rows, attrs, qnotes.get(g["id"]), in_group=True)
                                   for g in group)
                    out.append(f'<div class="q"><h4><b>{esc(group[0].get("number"))}~{esc(group[-1].get("number"))}</b> {esc(group[0].get("block_title", "같은 척도 문항 묶음"))}</h4>'
                               + render_likert_block(group, stats)
                               + f'<details class="grp"><summary>문항별 표·집단별 보기 ({len(group)}개)</summary>{subs}</details>'
                               + "".join(f'<div class="note"><b>{esc(g.get("number"))}</b> {esc(qnotes[g["id"]])}</div>'
                                         for g in group if qnotes.get(g["id"])) + "</div>")
                    i = j
                    continue
            out.append(render_question(q, stats[q["id"]], rows, attrs, qnotes.get(q["id"])))
            i += 1
        out.append("</section>")

    csv_b64 = raw_csv(survey, rows)
    fname = f'kosensus_{meta.get("seed")}_{meta["n"]}.csv'
    out.append('<section id="method"><h2>방법·출처</h2><footer>'
               f'<p><b>만든 방법.</b> 조건에 맞는 페르소나 {meta["pool_n"]:,}명 중 {meta["n"]:,}명을 시드 {meta["seed"]}로 {"직업 할당에 따라 " if filt.get("quotas") else ""}무작위 추출했습니다. '
               'Claude 가 문항마다 응답 규칙(기본 분포, 인구집단별 가감, 앞 문항 응답과의 연관, 공통 성향 요인)을 정했고, '
               '이 규칙을 각 페르소나에 계산으로 적용해 응답을 만들었습니다(응답 생성 단계에서는 AI 를 부르지 않음). '
               '같은 설문·조건·시드면 같은 결과가 나옵니다. 신뢰구간은 가상 표본 안에서의 흔들림만 나타내며 실제 모집단 추정 오차가 아닙니다.</p>'
               f'<p><b>한계.</b> 응답 규칙은 공개 통계와 일반 상식에 기댄 추정이고, 특정 집단의 실제 의견을 측정한 값이 아닙니다. '
               '페르소나는 만 19세 이상 일반 성인을 통계 분포에 맞춰 합성한 것으로, 특정 직무 전문가 집단의 소속·경력 구성은 담고 있지 않습니다.</p>'
               f'<p><b>데이터 출처.</b> NVIDIA, <i>Nemotron-Personas-Korea</i> (2026), CC BY 4.0, '
               'https://huggingface.co/datasets/nvidia/Nemotron-Personas-Korea — 인구통계 열만 사용했습니다.</p>'
               f'<p><b>도구.</b> kosensus {esc(meta.get("version", ""))} (https://github.com/LuxuryFlower/kosensus)</p>'
               f'<p><a class="dl" download="{fname}" href="data:text/csv;base64,{csv_b64}">가상 응답 원자료 CSV 내려받기</a></p>'
               "</footer></section></div></body></html>")
    return "".join(out)
