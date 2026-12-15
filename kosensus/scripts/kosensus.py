"""kosensus 명령줄 도구. 파이썬 3.9 이상, 추가 설치 없음.

  python kosensus.py selector [--text]                       # 응답자 조건 선택 화면(인원 표시)
  python kosensus.py parse-selection --text "지역: 서울 · 성별: 여자" --out filters.json
  python kosensus.py options  [--filters f.json] [--search 토목,건설]
  python kosensus.py validate --survey survey.json
  python kosensus.py run      --survey survey.json --filters f.json --n 300 --seed 1 --out 결과폴더
  python kosensus.py stats    --results 결과폴더/results.json
  python kosensus.py report   --results 결과폴더/results.json [--notes notes.json] --out report.html
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from personas import DIMENSIONS, PersonaPool  # noqa: E402
from simulate import validate, simulate  # noqa: E402
import report as rep  # noqa: E402
import selector as sel  # noqa: E402

VERSION = "0.1.0"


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
    filters, n = sel.parse_answer(a.text)
    if filters.get("mode") != "expert":
        errs = PersonaPool().check_filters(filters)
        if errs:
            print("오류: " + "\n".join(errs))
            sys.exit(1)
    if a.out:
        Path(a.out).write_text(json.dumps(filters, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"filters": filters, "n": n}, ensure_ascii=False))


def cmd_validate(a):
    errs = validate(_load(a.survey))
    if errs:
        print("문제 " + str(len(errs)) + "건:\n- " + "\n- ".join(errs))
        sys.exit(1)
    print("OK: 설문 정의에 문제 없음")


def cmd_run(a):
    survey = _load(a.survey)
    filters = _load(a.filters)
    errs = validate(survey)
    if errs:
        print("설문 정의 오류:\n- " + "\n- ".join(errs))
        sys.exit(1)
    pool = PersonaPool()
    people, pool_n = pool.sample(filters, a.n, a.seed)
    idx = pool.select(filters)  # 표본 대비 모집단(조건 해당 페르소나 전체) 비교용
    pool_dist = {}
    for key in ("sex", "age_band", "region_group", "education_level", "occupation_group",
                "family_group", "marital_status"):
        pool_dist[key] = {v: k / pool_n for v, k in pool.breakdown(idx, key)}
    rows = simulate(survey, people, a.seed)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    res = {
        "meta": {"version": VERSION, "seed": a.seed, "n": len(people), "pool_n": pool_n,
                 "requested_n": a.n, "quota_report": pool.quota_report or None, "pool_dist": pool_dist,
                 "created": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
                 "breakdown": [b for b in (a.breakdown or "").split(",") if b] or None},
        "filters": filters, "survey": survey, "responses": rows,
    }
    (out / "results.json").write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")
    note = "" if len(people) == a.n else f" (요청 {a.n}명보다 적음: 조건·할당 인원 부족)"
    for qr in pool.quota_report:
        flag = "" if qr["got"] == qr["want"] else "  <- 부족"
        print(f"  할당 {qr['label']}: {qr['got']}/{qr['want']}명 (후보 {qr['pool']}명){flag}")
    print(f"OK: {len(people)}명 가상 응답 생성{note}, 조건 해당 {pool_n:,}명 -> {out / 'results.json'}")


def cmd_stats(a):
    """Claude 가 해석 메모를 쓰기 위한 요약(문항별 핵심 수치, 집단 차이)."""
    res = _load(a.results)
    survey, rows = res["survey"], res["responses"]
    filt = res.get("filters", {})
    attrs = res["meta"].get("breakdown") or rep.default_breakdown(filt)
    out = {"n": res["meta"]["n"], "pool_n": res["meta"]["pool_n"], "questions": []}
    for q in survey["questions"]:
        st = rep.stat_question(q, rows)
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
            item["themes"] = {v["label"]: v["count"] for v in st["themes"].values()}
        gaps = {}
        for attr in attrs:
            gs = [g for g in rep.group_stats(q, rows, attr) if g.get("answered", 0) >= 10]
            if q["type"] == "likert":
                ms = {str(g["group"]): round(g["mean"], 2) for g in gs if g.get("mean") is not None}
                if len(ms) >= 2 and max(ms.values()) - min(ms.values()) >= 0.3:
                    gaps[attr] = ms
        if gaps:
            item["group_gaps"] = gaps
        out["questions"].append(item)
    out["checks"] = rep.pretest_checks(survey, {q["id"]: rep.stat_question(q, rows) for q in survey["questions"]})
    print(json.dumps(out, ensure_ascii=False, indent=1))


def cmd_report(a):
    res = _load(a.results)
    notes = _load(a.notes) if a.notes else None
    html = rep.build_html(res, notes)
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
    s = sub.add_parser("run", help="가상 응답 생성")
    s.add_argument("--survey", required=True)
    s.add_argument("--filters")
    s.add_argument("--n", type=int, default=300)
    s.add_argument("--seed", type=int, default=1)
    s.add_argument("--breakdown", help="집단 비교 기준(쉼표). 예: sex,age_band")
    s.add_argument("--out", required=True)
    s.set_defaults(fn=cmd_run)
    s = sub.add_parser("stats", help="해석용 요약 수치")
    s.add_argument("--results", required=True)
    s.set_defaults(fn=cmd_stats)
    s = sub.add_parser("report", help="HTML 보고서")
    s.add_argument("--results", required=True)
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
