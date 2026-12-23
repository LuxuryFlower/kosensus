"""kosensus 명령줄 도구. 파이썬 3.9 이상 + numpy.

  python kosensus.py selector [--text]                       # 응답자 조건 선택 화면(인원 표시)
  python kosensus.py parse-selection --text "지역: 서울 · 성별: 여자" --out filters.json
  python kosensus.py options  [--filters f.json] [--search 토목,건설]
  python kosensus.py validate --survey survey.json
  python kosensus.py priors   --survey survey.json [--k 5]          # 비슷한 실제 설문(KGSS·통계청)의 성별·연령별 응답
  python kosensus.py check    --survey survey.json [--filters f.json]   # 10만 명으로 빠르게: 의도한 비율·집단 차이 확인
  python kosensus.py merge    --surveys a.json b.json --out survey.json # 따로 두 번 쓴 규칙을 평균(흔들림 줄이기)
  python kosensus.py run      --survey survey.json --filters f.json --seed 1 --out 결과폴더   # 조건 해당자 전원
  python kosensus.py stats    --results 결과폴더/results.json
  python kosensus.py reasons  --results 결과폴더/results.json --out brief.txt     # 보기별 '왜 골랐나' 재료. --check reasons.txt 로 검사
  python kosensus.py report   --results 결과폴더/results.json --reasons reasons.txt [--notes notes.json] --out report.html
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from personas import DIMENSIONS, PersonaPool  # noqa: E402
from simulate import lint, validate  # noqa: E402
import numpy as np  # noqa: E402
import report as rep  # noqa: E402
from engine import PersonaArrays, select_np, simulate_all  # noqa: E402
from stats import group_stats, stat_question  # noqa: E402
import population as pop
import selector as sel  # noqa: E402

VERSION = "0.8.0"


def _load(path):
    if not path:
        return {}
    return json.loads(Path(path).read_text(encoding="utf-8"))


def cmd_options(a):
    pool = PersonaPool()
    filters = _load(a.filters)
    idx = pool.select(filters)
    out = {"pool_n": len(idx), "dimensions": {}}
    for key, label in DIMENSIONS.items():
        top = 25 if key == "province" else None
        out["dimensions"][key] = {"label": label, "values": pool.breakdown(idx, key, top)}
    out["occupation_top"] = pool.breakdown(idx, "occupation", 30)
    if a.search:
        kws = [k.strip() for k in a.search.split(",") if k.strip()]
        hits, total = pool.occupation_search(kws, idx)
        out["occupation_search"] = {"keywords": kws, "total": total, "matches": hits}
    print(json.dumps(out, ensure_ascii=False, indent=1))


def cmd_selector(a):
    pool = PersonaPool()
    print(sel.build_text(pool) if a.text else sel.build_form(pool))


def cmd_parse_selection(a):
    filters = sel.parse_answer(a.text)
    if filters.get("mode") != "expert":
        errs = PersonaPool().check_filters(filters)
        if errs:
            print("오류: " + "\n".join(errs))
            sys.exit(1)
    if a.out:
        Path(a.out).write_text(json.dumps(filters, ensure_ascii=False, indent=1), encoding="utf-8")
    pool = PersonaPool()
    n = len(select_np(pool, filters)) if filters.get("mode") != "expert" else None
    print(json.dumps({"filters": filters, "respondents": n}, ensure_ascii=False))


def cmd_validate(a):
    errs = validate(_load(a.survey))
    if errs:
        print("문제 " + str(len(errs)) + "건:\n- " + "\n- ".join(errs))
        sys.exit(1)
    warns = lint(_load(a.survey))
    if warns:
        print("경고 " + str(len(warns)) + "건 (정확도에 영향, 고치거나 근거를 적을 것):\n- " + "\n- ".join(warns))
    print("OK: 설문 정의에 문제 없음")


def _pool_dist(pool, year) -> dict:
    """전국(100만 명) 분포. 보고서의 '응답자 대비 전국 성인' 비교용."""
    pw = pop.pool_weights(pool, year)
    out = {}
    for key in ("sex", "age_band", "region_group", "education_level", "occupation_group",
                "family_group", "marital_status"):
        col = np.frombuffer(pool.cols[key], dtype=np.uint16 if pool.cols[key].typecode == "H" else np.uint8)
        cnt = np.bincount(col, weights=pw, minlength=len(pool.values[key]))
        out[key] = {v: float(cnt[i]) / pool.n for i, v in enumerate(pool.values[key])}
    return out


def load_results(path):
    """results.json + answers.npz -> 보고서·집계용 묶음."""
    path = Path(path)
    res = _load(path)
    z = np.load(path.with_name("answers.npz"))
    pool = PersonaPool()
    people = PersonaArrays(pool, z["idx"])
    quotas = (res.get("filters") or {}).get("quotas") or []
    if quotas:
        people.set_quotas(quotas)
    res["people"] = people
    res["w"] = z["w"]
    res["answers"] = {k[2:]: z[k] for k in z.files if k.startswith("a_")}
    return res


def cmd_run(a):
    survey = _load(a.survey)
    filters = _load(a.filters)
    errs = validate(survey)
    if errs:
        print("설문 정의 오류:\n- " + "\n- ".join(errs))
        sys.exit(1)
    t0 = time.time()
    pool = PersonaPool()
    idx = select_np(pool, filters)
    pool_n = len(idx)
    if pool_n == 0:
        raise ValueError("조건에 맞는 페르소나가 0명입니다. 조건을 넓혀 주세요.")
    census = not a.n or a.n >= pool_n
    if not census:  # 개발·시험용: 일부만 뽑기
        rng = np.random.default_rng([a.seed, 7])
        idx = np.sort(rng.choice(idx, size=a.n, replace=False))
    people = PersonaArrays(pool, idx)
    quotas = filters.get("quotas") or []
    year = pop.base_year(filters)
    survey["year"] = year  # 보고서의 예상 오차도 같은 연도를 기준으로 본다
    w = pop.respondent_weights(people, year, quotas)
    if quotas:  # 어느 할당에도 들지 않는 사람은 뺀다
        keep = w > 0
        idx = idx[keep]
        people = PersonaArrays(pool, idx)
        w = pop.respondent_weights(people, year, quotas)
    answers = simulate_all(survey, people, a.seed, w, pop.fit_weights(survey, people, year, quotas))
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(out / "answers.npz", idx=idx.astype(np.int32), w=w,
                        **{"a_" + k: v for k, v in answers.items()})
    meta = {"version": VERSION, "seed": a.seed, "n": int(people.n), "pool_n": int(pool_n), "census": census,
            "base_year": year, "pool_dist": _pool_dist(pool, year), "created": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "breakdown": [b for b in (a.breakdown or "").split(",") if b] or None}
    (out / "results.json").write_text(json.dumps({"meta": meta, "filters": filters, "survey": survey},
                                                 ensure_ascii=False), encoding="utf-8")
    for qi, qt in enumerate(quotas):
        print(f"  할당 {qt.get('label')}: {int((people.codes['quota'] == qi).sum()):,}명, 목표 비율 {float(qt['share']) * 100:.0f}% (가중치로 맞춤)")
    kind = "전원(전수)" if census else f"{pool_n:,}명 중 무작위"
    print(f"기준 연도 {year} (인구: {pop.info(year)['label']})")
    print(f"OK: {people.n:,}명 가상 응답 생성 [{kind}], {time.time() - t0:.1f}초 -> {out / 'results.json'}")


def cmd_priors(a):
    import priors
    year = a.year or pop.base_year(_load(a.filters))
    print(f"기준 연도 {year}: 그 뒤에 나온 조사는 빼고 찾았습니다.\n")
    print(priors.report(_load(a.survey), a.file, a.k, year))


def cmd_check(a):
    """10만 명 표본으로 빠르게 돌려 rubric 이 의도대로 나오는지 본다(보고서용 아님)."""
    survey = _load(a.survey)
    errs = validate(survey)
    if errs:
        print("설문 정의 오류:\n- " + "\n- ".join(errs))
        sys.exit(1)
    pool = PersonaPool()
    filters = _load(a.filters) if a.filters else {}
    idx = select_np(pool, filters)
    rng = np.random.default_rng([a.seed, 7])
    if len(idx) > a.n:
        idx = np.sort(rng.choice(idx, size=a.n, replace=False))
    people = PersonaArrays(pool, idx)
    year = pop.base_year(filters)
    pw = pop.respondent_weights(people, year)
    ans = simulate_all(survey, people, a.seed, pw, pop.fit_weights(survey, people, year))
    sc, sv = people.attr("sex")
    ac, av = people.attr("age_band")
    ec, ev = people.attr("edu3")
    groups = [(v, sc == i) for i, v in enumerate(sv)] + [(v, ac == i) for i, v in enumerate(av)] \
        + [(v, ec == i) for i, v in enumerate(ev)]
    pct = lambda d: "/".join(str(int(round(x * 100))) for x in d)  # noqa: E731
    for q in survey["questions"]:
        if q["type"] not in ("likert", "single"):
            continue
        x = ans[q["id"]]
        if q["type"] == "likert":
            lo, hi = int(q["scale"]["min"]), int(q["scale"]["max"])
            codes = list(range(lo, hi + 1))
        else:
            codes = [int(o["code"]) for o in q["options"]]

        def dist(m):
            m = m & np.isin(x, codes)
            tot = pw[m].sum()
            return [float(pw[m & (x == c)].sum() / tot) if tot else 0.0 for c in codes]
        allm = np.ones(len(x), dtype=bool)
        d = dist(allm)
        t = (q.get("rubric") or {}).get("target")
        line = f"[{q['id']}] 결과 {pct(d)}"
        if t:
            line += f"  (목표 {pct([float(t.get(str(c), 0)) for c in codes])})"
        print(line)
        if q["type"] == "likert":
            k = len(codes) - 1 or 1
            pos = lambda dd: sum(i * p for i, p in enumerate(dd)) / k  # noqa: E731
            labs = (q["scale"].get("labels") or {})
            first, last = labs.get(str(lo), str(lo)), labs.get(str(hi), str(hi))
            base = pos(d)
            print(f"   평균 위치(0='{first}' 쪽, 1='{last}' 쪽): " + " ".join(f"{g} {pos(dist(m)):.2f}" for g, m in groups))
            far = sorted(((pos(dist(m)) - base, g) for g, m in groups), key=lambda z: z[0])
            if abs(far[0][0]) >= 0.01 or abs(far[-1][0]) >= 0.01:
                print(f"   → '{first}' 쪽으로 가장 기운 집단: {far[0][1]}, '{last}' 쪽: {far[-1][1]}")
        else:
            print("   " + "; ".join(f"{g} {pct(dist(m))}" for g, m in groups))


def cmd_merge(a):
    """같은 설문의 규칙을 여러 번 따로 쓴 것을 평균한다(실행마다 흔들리는 폭을 줄임).

    target 은 보기별 평균, drivers 의 가감점은 속성·값별 평균(없는 쪽은 0)으로 합친다. 나머지는 첫 파일을 따른다.
    """
    S = [_load(p) for p in a.surveys]
    base = json.loads(json.dumps(S[0]))
    qs = [{q["id"]: q for q in s["questions"]} for s in S]
    lf = {f["id"]: f for f in base.get("latent_factors", [])}
    for s in S[1:]:  # 다른 회차가 만든 공통 요인도 합친다(같은 id 는 첫 정의를 따름)
        for f in s.get("latent_factors", []):
            lf.setdefault(f["id"], f)
    if lf:
        base["latent_factors"] = list(lf.values())
    for q in base["questions"]:
        rs = [(d[q["id"]].get("rubric") or {}) for d in qs if q["id"] in d]
        r = q.setdefault("rubric", {})
        if all(x.get("target") for x in rs):
            keys = sorted({k for x in rs for k in x["target"]}, key=lambda k: int(k))
            t = {k: sum(float(x["target"].get(k, 0)) for x in rs) / len(rs) for k in keys}
            tot = sum(t.values()) or 1.0
            r["target"] = {k: round(v / tot, 4) for k, v in t.items()}
        merged = {}
        for x in rs:
            for d in x.get("drivers", []):
                key = (d.get("attribute"), "option_weights" if "option_weights" in d else "weights")
                merged.setdefault(key, []).append(d)
        drivers = []
        for (att, kind), ds in merged.items():
            acc = {}
            for d in ds:
                for val, wv in d[kind].items():
                    if kind == "weights":
                        acc[val] = acc.get(val, 0.0) + float(wv) / len(rs)
                    else:
                        tgt = acc.setdefault(val, {})
                        for c, ww in wv.items():
                            tgt[c] = tgt.get(c, 0.0) + float(ww) / len(rs)
            drivers.append({"attribute": att, kind: acc})
        if drivers:
            r["drivers"] = drivers
        fls = [x.get("factor_loadings") or {} for x in rs]
        keys = sorted({k for f in fls for k in f})
        if keys:
            r["factor_loadings"] = {k: round(sum(float(f.get(k, 0)) for f in fls) / len(rs), 3) for k in keys}
        gts = [x.get("group_targets") or {} for x in rs]
        gt = {}
        for attr in sorted({a for g in gts for a in g}):
            for grp in sorted({k for g in gts for k in (g.get(attr) or {})}):
                vals = [g[attr][grp] for g in gts if grp in (g.get(attr) or {})]
                if all(isinstance(v, (int, float)) for v in vals):
                    gt.setdefault(attr, {})[grp] = round(sum(vals) / len(vals), 4)
                elif all(isinstance(v, dict) for v in vals):
                    ks = sorted({c for v in vals for c in v}, key=lambda c: int(c))
                    m = {c: sum(float(v.get(c, 0)) for v in vals) / len(vals) for c in ks}
                    tot = sum(m.values()) or 1.0
                    gt.setdefault(attr, {})[grp] = {c: round(x / tot, 4) for c, x in m.items()}
                else:
                    gt.setdefault(attr, {})[grp] = vals[0]
        if gt:
            r["group_targets"] = gt
        nd = {}
        for x in rs:
            nd.update(x.get("no_group_diff") or {})
        have = {d["attribute"] for d in drivers} | set(gt)
        nd = {k: v for k, v in nd.items() if k not in have}
        if nd:
            r["no_group_diff"] = nd
        else:
            r.pop("no_group_diff", None)
        if len(rs) > 1:
            r["basis"] = f"{len(rs)}회 독립 작성 평균. " + str(rs[0].get("basis", ""))
    errs = validate(base)
    if errs:
        print("합친 결과 오류:\n- " + "\n- ".join(errs))
        sys.exit(1)
    Path(a.out).write_text(json.dumps(base, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"OK: {len(S)}개 규칙을 평균 -> {a.out}")


def cmd_stats(a):
    """Claude 가 해석 메모를 쓰기 위한 요약(문항별 핵심 수치, 집단 차이)."""
    res = load_results(a.results)
    survey, ans, w, people = res["survey"], res["answers"], res["w"], res["people"]
    filt = res.get("filters", {})
    attrs = res["meta"].get("breakdown") or rep.default_breakdown(filt)
    out = {"n": res["meta"]["n"], "census": res["meta"].get("census", True), "questions": []}
    all_st = {}
    for q in survey["questions"]:
        st = stat_question(q, ans, w, people=people)
        all_st[q["id"]] = st
        item = {"id": q["id"], "no": q.get("number"), "type": q["type"], "asked": st["asked"],
                "answered": st["answered"]}
        if q["type"] == "likert" and st["n"]:
            item.update(mean=round(st["mean"], 2), top2=round(st["top2"], 3), bottom2=round(st["bottom2"], 3),
                        dk=round(st["dk_rate"], 3) if st["dk_rate"] is not None else None)
        elif q["type"] in ("single", "multi"):
            lab = {int(o["code"]): o["label"] for o in q["options"]}
            item["pct"] = {lab[c]: round(v["p"], 3) for c, v in st["props"].items()}
        elif q["type"] == "numeric" and st["n"]:
            item.update(mean=round(st["mean"], 2), median=st["median"])
        elif q["type"] == "open":
            item["themes"] = {v["label"]: round(v["count"] / st["wn"], 3) if st["wn"] else 0 for v in st["themes"].values()}
        gaps = {}
        for attr in attrs:
            gs = [g for g in group_stats(q, ans, w, people, attr) if g.get("answered", 0) >= 10]
            if q["type"] == "likert":
                ms = {str(g["group"]): round(g["mean"], 2) for g in gs if g.get("mean") is not None}
                if len(ms) >= 2 and max(ms.values()) - min(ms.values()) >= 0.3:
                    gaps[attr] = ms
            elif q["type"] in ("single", "multi") and len(gs) >= 2 and rep.is_notable_gap(q, rep.group_gap(q, gs)):
                lab = {int(o["code"]): o["label"] for o in q["options"]}
                gaps[attr] = {str(g["group"]): {lab[c]: round(v["p"], 3) for c, v in g["props"].items()} for g in gs}
        if gaps:
            item["group_gaps"] = gaps
        out["questions"].append(item)
    out["checks"] = rep.pretest_checks(survey, all_st, res["meta"]["n"])
    print(json.dumps(out, ensure_ascii=False, indent=1))


def cmd_export_csv(a):
    """응답자 전원의 원자료 CSV(gzip). 100만 명이면 수십 MB."""
    import csv
    import gzip
    res = load_results(a.results)
    survey, ans, people = res["survey"], res["answers"], res["people"]
    pcols = ["sex", "age", "age_band", "province", "region_group", "occupation_group",
             "occupation", "education_level", "marital_status", "family_group"]
    with gzip.open(a.out, "wt", encoding="utf-8-sig", newline="") as f:
        wr = csv.writer(f)
        wr.writerow(["pid", "weight"] + pcols + [q.get("number", q["id"]) for q in survey["questions"]])
        for r in range(people.n):
            line = [int(people.idx[r]), round(float(res["w"][r]), 4)] + [people.get(c, r) for c in pcols]
            line += [rep.cell_text(q, ans[q["id"]][r], ans, r) for q in survey["questions"]]
            wr.writerow(line)
    print(f"OK: {people.n:,}명 -> {a.out}")


def cmd_reasons(a):
    import reasons
    res = load_results(a.results)
    info = reasons.build(res["survey"], res["answers"], res["people"], res["w"], res["meta"]["seed"])
    if a.check:
        errs = reasons.check(info, reasons.parse(Path(a.check).read_text(encoding="utf-8")))
        print("\n".join(errs[:60]) or "OK: 모든 보기에 이유와 목소리가 있음")
        sys.exit(1 if errs else 0)
    txt = reasons.brief_text(res["survey"], info, res["people"])
    if a.out:
        Path(a.out).write_text(txt, encoding="utf-8")
        print(f"OK: 보기 {sum(len(v) for v in info.values())}개 재료 -> {a.out}")
    else:
        print(txt)


def cmd_report(a):
    res = load_results(a.results)
    notes = _load(a.notes) if a.notes else None
    if a.stats:
        html = rep.build_html(res, notes)
    else:
        import reasons
        why = reasons.parse(Path(a.reasons).read_text(encoding="utf-8")) if a.reasons else {}
        errs = reasons.check(reasons.build(res["survey"], res["answers"], res["people"], res["w"], res["meta"].get("seed", 0)), why)
        if errs:
            print(f"주의: 이유가 없거나 고칠 보기 {len(errs)}개 (reasons --check 로 확인). 이유 없이 비율만 실린 보고서는 내지 않는다.")
        html = rep.build_reason_html(res, why, notes)
    Path(a.out).write_text(html, encoding="utf-8")
    print(f"OK: 보고서 -> {a.out} ({len(html) // 1024} KB)")


def main(argv=None):
    p = argparse.ArgumentParser(prog="kosensus", description="한국인 합성 페르소나 가상 설문")
    p.add_argument("--version", action="version", version=VERSION)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("options", help="고를 수 있는 조건과 인원")
    s.add_argument("--filters")
    s.add_argument("--search", help="직업명 키워드(쉼표로 여러 개)")
    s.set_defaults(fn=cmd_options)
    s = sub.add_parser("selector", help="응답자 조건 선택 화면 HTML(위젯용) 또는 --text 목록")
    s.add_argument("--text", action="store_true")
    s.set_defaults(fn=cmd_selector)
    s = sub.add_parser("parse-selection", help="선택 결과 한 줄 -> filters.json")
    s.add_argument("--text", required=True)
    s.add_argument("--out")
    s.set_defaults(fn=cmd_parse_selection)
    s = sub.add_parser("validate", help="설문 정의 검사")
    s.add_argument("--survey", required=True)
    s.set_defaults(fn=cmd_validate)
    s = sub.add_parser("priors", help="비슷한 실제 설문 문항의 성별·연령별 응답(규칙 근거)")
    s.add_argument("--survey", required=True)
    s.add_argument("--k", type=int, default=5)
    s.add_argument("--filters", help="기준 연도(base_year)를 읽을 조건 파일")
    s.add_argument("--year", type=int, help="기준 연도 직접 지정(그 뒤 조사는 보지 않음)")
    s.add_argument("--file", help="다른 실측 자료 파일(기본: data/priors_kr.json.xz)")
    s.set_defaults(fn=cmd_priors)
    s = sub.add_parser("check", help="10만 명으로 빠르게 돌려 의도대로 나오는지 확인")
    s.add_argument("--survey", required=True)
    s.add_argument("--filters")
    s.add_argument("--n", type=int, default=100000)
    s.add_argument("--seed", type=int, default=1)
    s.set_defaults(fn=cmd_check)
    s = sub.add_parser("merge", help="같은 설문을 여러 번 따로 쓴 규칙을 평균")
    s.add_argument("--surveys", nargs="+", required=True)
    s.add_argument("--out", required=True)
    s.set_defaults(fn=cmd_merge)
    s = sub.add_parser("run", help="가상 응답 생성")
    s.add_argument("--survey", required=True)
    s.add_argument("--filters")
    s.add_argument("--n", type=int, default=None, help="생략하면 조건 해당자 전원(권장). 숫자를 주면 그만큼만 무작위로")
    s.add_argument("--seed", type=int, default=1)
    s.add_argument("--breakdown", help="집단 비교 기준(쉼표). 예: sex,age_band")
    s.add_argument("--out", required=True)
    s.set_defaults(fn=cmd_run)
    s = sub.add_parser("stats", help="해석용 요약 수치")
    s.add_argument("--results", required=True)
    s.set_defaults(fn=cmd_stats)
    s = sub.add_parser("export-csv", help="응답자 전원 원자료 CSV(gzip)")
    s.add_argument("--results", required=True)
    s.add_argument("--out", required=True)
    s.set_defaults(fn=cmd_export_csv)
    s = sub.add_parser("reasons", help="보기별 '왜 골랐나' 재료 출력, --check 로 쓴 이유 검사")
    s.add_argument("--results", required=True)
    s.add_argument("--out")
    s.add_argument("--check", help="reasons.txt")
    s.set_defaults(fn=cmd_reasons)
    s = sub.add_parser("report", help="HTML 보고서")
    s.add_argument("--results", required=True)
    s.add_argument("--reasons", help="보기별 이유 reasons.txt (필수로 여긴다)")
    s.add_argument("--stats", action="store_true", help="예전 통계 중심 보고서(교차표·평균 등)")
    s.add_argument("--notes")
    s.add_argument("--out", required=True)
    s.set_defaults(fn=cmd_report)
    a = p.parse_args(argv)
    try:
        a.fn(a)
    except ValueError as e:
        print("오류: " + str(e))
        sys.exit(1)


if __name__ == "__main__":
    main()
