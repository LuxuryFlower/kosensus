"""가상 응답 결과(results.json)로 지면(A4) 조판 HTML 보고서를 만든다.

- 구성: 표지 → 01 조사 개요 → 02 전반적인 조사결과 요약 → 03 세부 조사 결과 → 04 참고자료
- 문항별 [Base] 표기·분포·평균, 집단 비교, 예비조사 자동 점검(조건 해당자 전원 = 전수 결과)
- Claude 가 쓴 해석(notes.json)이 있으면 함께 넣는다
- 파일 하나로 열린다(응답 원자료 CSV 내장). 브라우저의 'PDF로 저장'으로 A4 인쇄
"""
from __future__ import annotations

import base64
import csv
import html
import io
from collections import OrderedDict

import numpy as np

import confidence
import population
import reasons
from stats import group_stats, stat_question  # noqa: F401

ATTR_LABEL = {"sex": "성별", "age_band": "연령대", "province": "시도", "region_group": "권역",
              "occupation_group": "직업군", "education_level": "학력", "marital_status": "혼인 상태",
              "family_group": "가구 형태", "occupation": "직업", "quota": "할당 집단"}


def esc(s) -> str:
    return html.escape("" if s is None else str(s))


def pct(x: float, d: int = 1) -> str:
    return f"{x * 100:.{d}f}%"

# ================= 자동 점검 =================
def pretest_checks(survey: dict, stats: dict, total: int | None = None) -> list[dict]:
    out = []
    for q in survey["questions"]:
        st = stats[q["id"]]
        tag = q.get("number") or q["id"]
        base = st["asked"]
        share = st.get("asked_share") if total else None
        if q.get("ask_if") and (base < 30 or (share is not None and share < 0.25)):
            msg = f"이 문항까지 오는 응답자가 {base:,}명" + (f"(전체의 {pct(share)})" if share is not None else "") + "입니다."
            if share is not None:
                msg += f" 본조사 200명이면 약 {round(200 * share)}명, 500명이면 약 {round(500 * share)}명이라 집단 비교가 가능한지 확인하세요."
            out.append({"q": tag, "kind": "분기 후 응답자 적음", "msg": msg})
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



def raw_csv(survey: dict, ans: dict, people, k: int = 1000, seed: int = 0) -> tuple[str, int]:
    """원자료 발췌 CSV(최대 k명, 무작위). 전원 원자료는 export-csv 명령으로."""
    n = people.n
    rng = np.random.default_rng([seed, 4242])
    rows = np.sort(rng.choice(n, size=min(k, n), replace=False))
    buf = io.StringIO()
    w = csv.writer(buf)
    pcols = ["sex", "age", "age_band", "province", "region_group", "occupation_group",
             "occupation", "education_level", "marital_status", "family_group"]
    qs = survey["questions"]
    w.writerow(["pid"] + pcols + [q.get("number", q["id"]) for q in qs])
    for r in rows:
        line = [int(people.idx[r])] + [people.get(c, int(r)) for c in pcols]
        for q in qs:
            a = ans[q["id"]][r]
            line.append(cell_text(q, a, ans, int(r)))
        w.writerow(line)
    return base64.b64encode(("\ufeff" + buf.getvalue()).encode("utf-8")).decode("ascii"), len(rows)


def cell_text(q: dict, a, ans: dict, r: int) -> str:
    t = q["type"]
    if t == "numeric":
        if np.isinf(a):
            return "해당없음"
        if np.isnan(a):
            return ""
        return f"{a:g}"
    a = int(a)
    if a == -2:
        return "해당없음"
    if a == -1:
        return ""
    if t == "multi":
        return ";".join(str(o["code"]) for bi, o in enumerate(q["options"]) if (a >> bi) & 1)
    if t == "open":
        th = q["rubric"]["themes"][a]
        e = int(ans[q["id"] + "__ex"][r])
        return (th.get("examples") or [th.get("label", "")])[e]
    return str(a)


def default_breakdown(filt: dict) -> list[str]:
    if filt.get("mode") != "expert":
        return ["sex", "age_band"]
    return ["quota", "age_band"] if filt.get("quotas") else ["age_band", "occupation_group"]




# ================= 지면(A4) 조판 보고서 =================
# 기존 ISHUTAR 결과보고서(RunReportPage + DocumentViewer)의 구성과 조판을 그대로 옮겼다.
# 표지 → 01 조사 개요 → 02 전반적인 조사결과 요약 → 03 세부 조사 결과 → 04 참고자료.
# 본문은 블록 단위로 만들고, 브라우저에서 블록 높이를 실측해 A4 지면에 채운다.

DATA_SOURCE = "NVIDIA Nemotron-Personas-Korea (CC BY 4.0)"
PRIORS_SOURCE = ("김지범 외. 한국종합사회조사(KGSS) 2003-2025 누적자료(public v2). 성균관대학교 동아시아학술원 서베이리서치센터. https://kgss.skku.edu / 통계청. 사회조사. 국가통계포털(KOSIS, kosis.kr). / 한국행정연구원. 사회통합실태조사. 국가통계포털(KOSIS, kosis.kr). / 통계청·한국행정연구원. 마이크로데이터통합서비스(MDIS) 원자료(사회조사 2023-2026, 사회통합실태조사 2025)로 계산한 문항 간 상관 요인.")
CENSUS = True  # 조건 해당자 전원 응답이면 표본오차 표기를 뺀다(build_html 이 정함)
DISCLAIMER = "실제 조사 사전 검증 도구 — 실제 조사를 대체하지 않음."
TYPE_LABEL = {"likert": "평가형 응답", "single": "단일 응답", "multi": "중복 응답",
              "numeric": "수치 응답", "open": "주관식 응답"}
PROFILE_AXES = ["sex", "age_band", "region_group", "education_level", "occupation_group",
                "family_group", "marital_status"]
MAIN_PROFILE_AXES = 3


def _num(x: float, whole: bool) -> str:
    return f"{x:,.0f}" if whole and float(x).is_integer() else f"{x:,.1f}"


def _qno(q: dict) -> str:
    return q.get("number") or q["id"]


def base_note(target: str, n, type_label: str = "", unit: str = "") -> str:
    """[Base: 대상, N=, 문항 유형, 단위] — 모든 수치의 분모를 밝힌다."""
    bits = [f"Base: {esc(target)}", f"N={n:,}" if isinstance(n, (int, np.integer)) else f"N={n if n is not None else '-'}"]
    if type_label:
        bits.append(esc(type_label))
    if unit:
        bits.append(f"단위 {esc(unit)}")
    return f'<p class="pr-base">[{", ".join(bits)}]</p>'


def bar_chart(items: list[tuple[str, int, float]], peak: float | None = None) -> str:
    """items: (라벨, 인원, 비율). 라이브러리 없이 CSS 막대(인쇄 안정)."""
    peak = peak or max([p for _, _, p in items] + [0.0001])
    rows = []
    for label, n, p in items:
        w = max(p / peak * 100, 0.6) if p > 0 else 0
        rows.append(f'<div class="pr-chart-row" title="{esc(label)}: {pct(p)} ({n}명)">'
                    f'<span class="pr-chart-label">{esc(label)}</span>'
                    f'<span class="pr-chart-track"><span class="pr-chart-fill" style="width:{w:.2f}%"></span></span>'
                    f'<span class="pr-chart-value">{pct(p)}<small>{int(round(n)):,}</small></span></div>')
    return '<div class="pr-chart">' + "".join(rows) + "</div>"


def section_head(number: str, title: str, lead: str) -> str:
    return (f'<p class="doc-label">{number} / {esc(title)}</p><h2>{esc(title)}</h2>'
            f'<p class="doc-summary-lead">{esc(lead)}</p>')


def _year_note(survey, ans, w, people, stats, by, quotas) -> str:
    """기준 연도 설명과, 인구만 2024 로 되돌렸을 때 보기 비율이 얼마나 다른지."""
    if not by:
        return "페르소나 원본(2024년 말 인구 구성)을 그대로 썼습니다."
    d = population.info(by)
    txt = f"인구 비율: {esc(d['label'])}, {esc(d['source'])}."
    if by != population.YEARS[0]:
        txt += (" 학력과 직업 구성은 통계청 사회조사(2023~2026), 취업 여부는 국가데이터처 고용동향에서 "
                "2024년 대비 변화만 옮겼습니다.")
    if quotas or by == population.YEARS[0]:
        return txt
    one, gaps = np.ones(people.n), []
    for q in survey["questions"]:
        if q["type"] == "likert" and stats[q["id"]].get("wn"):
            a, b = stats[q["id"]], stat_question(q, ans, one)
            gaps.append(max(abs(a["dist"][p] / a["wn"] - b["dist"][p] / b["wn"]) for p in a["points"]))
        elif q["type"] in ("single", "multi") and stats[q["id"]].get("answered"):
            a, b = stats[q["id"]]["props"], stat_question(q, ans, one)["props"]
            gaps.append(max(abs(a[c]["p"] - b[c]["p"]) for c in a))
    if gaps:
        txt += (f" 같은 응답을 2024년 말 인구로 집계한 것과 견주면 문항별로 가장 많이 달라진 보기가 평균 {100 * sum(gaps) / len(gaps):.2f}%p, "
                f"최대 {100 * max(gaps):.2f}%p 다릅니다.")
    return txt


def confidence_line(q: dict, st: dict, c: dict | None) -> str:
    """문항 아래 한 줄: 실제로 조사하면 나올 90% 범위 또는 판단 보류."""
    if not c or not st.get("answered"):
        return ""
    lab = confidence.LABEL[c["level"]]
    if c["q"] is None:
        return f'<p class="pr-stat-line"><strong>{lab}</strong> · {esc(c["why"])}. 비율을 그대로 인용하지 마십시오.</p>'
    if q["type"] == "likert":
        k = max(st["points"], key=lambda x: st["dist"][x])
        name, p = q["scale"].get("labels", {}).get(str(k), str(k)), st["dist"][k] / (st["n"] + st["dk_n"])
    else:
        code, v = max(st["props"].items(), key=lambda kv: kv[1]["p"])
        name, p = {int(o["code"]): o["label"] for o in q["options"]}[int(code)], v["p"]
    lo, hi = confidence.interval(p, c["q"])
    return (f'<p class="pr-stat-line"><strong>{lab}</strong> · 실제로 조사하면 ‘{esc(name)}’는 '
            f'{lo * 100:.0f}~{hi * 100:.0f}%로 예상(90% 범위) · {esc(c["why"])}</p>')


def dl(items: list[tuple[str, str]]) -> str:
    return '<dl class="pr-report-meta">' + "".join(
        f"<div><dt>{esc(k)}</dt><dd>{v}</dd></div>" for k, v in items) + "</dl>"


def headline_stat(q: dict, st: dict) -> tuple[str, str] | None:
    """요약의 KPI: 한 문항을 한 숫자로."""
    if not st.get("answered"):
        return None
    t = q["type"]
    if t == "likert" and st.get("mean") is not None:
        return f"{st['mean']:.2f}점", f"평균 · 상위 {pct(st['top2'], 0)}"
    if t in ("single", "multi"):
        lab = {int(o["code"]): o["label"] for o in q["options"]}
        c, v = max(st["props"].items(), key=lambda kv: kv[1]["p"])
        return pct(v["p"]), f"1위 · {lab[c]}"
    if t == "numeric" and st.get("median") is not None:
        return f"{_num(st['median'], st['whole'])}{q.get('unit', '')}", "중앙값"
    if t == "open":
        top = max(st["themes"].values(), key=lambda v: v["count"])
        return pct(top["count"] / st["wn"]) if st["wn"] else "-", f"1위 · {top['label']}"
    return None


def question_chart(q: dict, st: dict) -> str:
    t = q["type"]
    if t == "likert":
        sc = q["scale"]
        labels = sc.get("labels", {})
        total = st["n"] + st["dk_n"]
        items = [(f"{p}. {labels.get(str(p), p)}", st["dist"][p], st["dist"][p] / total if total else 0)
                 for p in st["points"]]
        if q.get("dk"):
            items.append((f"{q['dk']['code']}. {q['dk']['label']}", st["dk_n"], st["dk_n"] / total if total else 0))
        line = ""
        if st["mean"] is not None:
            k = "가장 높은 단계" if st.get("top_k") == 1 else "상위 두 단계"
            ci = "" if CENSUS else f' (±{st["moe"]:.2f})'
            line = (f'<p class="pr-stat-line">평균 {st["mean"]:.2f}점{ci} · {k} {pct(st["top2"])}'
                    + (f' · {esc(q["dk"]["label"])} {pct(st["dk_rate"])}' if q.get("dk") else "") + "</p>")
        return bar_chart(items, 1.0) + line
    if t in ("single", "multi"):
        items = [(o["label"], st["props"][int(o["code"])]["count"], st["props"][int(o["code"])]["p"])
                 for o in q["options"]]
        items.sort(key=lambda x: -x[2])  # 업계 관례: 비율 내림차순
        extra = f'<p class="pr-stat-line">1인 평균 {st["avg_selected"]:.1f}개 선택</p>' if t == "multi" and st.get("avg_selected") else ""
        return bar_chart(items, 1.0 if t == "single" else None) + extra
    if t == "numeric" and st["n"]:
        whole = st["whole"]
        u = esc(q.get("unit", ""))
        ci = "가중 평균" if CENSUS else f'±{_num(st["moe"], False)}'
        return (f'<div class="pr-kpi-grid">'
                f'<div class="pr-kpi"><span class="pr-kpi-q">평균</span><strong>{_num(st["mean"], False)}{u}</strong><span class="pr-kpi-caption">{ci}</span></div>'
                f'<div class="pr-kpi"><span class="pr-kpi-q">중앙값</span><strong>{_num(st["median"], whole)}{u}</strong><span class="pr-kpi-caption">사분위 {_num(st["p25"], whole)}~{_num(st["p75"], whole)}</span></div>'
                f'<div class="pr-kpi"><span class="pr-kpi-q">범위</span><strong>{_num(st["min"], whole)}~{_num(st["max"], whole)}</strong><span class="pr-kpi-caption">최소~최대</span></div></div>')
    if t == "open":
        tot = st["wn"] or 1
        items = sorted(((v["label"], v["count"], v["count"] / tot) for v in st["themes"].values()), key=lambda x: -x[2])
        quotes = "".join(f'<li>“{esc(e["text"])}”<small>— {esc(e["who"])}</small></li>'
                         for v in sorted(st["themes"].values(), key=lambda v: -v["count"]) for e in v["examples"][:1])
        return bar_chart(items) + (f'<div class="pr-report-perspective"><ul>{quotes}</ul></div>' if quotes else "")
    return ""


def crosstab_rows(q: dict, gs: list[dict]) -> list[tuple[str, int, str, bool]]:
    """(세그먼트, N, 결과, 낮은 N 여부)"""
    out = []
    lab = {int(o["code"]): o["label"] for o in q.get("options", [])}
    for g in gs:
        n = g.get("answered", 0)
        if q["type"] == "likert":
            ci = "" if CENSUS else f' ±{g["moe"]:.2f}'
            res = f'평균 {g["mean"]:.2f}{ci} · 상위 {pct(g["top2"], 0)}' if g.get("mean") is not None else "-"
        elif q["type"] in ("single", "multi"):
            top = sorted(g["props"].items(), key=lambda kv: -kv[1]["p"])[:3]
            res = ", ".join(f"{lab[c]} {pct(v['p'], 0)}" for c, v in top) if n else "-"
        elif q["type"] == "numeric":
            res = f'중앙값 {g["median"]:,.0f} · 평균 {g["mean"]:,.1f}' if g.get("mean") is not None else "-"
        else:
            continue
        out.append((str(g["group"]), n, res, n < 30))
    return out


def group_gap(q: dict, gs: list[dict]) -> float:
    """집단 간 차이 크기. 척도는 평균 점수 차, 선택형은 보기별 최대 %p 차."""
    gs = [g for g in gs if g.get("answered", 0) >= 10]
    if len(gs) < 2:
        return 0.0
    if q["type"] == "likert":
        ms = [g["mean"] for g in gs if g.get("mean") is not None]
        return (max(ms) - min(ms)) if len(ms) >= 2 else 0.0
    if q["type"] in ("single", "multi"):
        gap = 0.0
        for c in gs[0]["props"]:
            ps = [g["props"][c]["p"] for g in gs]
            gap = max(gap, max(ps) - min(ps))
        return gap
    return 0.0


def is_notable_gap(q: dict, gap: float) -> bool:
    return gap >= (0.3 if q["type"] == "likert" else 0.10 if q["type"] in ("single", "multi") else 1e18)


def crosstab_table(caption: str, rows: list[tuple[str, int, str, bool]]) -> str:
    body = "".join(f'<tr class="{"is-low-n" if low else ""}"><td>{esc(s)}</td><td>{n}</td><td>{esc(r)}</td></tr>'
                   for s, n, r, low in rows)
    return (f'<table class="pr-report-table"><caption>{esc(caption)}</caption>'
            f"<thead><tr><th>세그먼트</th><th>N</th><th>결과</th></tr></thead><tbody>{body}</tbody></table>")


CIRCLED = "①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮"


def ask_text(q: dict, qmap: dict) -> str:
    """분기 조건을 '문21 ①② 응답자' 처럼."""
    cond = q.get("ask_if") or {}
    conds = cond["all"] if "all" in cond else [cond]
    parts = []
    for c in conds:
        src = qmap.get(c.get("question"), {})
        codes = "".join(CIRCLED[int(v) - 1] if 0 < int(v) <= len(CIRCLED) else str(v) for v in c.get("in", []))
        parts.append(f"{_qno(src) if src else c.get('question')} {codes}")
    return " 그리고 ".join(parts) + " 응답자"


def _summary_items(items) -> str:
    out = []
    for it in items:
        if isinstance(it, dict):
            out.append(f"<li><strong>{esc(it.get('headline', ''))}</strong>"
                       + (f"<p>{esc(it['detail'])}</p>" if it.get("detail") else "") + "</li>")
        else:
            out.append(f"<li><strong>{esc(it)}</strong></li>")
    return '<ol class="pr-report-summary">' + "".join(out) + "</ol>"


CSS = """
:root{--paper:820px;--paper-h:1160px;--line:#deded9;--gold:#a77b2f;--lapis:#16306E;--cobalt:#1E45A0;--tile:#2B5BC7;--ink:#191b19}
*{box-sizing:border-box}html{scroll-behavior:smooth}
body{margin:0;background:#26282a;color:var(--ink);font:15px/1.6 Pretendard,"Pretendard Variable","Apple SD Gothic Neo","Malgun Gothic","Noto Sans KR",sans-serif;-webkit-font-smoothing:antialiased}
.report-toolbar{position:sticky;top:0;z-index:4;display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.6fr) minmax(0,1fr);gap:18px;align-items:center;padding:13px clamp(18px,4vw,40px);background:rgba(20,22,24,.96);border-bottom:1px solid rgba(255,255,255,.12);color:rgba(255,255,255,.72)}
.rt-left{display:flex;align-items:center;gap:12px}.rt-brand{color:#fff;font-size:.78rem;font-weight:700;letter-spacing:.1em}
.rt-doc{padding:3px 9px;border:1px solid rgba(255,255,255,.22);color:#d6b46f;font-family:ui-monospace,Consolas,monospace;font-size:.66rem}
.rt-title{margin:0;overflow:hidden;color:rgba(255,255,255,.58);font-size:.76rem;text-align:center;text-overflow:ellipsis;white-space:nowrap}
.rt-right{display:flex;align-items:center;justify-content:end;gap:14px}.rt-pages{font-family:ui-monospace,Consolas,monospace;font-size:.72rem}.rt-pages strong{color:#fff;font-weight:600}
.rt-right button,.rt-right a{padding:7px 14px;border:1px solid rgba(255,255,255,.26);background:none;color:rgba(255,255,255,.82);font:inherit;font-size:.72rem;cursor:pointer;text-decoration:none}
.rt-right button:hover,.rt-right a:hover{border-color:#d6b46f;color:#e2c17c}
.report-viewer{position:relative;display:grid;grid-template-columns:minmax(0,1fr);justify-items:center;gap:clamp(18px,3vw,34px);padding:clamp(24px,4vw,48px) clamp(14px,3vw,40px)}
.doc-page{position:relative;display:flex;flex-direction:column;width:min(100%,var(--paper));min-width:0;min-height:var(--paper-h);padding:clamp(38px,6vw,74px) clamp(26px,5.5vw,68px) 62px;background:#fff;box-shadow:0 18px 44px rgba(0,0,0,.34);scroll-margin-top:70px}
.doc-page-foot{position:absolute;left:clamp(26px,5.5vw,68px);right:clamp(26px,5.5vw,68px);bottom:26px;display:flex;justify-content:space-between;padding-top:12px;border-top:1px solid var(--line);color:#a9aba4;font-size:.62rem;letter-spacing:.04em}
.doc-page.is-cover{padding:0;background:linear-gradient(158deg,#16306e 0%,#101c3d 52%,#0a1226 100%);color:#f3f0e8}
.doc-page.is-cover .doc-page-foot{border-top-color:rgba(255,255,255,.18);color:rgba(255,255,255,.42)}
.doc-cover{display:flex;flex:1;flex-direction:column;padding:clamp(40px,6vw,74px) clamp(30px,5.5vw,68px) 74px}
.doc-cover-top{display:flex;align-items:center;gap:10px;color:rgba(255,255,255,.78);font-size:.82rem;font-weight:600;letter-spacing:.14em}
.doc-cover-top i{display:inline-block;width:12px;height:12px;background:#D9A441;transform:rotate(45deg)}
.doc-cover-serial{margin:auto 0 0;color:#d6b46f;font-family:ui-monospace,Consolas,monospace;font-size:.68rem;letter-spacing:.14em}
.doc-cover h1{margin:22px 0 0;font-size:clamp(1.9rem,4.6vw,2.8rem);font-weight:700;line-height:1.3;letter-spacing:-.03em;word-break:keep-all}
.doc-cover-lead{max-width:560px;margin:26px 0 0;color:rgba(243,240,232,.72);font-size:.88rem;line-height:1.85;word-break:keep-all}
.doc-cover-sim{display:inline-block;margin:22px 0 0;padding:6px 12px;border:1px solid rgba(217,164,65,.6);color:#e8c98a;font-size:.78rem;font-weight:600}
.doc-cover-rule{width:74px;height:2px;margin:40px 0 30px;background:#D9A441}
.doc-cover-meta{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:18px;margin:0}
.doc-cover-meta dt{color:rgba(255,255,255,.42);font-size:.61rem;letter-spacing:.1em}.doc-cover-meta dd{margin:7px 0 0;color:rgba(243,240,232,.9);font-size:.8rem;word-break:keep-all}
.doc-runhead{display:flex;gap:12px;margin:0 0 26px;padding-bottom:11px;border-bottom:1px solid var(--line);color:#a9aba4;font-size:.63rem;letter-spacing:.06em}.doc-runhead span{color:var(--gold)}
.doc-body{flex:1}.doc-block+.doc-block{margin-top:12px}.doc-block.gap{margin-top:28px}
.doc-measure{position:absolute;left:0;top:0;visibility:hidden;pointer-events:none;z-index:-1;min-height:0}
.doc-label{margin:0 0 14px;color:#a3a59e;font-size:.65rem;font-weight:600;letter-spacing:.12em}
.doc-page h2{margin:0 0 22px;font-size:clamp(1.25rem,2.4vw,1.7rem);font-weight:650;line-height:1.5;letter-spacing:-.03em;word-break:keep-all}
.doc-page h3{margin:0 0 6px;font-size:1rem;font-weight:650;line-height:1.5;letter-spacing:-.02em;word-break:keep-all}
.doc-page h3 b{color:var(--lapis);margin-right:4px}.doc-page h4{margin:0 0 8px;font-size:.95rem;font-weight:600}
.doc-summary-lead{margin:0;padding-bottom:26px;border-bottom:1px solid var(--line);color:#3f423d;font-size:1rem;line-height:1.8;word-break:keep-all}
.doc-sec{margin:0;padding:8px 12px;background:#f4f6fb;border-left:4px solid var(--lapis);color:var(--lapis);font-size:.9rem;font-weight:650}
.pr-base{margin:0 0 11px;color:#6f716c;font-size:.78rem;letter-spacing:.01em;font-variant-numeric:tabular-nums}
.pr-chart{display:grid;gap:5px}.pr-chart-row{display:grid;grid-template-columns:minmax(108px,230px) 1fr minmax(78px,auto);align-items:center;gap:12px}
.pr-chart-label{overflow:hidden;color:#2b2e29;font-size:.8rem;text-overflow:ellipsis;white-space:nowrap}
.pr-chart-track{height:15px;background:#edebe8}.pr-chart-fill{display:block;height:100%;background:linear-gradient(90deg,#16306E,#2B5BC7)}
.pr-chart-value{color:#16306E;font-size:.86rem;font-weight:700;font-variant-numeric:tabular-nums;text-align:right}.pr-chart-value small{margin-left:6px;color:#8d8f89;font-size:.72rem;font-weight:500}
.pr-chart-card{margin:0}.pr-chart-card figcaption{margin-bottom:11px;padding-bottom:7px;border-bottom:1px solid var(--line);font-size:.95rem;font-weight:700}
.pr-kpi-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px}
.pr-kpi{padding:11px 12px 10px;border:1px solid var(--line);background:#fafaf8}.pr-kpi-q{color:#a77b2f;font-size:.72rem;letter-spacing:.08em}
.pr-kpi strong{display:block;margin-top:4px;color:#16306E;font-size:1.3rem;font-weight:700;line-height:1.1;letter-spacing:-.028em;font-variant-numeric:tabular-nums}
.pr-kpi-caption{display:-webkit-box;margin-top:3px;overflow:hidden;color:#6f716c;font-size:.72rem;line-height:1.45;word-break:keep-all;-webkit-line-clamp:2;-webkit-box-orient:vertical}.pr-kpi p{display:-webkit-box;margin:7px 0 0;overflow:hidden;color:#4c4f47;font-size:.74rem;line-height:1.5;word-break:keep-all;-webkit-line-clamp:3;-webkit-box-orient:vertical}
.pr-stat-line{margin:11px 0 0;color:#16306E;font-size:.9rem;font-weight:700}
.pr-report-meta{display:grid;gap:10px;margin:0;font-size:.9rem}.pr-report-meta div{display:grid;grid-template-columns:150px 1fr;gap:14px}.pr-report-meta dt{color:#7b7d78}.pr-report-meta dd{margin:0;min-width:0;word-break:keep-all;overflow-wrap:anywhere}
.pr-report-table{width:100%;border-collapse:collapse;font-size:.76rem;font-variant-numeric:tabular-nums}.pr-report-table caption{margin-bottom:6px;text-align:left;font-weight:600}
.pr-report-table th,.pr-report-table td{padding:4px 8px;border:1px solid var(--line);text-align:left;vertical-align:top;word-break:keep-all}.pr-report-table thead th{color:#696b66;background:#f7f5ef}
.pr-report-table .is-low-n{color:#aaa;background:#f1f1ef}.pr-report-table td:nth-child(2){white-space:nowrap}
.pr-report-summary{list-style:none;padding:0;margin:0;display:grid;gap:16px;counter-reset:finding}.pr-report-summary>li{position:relative;padding-left:30px;font-size:.95rem;line-height:1.7;word-break:keep-all}
.pr-report-summary>li::before{position:absolute;left:0;top:2px;width:20px;height:20px;border-radius:50%;background:#16306E;color:#fff;content:counter(finding);counter-increment:finding;font-size:.66rem;line-height:20px;text-align:center}
.pr-report-summary p{margin:6px 0 0;color:#43463f;font-size:.92rem;line-height:1.78}
.pr-insight{padding:16px 18px;border-left:4px solid #16306E;background:#f6f8fc}.pr-insight header{display:flex;align-items:baseline;justify-content:space-between;gap:14px}.pr-insight header strong{font-size:1rem;word-break:keep-all}
.pr-confidence{flex-shrink:0;padding:3px 9px;font-size:.72rem;font-weight:700}.pr-confidence.is-high{background:#16306E;color:#fff}.pr-confidence.is-medium{background:#e4e7ec;color:#55585f}
.pr-insight p{margin:8px 0 0;color:#3f423c;font-size:.93rem;line-height:1.75;word-break:keep-all}.pr-insight-evidence{color:#6f716c!important;font-size:.78rem!important}
.pr-practical{margin:12px 0 0;padding:11px 14px;background:#fbf6ec;border-left:3px solid #D9A441;font-size:.92rem;line-height:1.72;word-break:keep-all}.pr-practical strong{display:block;margin-bottom:4px;color:#8b6728;font-size:.76rem;letter-spacing:.04em}
.pr-warn{padding:14px 16px;background:#fff6e5;border-left:4px solid #D9A441;font-size:.9rem;line-height:1.75;word-break:keep-all}.pr-warn strong{display:block;color:#8b6728}
.pr-report-question>p{margin:6px 0 0;color:#43463f;font-size:.9rem;line-height:1.75;word-break:keep-all}.pr-report-question>p.pr-base{margin:0 0 9px;color:#6f716c;font-size:.74rem;line-height:1.5}.pr-report-question>p+.pr-chart{margin-top:10px}
.pr-report-perspective ul{margin:12px 0 0;padding:0;list-style:none}.pr-report-perspective li{margin-top:10px;padding-left:13px;border-left:3px solid #d8d8d2;font-size:.9rem;line-height:1.7}.pr-report-perspective small{display:block;margin-top:2px;color:#858781;font-size:.76rem}
.rs-card{padding:13px 0 4px;border-top:1px solid var(--line)}.rs-card header{display:flex;align-items:baseline;justify-content:space-between;gap:16px}.rs-card header strong{font-size:.95rem;font-weight:650;line-height:1.5;word-break:keep-all}.rs-card header span{flex-shrink:0;color:#16306E;font-size:1.02rem;font-weight:700;font-variant-numeric:tabular-nums}
.rs-bar{height:7px;margin:7px 0 9px;background:#edebe8}.rs-bar i{display:block;height:100%;background:#2B5BC7}
.rs-who{margin:0 0 6px;color:#5f625c;font-size:.8rem;line-height:1.6;word-break:keep-all}
.rs-why{margin:0;padding-left:18px}.rs-why li{margin:3px 0;color:#2b2e29;font-size:.9rem;line-height:1.7;word-break:keep-all}
.rs-voice{margin:9px 0 0;padding:8px 14px;background:#f6f7fa}.rs-voice p{margin:0;color:#22251f;font-size:.88rem;line-height:1.7;word-break:keep-all}.rs-voice cite{display:block;margin-top:2px;color:#6f716c;font-size:.75rem;font-style:normal}
.doc-colophon{padding-top:22px;border-top:1px solid var(--line);color:#9a9c95;font-size:.71rem;line-height:1.75;word-break:keep-all}.doc-colophon p{margin:0 0 6px}.doc-colophon strong{color:#4f524d}.doc-colophon a{color:var(--cobalt)}
@media (max-width:900px){.report-toolbar{grid-template-columns:1fr auto}.rt-title{display:none}.pr-kpi-grid{grid-template-columns:1fr 1fr}
.pr-chart-row{grid-template-columns:minmax(70px,110px) 1fr auto}.pr-report-meta div{grid-template-columns:92px minmax(0,1fr)}.pr-report-table{font-size:.7rem}.pr-report-table td:nth-child(2){white-space:normal}.pr-report-table th,.pr-report-table td{padding:4px 5px}.doc-cover-meta{grid-template-columns:1fr}}
@media print{@page{size:820px 1160px;margin:0}html,body{background:#fff}.report-toolbar,.doc-measure,.no-print{display:none!important}
.report-viewer{gap:0;padding:0}.doc-page{width:820px;height:1160px;min-height:0;overflow:hidden;box-shadow:none;break-after:page;page-break-after:always}.doc-page:last-child{break-after:auto}
.doc-page.is-cover,.pr-chart-fill,.pr-chart-track,.pr-kpi,.pr-insight,.pr-practical,.pr-warn,.pr-confidence,.doc-sec,.rs-bar,.rs-bar i,.rs-voice,.pr-report-summary>li::before{-webkit-print-color-adjust:exact;print-color-adjust:exact}}
"""

# 블록 실측 → 지면 채우기 → 꼬리 균형. 기존 DocumentViewer 와 같은 규칙.
PAGER_JS = r"""
(function(){
  var blocks=[].slice.call(document.querySelectorAll('#doc-src > .doc-block'));
  var viewer=document.getElementById('viewer'), measure=document.getElementById('doc-measure');
  var foot=viewer.dataset.foot, head=viewer.dataset.head, badge=viewer.dataset.badge;
  function page(n,total){
    var a=document.createElement('article');a.className='doc-page';a.dataset.page=n;
    a.innerHTML='<p class="doc-runhead"><span>'+badge+'</span>'+head+'</p><div class="doc-body"></div>'+
      '<footer class="doc-page-foot"><span>'+foot+'</span><span class="pno"></span></footer>';return a;}
  function pack(){
    var cs=getComputedStyle(measure), cap=parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--paper-h'))
      -parseFloat(cs.paddingTop)-parseFloat(cs.paddingBottom)-60;
    var body=measure.querySelector('.doc-body');body.innerHTML='';
    blocks.forEach(function(b){body.appendChild(b.cloneNode(true));});
    var hs=[].map.call(body.children,function(n){var s=getComputedStyle(n);return n.getBoundingClientRect().height+parseFloat(s.marginTop||0)+parseFloat(s.marginBottom||0);});
    var pages=[];
    if(window.innerWidth<900||!(cap>200)){pages=[blocks.map(function(_,i){return i;})];}
    else{var cur=[],used=0;hs.forEach(function(h,i){
        // 제목·절머리 블록은 다음 블록과 떨어지지 않게(고아 제목 방지)
        var keep=0;for(var k=i;k+1<hs.length&&blocks[k].classList.contains('keep');k++)keep+=hs[k+1];
        if(cur.length&&used+h+keep>cap){pages.push(cur);cur=[];used=0;}cur.push(i);used+=h;});
      if(cur.length)pages.push(cur);
      var sum=function(a){return a.reduce(function(t,i){return t+hs[i];},0);},FLOOR=cap*.4;
      while(pages.length>1){var last=pages[pages.length-1],prev=pages[pages.length-2];
        if(sum(last)>=FLOOR||prev.length<2)break;var m=prev[prev.length-1];if(sum(prev)-hs[m]<FLOOR)break;prev.pop();last.unshift(m);}
      for(var q=0;q+1<pages.length;q++)while(pages[q].length>1&&blocks[pages[q][pages[q].length-1]].classList.contains('keep')&&sum(pages[q+1])+hs[pages[q][pages[q].length-1]]<=cap)pages[q+1].unshift(pages[q].pop());
      if(pages.length>1){var l=pages[pages.length-1],p=pages[pages.length-2];if(sum(l)<cap*.2&&sum(p)+sum(l)<=cap*1.15){[].push.apply(p,l);pages.pop();}}}
    [].slice.call(viewer.querySelectorAll('.doc-page:not(.is-cover):not(.doc-measure)')).forEach(function(n){n.remove();});
    var total=pages.length+1;
    pages.forEach(function(idx,pi){var pg=page(pi+2,total),b=pg.querySelector('.doc-body');
      idx.forEach(function(i){var node=blocks[i].cloneNode(true);if(b.children.length===0)node.classList.remove('gap');b.appendChild(node);});
      pg.querySelector('.pno').textContent=(pi+2)+' / '+total;viewer.insertBefore(pg,measure);});
    document.querySelector('.is-cover .pno').textContent='1 / '+total;document.getElementById('pg-total').textContent=total;track();
  }
  function track(){var nodes=[].slice.call(viewer.querySelectorAll('[data-page]')),line=window.innerHeight/3,act=nodes[0];
    nodes.forEach(function(n){if(n.getBoundingClientRect().top<=line)act=n;});if(act)document.getElementById('pg-cur').textContent=act.dataset.page;}
  pack();if(document.fonts&&document.fonts.ready)document.fonts.ready.then(pack);
  var t;window.addEventListener('resize',function(){clearTimeout(t);t=setTimeout(pack,150);});
  window.addEventListener('scroll',track,{passive:true});
})();
"""


def _cond_text(filt: dict) -> str:
    bits = [f"{ATTR_LABEL[k]} {'/'.join(filt[k])}" for k in (
        "sex", "age_band", "province", "region_group", "occupation_group", "education_level", "marital_status", "family_group") if filt.get(k)]
    if filt.get("age_min") is not None or filt.get("age_max") is not None:
        bits.append(f"만 {filt.get('age_min', 19)}~{filt.get('age_max', 99)}세")
    return ", ".join(bits)


def option_card(label: str, it: dict, r: dict | None, people) -> str:
    """보기 하나: 비중, 더 많이 고른 사람, 이유, 고른 페르소나의 말."""
    who = ""
    traits = [v for v, _g, _b in it["traits"] if not v.startswith("기타")]
    if traits:
        who = '<p class="rs-who">이 답이 더 많은 집단: ' + ", ".join(esc(v) for v in traits) + "</p>"
    body = ""
    if r:
        body = '<ul class="rs-why">' + "".join(f"<li>{esc(t)}</li>" for t in r["why"]) + "</ul>"
        for t, i in zip(r["voices"], it["people"]):
            body += f'<blockquote class="rs-voice"><p>“{esc(t)}”</p><cite>{esc(reasons.who(people, i))}</cite></blockquote>'
    p = "0.1% 미만" if 0 < it["p"] < 0.0005 else pct(it["p"])
    return (f'<section class="rs-card"><header><strong>{esc(label)}</strong><span>{p}</span></header>'
            f'<div class="rs-bar"><i style="width:{max(it["p"] * 100, 0.3):.1f}%"></i></div>{who}{body}</section>')


def build_reason_html(res: dict, why: dict, notes: dict | None = None) -> str:
    """기본 보고서: 문항마다 보기별 비중과 고른 이유. 01 핵심 → 02 문항별 결과와 이유 → 03 조사 안내."""
    notes = notes or {}
    survey, meta, filt = res["survey"], res["meta"], res.get("filters", {})
    ans, w, people = res["answers"], res["w"], res["people"]
    title, date, by = survey.get("title") or "설문", meta.get("created", "")[:10], meta.get("base_year")
    mode = filt.get("mode", "general")
    mode_txt = "질문지 대상 직업(직업명으로 근사)" if mode == "expert" else "일반 성인"
    target = (filt.get("expert_label") if mode == "expert" else None) or \
        ("만 19세 이상 성인 남녀" + (f" ({_cond_text(filt)})" if _cond_text(filt) else ""))
    info = reasons.build(survey, ans, people, w, meta.get("seed", 0))
    conf = confidence.assess(survey, people.n == confidence.NATIONAL and not filt.get("quotas"))
    qmap = {q["id"]: q for q in survey["questions"]}
    blocks: list[tuple[str, str]] = []

    def push(h, cls=""):
        blocks.append((cls, h))

    push(section_head("01", "핵심 결과", f"{target} {meta['n']:,}명의 가상 응답입니다."), "keep")
    push('<div class="pr-warn"><strong>실제 사람의 답이 아닙니다</strong>비율은 응답 규칙으로 계산한 값이고, 이유와 인용문은 그 보기를 고른 페르소나의 '
         "특징과 다른 답을 보고 AI가 쓴 글입니다. 설문을 하기 전에 반응을 미리 살펴보는 용도이며 논문·정책의 근거로 쓸 수 없습니다.</div>")
    if notes.get("summary"):
        push(_summary_items(notes["summary"]), "gap")

    push(section_head("02", "문항별 결과와 이유", "보기마다 고른 비율, 고른 이유, 그 보기를 고른 페르소나의 말을 함께 싣습니다. 많이 고른 보기부터 보여 줍니다."), "gap keep")
    sec, facts = None, []
    for q in survey["questions"]:
        if q.get("no_reason"):
            facts.append(q)
            continue
        if q.get("section") != sec:
            sec = q.get("section")
            name = next((x["title"] for x in survey.get("sections", []) if x["id"] == sec), None)
            if name:
                push(f'<p class="doc-sec">{esc(name)}</p>', "gap keep")
        st = stat_question(q, ans, w, people=people)
        base = f'<p class="pr-base">{esc(ask_text(q, qmap))}에게만 물음 · {st.get("answered", 0):,}명</p>' if q.get("ask_if") else ""
        multi = '<p class="pr-base">여러 개를 고를 수 있어 합이 100%를 넘습니다.</p>' if q["type"] == "multi" else ""
        push(f'<h3><b>{esc(_qno(q))}</b> {esc(q["text"])}</h3>{base}{multi}', "gap keep")
        if q["id"] not in info:
            push(question_chart(q, st))
            continue
        for code, it in sorted(info[q["id"]].items(), key=lambda t: -t[1]["p"]):
            if it["n"]:
                push(option_card(it["label"], it, why.get(q["id"], {}).get(code), people))

    push(section_head("03", "조사 안내", "응답자와 계산 방법, 결과를 믿을 수 있는 정도입니다."), "gap keep")
    cnt = {k: sum(conf[i]["level"] == k for i in info) for k in confidence.LABEL}
    rel = (f"문항 {len(info)}개 가운데 {cnt['same']}개는 같은 질문의 실제 조사가 있고, {cnt['similar']}개는 비슷한 질문만 있으며, "
           f"{cnt['none']}개는 견줄 실제 조사가 없습니다. 견줄 조사가 없는 문항의 비율은 인용하지 마십시오.")
    if mode == "expert":
        rel = "특정 직업만 고른 결과는 실제 조사와 대조한 적이 없습니다. 비율을 그대로 인용하지 말고, 어떤 이유가 나오는지를 보는 데 쓰십시오."
    rows = [("응답자", f"{esc(target)}, {meta['n']:,}명"),
            ("기준 연도", f"{by}년. 인구는 {population.info(by)['label']} 비율" if by else "2024년"),
            ("비율 계산", "통계청 분포에 맞춘 합성 페르소나에 문항별 응답 규칙을 적용해 한 사람씩 답을 정했습니다."),
            ("이유 작성", "보기마다 그 보기를 고른 페르소나를 모아 전체보다 많은 집단과 다른 문항의 답을 확인한 뒤 AI가 썼습니다. 이유마다 몇 명인지는 알 수 없어 적지 않았습니다."),
            ("인용문", "실제로 그 보기를 고른 페르소나의 나이·성별·지역·직업에 맞춰 쓴 가상의 말입니다."),
            ("신뢰 정도", rel)]
    if filt.get("quotas"):
        rows.insert(1, ("직군 비율", esc(", ".join(f"{x.get('label')} {float(x['share']) * 100:.0f}%" for x in filt["quotas"]))))
    push(dl(rows), "gap")
    for q in facts:
        push(f'<h3><b>{esc(_qno(q))}</b> {esc(q["text"])}</h3>', "gap keep")
        push(question_chart(q, stat_question(q, ans, w, people=people)))
    csv_b64, csv_n = raw_csv(survey, ans, people, seed=meta.get("seed", 0))
    push(f'<div class="doc-colophon"><p><strong>kosensus</strong> · {esc(date)} 발행 · 가상 설문 보고서 · 시드 {meta.get("seed")} · {esc(meta.get("version", ""))}</p>'
         f"<p>{DISCLAIMER}</p><p>데이터: {DATA_SOURCE}</p><p>응답 규칙 참고 자료: {PRIORS_SOURCE}</p>"
         f'<p class="no-print"><a download="kosensus_sample{csv_n}.csv" href="data:text/csv;base64,{csv_b64}">가상 응답 원자료 CSV 내려받기(무작위 {csv_n:,}명 발췌)</a></p></div>', "gap")
    return assemble(blocks, title, mode_txt, meta, target, date)


def build_html(res: dict, notes: dict | None = None) -> str:
    notes = notes or {}
    global CENSUS
    survey, meta = res["survey"], res["meta"]
    ans, w, people = res["answers"], res["w"], res["people"]
    CENSUS = meta.get("census", True)
    filt = res.get("filters", {})
    stats = {q["id"]: stat_question(q, ans, w, people=people) for q in survey["questions"]}
    national = people.n == confidence.NATIONAL or (not CENSUS and meta.get("pool_n") == confidence.NATIONAL)
    conf_by_q = confidence.assess(survey, national and not filt.get("quotas"))
    attrs = meta.get("breakdown") or default_breakdown(filt)
    qnotes = notes.get("questions", {})
    snotes = notes.get("sections", {})
    title = survey.get("title") or "설문"
    mode = filt.get("mode", "general")
    mode_txt = "질문지 대상 직업(직업명으로 근사)" if mode == "expert" else "일반 성인"
    date = meta.get("created", "")[:10]

    def cond_text():
        bits = []
        for k in ("sex", "age_band", "province", "region_group", "occupation_group",
                  "education_level", "marital_status", "family_group"):
            if filt.get(k):
                bits.append(f"{ATTR_LABEL[k]} {'/'.join(filt[k])}")
        if filt.get("age_min") is not None or filt.get("age_max") is not None:
            bits.append(f"만 {filt.get('age_min', 19)}~{filt.get('age_max', 99)}세")
        if filt.get("occupation_keywords"):
            bits.append("직업명 " + "·".join(filt["occupation_keywords"]))
        return ", ".join(bits)

    target = (filt.get("expert_label") if mode == "expert" else None) or \
        ("만 19세 이상 성인 남녀" + (f" ({cond_text()})" if cond_text() else ""))
    blocks: list[tuple[str, str]] = []  # (클래스, html)

    def push(html_: str, cls: str = ""):
        blocks.append((cls, html_))

    # ---------- 01 조사 개요 ----------
    push(section_head("01", "조사 개요", "조사 설계와 응답자 구성입니다. 모든 수치는 아래 조건에서 만든 가상 응답으로 산출되었습니다."), "keep")
    push('<div class="pr-warn"><strong>가상 응답 보고서입니다</strong>'
         '통계청 분포에 맞춘 합성 페르소나에 Claude 가 문항별로 정한 응답 규칙을 적용해 만든 결과입니다. '
         '실제 조사를 대신할 수 없으며 논문·정책의 근거 자료로 쓰면 안 됩니다. 문항 점검, 응답 분포 예상, 분석 계획 수립 같은 예비조사 용도로 쓰세요.'
         + (" 응답자는 직업명이 비슷한 페르소나로 근사한 것이라 실제 그 직업 집단과 소속·경력 구성이 다를 수 있습니다." if mode == "expert" else "")
         + "</div>")
    quotas = filt.get("quotas") or []
    weighted = not np.allclose(w, w[0])
    by = meta.get("base_year")
    how = "조건 해당자 전원 응답(전수)" if CENSUS else "무작위 추출 표본"
    if quotas:
        how += ", 직군 할당 비율에 맞춘 가중치 적용"
    design = [("조사 방법", f"합성 페르소나 가상 응답 시뮬레이션 — {how}"),
              ("조사 대상", esc(target)),
              ("응답자 유형", esc(mode_txt)),
              ("기준 연도", f"{by}년. 인구는 {population.info(by)['label']} 비율, 참고한 실제 조사와 사건은 {by}년까지" if by else "2024년(페르소나 원본)"),
              ("응답자 수", f"{meta['n']:,}명" + (" (조건에 맞는 페르소나 전원)" if CENSUS else f" (조건에 맞는 페르소나 {meta['pool_n']:,}명 중)")),
              ("문항 수", f"{len(survey['questions'])}개"),
              ("조사 일시", esc(meta.get("created", "")))]
    if cond_text() and mode == "expert":
        design.insert(2, ("추출 조건", esc(cond_text())))
    if quotas:
        design.insert(3, ("할당", esc(", ".join(f"{q.get('label')} {float(q['share']) * 100:.0f}%" for q in quotas))))
    design += [("응답 규칙", "Claude 가 문항별로 작성(기본 분포·집단별 가감·앞 문항 연관·공통 성향 요인)"),
               ("재현 정보", f"시드 {meta['seed']} · kosensus {esc(meta.get('version', ''))}")]
    push("<h3>조사 설계</h3>" + dl(design), "gap")
    push("<h3>응답자 특성</h3>" + base_note("전체 응답자", meta["n"], "단일 응답", "%"), "gap keep")
    axes = (["quota"] if quotas else []) + PROFILE_AXES
    has_filter = any(k not in ("mode", "expert_label", "note", "base_year") and v for k, v in filt.items())
    pool_dist = meta.get("pool_dist") or {}
    for i, axis in enumerate(axes):
        codes, values = people.attr(axis)
        ok = codes >= 0
        cnt = np.bincount(codes[ok], minlength=len(values))
        wsum = np.bincount(codes[ok], weights=w[ok], minlength=len(values))
        counts = {values[c]: int(cnt[c]) for c in range(len(values)) if cnt[c] > 0}
        wshare = {values[c]: wsum[c] / wsum.sum() for c in range(len(values)) if cnt[c] > 0}
        items = sorted(counts.items(), key=lambda t: -t[1])
        if axis == "age_band":
            from personas import AGE_BANDS
            items = sorted(items, key=lambda t: AGE_BANDS.index(t[0]))
        if len(items) > 10:
            rest = sum(k for _, k in items[9:])
            items = items[:9] + [("그 외", rest)]
        if i == MAIN_PROFILE_AXES + (1 if axes[0] == "quota" else 0):
            push("<h3>배경 변수</h3>", "gap keep")
        n = people.n
        chart = bar_chart([(str(v), k, wshare[v] if (weighted and v in wshare) else k / n) for v, k in items])
        push(f'<figure class="pr-chart-card"><figcaption>{ATTR_LABEL.get(axis, axis)}</figcaption>{chart}</figure>')
        pdist = pool_dist.get(axis)
        if pdist and has_filter:  # 조건이 없으면 응답자 = 전국이라 비교표가 같은 숫자
            trs = "".join(f"<tr><td>{esc(v)}</td><td>{pct(wshare[v] if weighted else k / n)}</td><td>{pct(pdist.get(str(v), 0))}</td></tr>"
                          for v, k in items if v != "그 외")
            push(f'<table class="pr-report-table"><caption>{ATTR_LABEL.get(axis, axis)} · 응답자 대비 전국 성인</caption>'
                 f"<thead><tr><th>구분</th><th>응답자</th><th>전국 성인(100만 명)</th></tr></thead><tbody>{trs}</tbody></table>")

    # ---------- 02 요약 ----------
    push(section_head("02", "전반적인 조사결과 요약", "전체 문항을 관통하는 핵심 발견과 대표 수치입니다."), "gap keep")
    summary = notes.get("summary") or auto_summary(survey, stats)
    push("<h3>핵심 발견</h3>" + _summary_items(summary)
         + ("" if notes.get("summary") else '<p class="pr-base">자동 요약(해석 메모 없음)</p>'), "gap")
    kpis = []
    for q in survey["questions"]:
        hs = headline_stat(q, stats[q["id"]])
        if hs:
            kpis.append(f'<div class="pr-kpi"><span class="pr-kpi-q">{esc(_qno(q))}</span><strong>{esc(hs[0])}</strong>'
                        f'<span class="pr-kpi-caption">{esc(hs[1])}</span><p>{esc(q["text"][:60])}{"…" if len(q["text"]) > 60 else ""}</p></div>')
    push("<h3>문항별 대표 수치</h3>", "gap keep")
    for i in range(0, len(kpis), 8):  # 8개씩(두 줄) 끊어 지면에 흘린다
        push('<div class="pr-kpi-grid">' + "".join(kpis[i:i + 8]) + "</div>")
    if notes.get("insights"):
        push("<h3>문항을 가로지르는 패턴</h3>", "gap keep")
        for ins in notes["insights"]:
            conf = str(ins.get("confidence", "MEDIUM")).upper()
            ev = ins.get("evidence") or []
            push(f'<article class="pr-insight"><header><strong>{esc(ins.get("title", ""))}</strong>'
                 f'<span class="pr-confidence is-{"high" if conf == "HIGH" else "medium"}">{"근거 강함" if conf == "HIGH" else "근거 보통"}</span></header>'
                 f'<p>{esc(ins.get("body", ""))}</p>'
                 + (f'<p class="pr-insight-evidence">근거 문항 · {esc(", ".join(map(str, ev)))}</p>' if ev else "")
                 + "</article>")
    cnt = {k: sum(c["level"] == k for c in conf_by_q.values()) for k in confidence.LABEL}
    push("<h3>결과를 얼마나 믿을 수 있나</h3>" + dl([
        ("근거 강함", f"{cnt['same']}문항. 같은 질문의 실제 조사 결과가 있습니다."),
        ("근거 보통", f"{cnt['similar']}문항. 비슷한 질문의 실제 조사만 있어 예상 범위가 넓습니다."),
        ("판단 보류", f"{cnt['none']}문항. 견줄 실제 조사가 없어 오차를 말할 수 없습니다. 실제 조사로 확인이 필요합니다."),
    ]), "gap keep")
    checks = pretest_checks(survey, stats, meta["n"]) + list(notes.get("pretest", []))
    push("<h3>예비조사 문항 점검</h3>" + base_note("가상 응답 기준", meta["n"], "자동 점검 + 검토 의견"), "gap keep")
    if checks:
        for i in range(0, len(checks), 6):
            trs = "".join(f'<tr><td>{esc(c.get("q", "-"))}</td><td>{esc(c.get("kind", "검토 의견"))}</td><td>{esc(c.get("msg", ""))}</td></tr>'
                          for c in checks[i:i + 6])
            push(f'<table class="pr-report-table"><thead><tr><th>문항</th><th>유형</th><th>내용</th></tr></thead><tbody>{trs}</tbody></table>')
    else:
        push("<p>자동 점검에서 걸린 문항이 없습니다.</p>")
    if notes.get("implications"):
        push(f'<h3>시사점 및 제언</h3><p class="pr-report-question" style="white-space:pre-line;margin:0">{esc(notes["implications"])}</p>', "gap")

    # ---------- 03 세부 결과 ----------
    push(section_head("03", "세부 조사 결과", "문항별 응답 분포와 집단 간 차이입니다. 차이가 큰 집단 비교만 여기에 싣고 나머지는 04 참고자료에 둡니다."), "gap keep")
    sec_title = OrderedDict((s["id"], s["title"]) for s in survey.get("sections", []))
    qmap = {q["id"]: q for q in survey["questions"]}
    rest_tables: list[tuple[dict, list[tuple[str, list]]]] = []
    cur_sec = None
    for q in survey["questions"]:
        st = stats[q["id"]]
        if q.get("section") != cur_sec:
            cur_sec = q.get("section")
            if cur_sec in sec_title:
                push(f'<p class="doc-sec">{esc(sec_title[cur_sec])}</p>'
                     + (f'<p class="pr-report-question" style="margin:10px 0 0;font-size:.9rem;color:#43463f;line-height:1.75">{esc(snotes[cur_sec])}</p>' if snotes.get(cur_sec) else ""),
                     "gap keep")
        note = qnotes.get(q["id"])
        interp, notable = (note.get("text"), note.get("notable")) if isinstance(note, dict) else (note, None)
        target_q = "전체 응답자" if not q.get("ask_if") else "분기 해당자(" + ask_text(q, qmap) + ")"
        unit = "%" if q["type"] in ("single", "multi", "open", "likert") else q.get("unit", "")
        body = (f'<section class="pr-report-question"><h3><b>{esc(_qno(q))}</b>{esc(q["text"])}</h3>'
                + base_note(target_q, st["answered"], TYPE_LABEL[q["type"]], unit)
                + (f"<p>{esc(interp)}</p>" if interp else "")
                + question_chart(q, st)
                + confidence_line(q, st, conf_by_q.get(q["id"]))
                + (f'<p class="pr-practical"><strong>주목할 점</strong>{esc(notable)}</p>' if notable else "")
                + "</section>")
        push(body, "gap")
        if q["type"] == "open":
            continue
        shown, rest = [], []
        for attr in attrs:
            gs = [g for g in group_stats(q, ans, w, people, attr) if g.get("answered", 0) > 0]
            if len(gs) < 2:
                continue
            (shown if is_notable_gap(q, group_gap(q, gs)) else rest).append((attr, crosstab_rows(q, gs)))
        for attr, crow in shown:
            gap = group_gap(q, [g for g in group_stats(q, ans, w, people, attr) if g.get("answered", 0) > 0])
            cap = f"{ATTR_LABEL.get(attr, attr)} · 집단 간 차이 " + (f"{gap:.2f}점" if q["type"] == "likert" else f"{gap * 100:.0f}%p")
            push(crosstab_table(cap, crow))
        if rest:
            rest_tables.append((q, rest))

    # ---------- 04 참고자료 ----------
    push(section_head("04", "참고자료", "용어 정의와 방법론, 전체 교차 분석표입니다."), "gap keep")
    push("<h3>주요 용어 안내</h3>" + dl([
        ("Base", "해당 문항에 응답한 대상과 응답자 수입니다. 분기 문항은 응답 대상이 줄어듭니다."),
        ("단일 응답", "보기 중 1개만 선택해 합계가 100%가 됩니다."),
        ("중복 응답", "보기를 1개 이상 선택할 수 있어 합계가 100%를 넘을 수 있습니다. 단일 응답 수치와 직접 비교할 수 없습니다."),
        ("평가형 응답", "척도 문항의 응답 분포와 평균 점수입니다. '판단하기 어렵다' 같은 척도 밖 보기는 평균에서 뺍니다."),
        ("상위 응답", "5점 척도는 상위 두 단계(그렇다+매우 그렇다), 3점 이하 척도는 가장 높은 단계의 비율입니다."),
        ("비율(%)", "반올림 처리하여 합계가 100이 되지 않을 수 있습니다."),
        ("낮은 N", "표에서 흐리게 표시된 행은 응답자가 30명 미만이라 해석에 주의가 필요합니다."),
        ("가상 응답", "합성 페르소나에 응답 규칙을 적용해 계산한 응답입니다. 실제 사람의 응답이 아닙니다."),
        ("전수 응답", "조건에 맞는 페르소나 전원이 응답합니다. 모든 항목을 '전체'로 두면 통계청 분포에 맞춘 만 19세 이상 성인 100만 명입니다."),
        ("가중치", "페르소나 한 사람을 몇 명으로 셀지 정한 값입니다. 기준 연도의 성별·연령·시도 인구 비율과 학력·취업·직업 변화에 맞추고, 직군 할당이 있으면 할당 비율도 맞춥니다. 비율·평균은 가중 결과이고 N은 페르소나 수입니다."),
    ]), "gap")
    push("<h3>방법론</h3>" + dl([
        ("응답자", (f"조건에 맞는 페르소나 {meta['n']:,}명 전원" if CENSUS else
                   f"조건에 맞는 페르소나 {meta['pool_n']:,}명 중 {meta['n']:,}명을 시드 {meta['seed']}로 무작위 추출")
         + (". 직군 할당 비율에 맞도록 집단별 가중치를 적용(비율·평균은 가중, 인원 N은 실제 수)" if quotas else "")),
        ("응답 생성", "Claude 가 문항마다 응답 규칙을 정하고, 스크립트가 각 페르소나에 계산으로 적용했습니다. 응답 생성 단계에서는 AI 를 부르지 않으며, 같은 설문·조건·시드면 같은 결과가 나옵니다."),
        ("오차", "조건 해당자 전원이 응답한 전수 결과라 표본오차가 없습니다. 결과의 불확실성은 응답 규칙(추정)에서 옵니다." if CENSUS
         else "95% 정규근사 신뢰구간. 가상 표본 안의 흔들림만 나타내며 실제 모집단 추정 오차가 아닙니다."),
        ("예상 오차", "문항 아래의 90% 범위는 실제 조사 자료로 정했습니다. 같은 질문은 이전 조사와 다음 조사의 차이, 비슷한 질문은 정답을 가린 시험의 오차에서 구했습니다. 전국 성인 전체 비율에만 해당하고 집단별 값에는 적용되지 않습니다."),
        ("기준 연도", _year_note(survey, ans, w, people, stats, by, bool(quotas))),
        ("집단 차이 표시", "척도 평균 0.3점 이상, 선택 비율 10%p 이상 차이 나는 집단 비교만 03 장에 싣습니다(유의성 검정 아님)."),
        ("한계", "응답 규칙은 공개 통계와 상식에 기댄 추정입니다. 페르소나는 만 19세 이상 일반 성인 합성 인구로, 소속·경력·담당 업무 정보가 없습니다."),
        ("데이터 출처", f'{DATA_SOURCE}, <a href="https://huggingface.co/datasets/nvidia/Nemotron-Personas-Korea">huggingface.co/datasets/nvidia/Nemotron-Personas-Korea</a>'),
        ("응답 규칙 참고 자료", "성별·연령 차이의 방향과 크기는 비슷한 실제 설문 문항의 집계 분포를 참고했습니다. "
         + PRIORS_SOURCE),
    ]), "gap")
    if rest_tables:
        push("<h3>전체 교차 분석표</h3>", "gap keep")
        for q, rest in rest_tables:
            rows_html = ""
            for attr, crow in rest:
                for j, (s_, n_, r_, low) in enumerate(crow):
                    lab = esc(ATTR_LABEL.get(attr, attr)) if j == 0 else ""
                    rows_html += f'<tr class="{"is-low-n" if low else ""}"><td>{lab}</td><td>{esc(s_)}</td><td>{n_}</td><td>{esc(r_)}</td></tr>'
            push(f'<table class="pr-report-table"><caption>{esc(_qno(q))}. {esc(q["text"][:70])}</caption>'
                 f"<thead><tr><th>구분</th><th>세그먼트</th><th>N</th><th>결과</th></tr></thead><tbody>{rows_html}</tbody></table>")
    csv_b64, csv_n = raw_csv(survey, ans, people, seed=meta.get("seed", 0))
    fname = f'kosensus_{meta.get("seed")}_sample{csv_n}.csv'
    push(f'<div class="doc-colophon"><p><strong>kosensus</strong> · {esc(date)} 발행 · 가상 설문 보고서</p>'
         f"<p>{DISCLAIMER}</p><p>데이터: {DATA_SOURCE}</p>"
         f'<p class="no-print"><a download="{fname}" href="data:text/csv;base64,{csv_b64}">가상 응답 원자료 CSV 내려받기(무작위 {csv_n:,}명 발췌)</a></p></div>', "gap")

    return assemble(blocks, title, mode_txt, meta, target, date)


def assemble(blocks, title, mode_txt, meta, target, date) -> str:
    foot = esc(f"kosensus · {title}")
    head_title = esc(title)
    badge = "가상 설문"
    src = "".join(f'<div class="doc-block {cls}">{h}</div>' for cls, h in blocks)
    cover_meta = (f"<div><dt>응답자 수</dt><dd>N={meta['n']:,}</dd></div>"
                  f"<div><dt>대상</dt><dd>{esc(target)}</dd></div>"
                  f"<div><dt>조사일</dt><dd>{esc(date)}</dd></div>")
    return (
        '<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{head_title} — kosensus 가상 설문 보고서</title>"
        '<link rel="stylesheet" href="https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/static/pretendard.min.css">'
        f"<style>{CSS}</style></head><body>"
        '<div class="report-toolbar"><div class="rt-left"><span class="rt-brand">KOSENSUS</span>'
        f'<span class="rt-doc">{badge}</span></div><p class="rt-title">{head_title}</p>'
        '<div class="rt-right"><span class="rt-pages"><strong id="pg-cur">1</strong> / <span id="pg-total">-</span></span>'
        '<button type="button" onclick="window.print()">PDF로 저장</button></div></div>'
        f'<div class="report-viewer" id="viewer" data-foot="{foot}" data-head="{head_title}" data-badge="{badge}">'
        '<article class="doc-page is-cover" data-page="1"><div class="doc-cover">'
        '<div class="doc-cover-top"><i></i><span>KOSENSUS</span></div>'
        f'<p class="doc-cover-serial">PERSONA SURVEY SIMULATION · {esc(mode_txt)}</p>'
        f"<h1>{head_title}</h1>"
        '<p class="doc-cover-lead">한국인 합성 페르소나 100만 명 가운데 표지에 적힌 조건으로 뽑은 응답자의 가상 응답을 집계한 보고서입니다. '
        "모든 수치는 이 조건에서 산출되었습니다.</p>"
        '<p class="doc-cover-sim">실제 응답이 아닌 가상 응답 · 예비조사용</p>'
        f'<div class="doc-cover-rule"></div><dl class="doc-cover-meta">{cover_meta}</dl></div>'
        f'<footer class="doc-page-foot"><span>{foot}</span><span class="pno">1</span></footer></article>'
        # 스크립트가 꺼진 환경에서도 읽히도록 본문을 한 장에 먼저 둔다(스크립트가 지면으로 다시 나눈다)
        f'<article class="doc-page" data-page="2"><p class="doc-runhead"><span>{badge}</span>{head_title}</p>'
        f'<div class="doc-body" id="doc-src">{src}</div>'
        f'<footer class="doc-page-foot"><span>{foot}</span><span class="pno"></span></footer></article>'
        '<article class="doc-page doc-measure" id="doc-measure" aria-hidden="true"><div class="doc-body"></div></article>'
        "</div>"
        "<script>(function(){var s=document.getElementById('doc-src');var keep=document.createElement('div');"
        "keep.id='doc-src';keep.hidden=true;keep.innerHTML=s.innerHTML;document.body.appendChild(keep);"
        "s.closest('.doc-page').remove();})();</script>"
        f"<script>{PAGER_JS}</script></body></html>")
