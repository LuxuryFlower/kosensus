"""KGSS 누적 원자료(.sav)에서 문항 x 조사연도별 성별·연령대·학력별 응답 분포를 만든다(가중치 FINALWT).

원자료는 저장소에 넣지 않는다. 결과는 집계 분포뿐이다.
사용: python tools/build_priors_kgss.py <KGSS .sav> <문항 목록 parquet(item_id, question_text, response_options, ordinal)>
        [--kosis <통계청 parquet>] [--out PATH] [--exclude JSON]
  --exclude: [{"text":..., "var":..., "year":...}] 시험 문항. 같은 변수(또는 글자가 거의 같은 문항)의
             그 해와 이후 연도는 뺀다(그 전 연도는 '과거 회차'로 남는다).
"""
import argparse
import json
import lzma
import sys
from pathlib import Path

import duckdb
import numpy as np
import pyreadstat

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "kosensus" / "scripts"))
from priors import cosine, ngram_vec  # noqa: E402

AGES = ["20대", "30대", "40대", "50대", "60대", "70대 이상"]
EDU = ["중졸 이하", "고졸", "대졸 이상"]
DROP = {"DK/Refusal", "Refusal"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("sav")
    ap.add_argument("items")
    ap.add_argument("--kosis")
    ap.add_argument("--out", default=str(Path(__file__).resolve().parents[1] / "kosensus" / "data" / "priors_kr.json.xz"))
    ap.add_argument("--exclude")
    a = ap.parse_args()
    items = duckdb.sql(f"select item_id, question_text, response_options, ordinal from '{a.items}'").fetchall()
    vars_ = {iid[5:]: (t.strip(), [o.strip() for o in json.loads(o) if o.strip() not in DROP], bool(od))
             for iid, t, o, od in items if iid.startswith("kgss-")}
    df, meta = pyreadstat.read_sav(a.sav, usecols=["YEAR", "FINALWT", "SEX", "AGE", "EDUC"] + [v for v in vars_],
                                   apply_value_formats=False)
    labs = meta.variable_value_labels
    Y = df["YEAR"].values.astype(int)
    W = df["FINALWT"].values
    sex = df["SEX"].values
    age = df["AGE"].values
    ai = np.where((age >= 18) & (age < 99), np.clip((age // 10).astype(int) - 2, 0, 5), -1)
    e = df["EDUC"].values
    edu = np.where(np.isin(e, [0, 1, 2, 8]), 0, np.where(e == 3, 1, np.where(np.isin(e, [4, 5, 6, 7]), 2, -1)))
    ex = []
    if a.exclude:
        for x in json.loads(Path(a.exclude).read_text(encoding="utf-8")):
            ex.append((ngram_vec(x["text"]), x.get("var"), int(x["year"])))
    out, dropped = [], 0
    for v, (text, opts, ordinal) in vars_.items():
        inv = {}
        for c, l in labs.get(v, {}).items():
            inv.setdefault(str(l).strip(), c)
        codes = [inv.get(o) for o in opts]
        if any(c is None for c in codes) or len(codes) < 2:
            continue
        x = df[v].values
        valid = np.isin(x, codes)
        tv = ngram_vec(text) if ex else None
        for yr in sorted(set(Y[valid].tolist())):
            if ex and any((ev == v or cosine(tv, et) >= 0.8) and yr >= ey for et, ev, ey in ex):
                dropped += 1
                continue
            m = valid & (Y == yr)

            def d(mask):
                mm = m & mask
                if mm.sum() < 30:
                    return None
                ww = W[mm]
                vv = np.array([ww[x[mm] == c].sum() for c in codes])
                return [round(float(p), 3) for p in vv / vv.sum()]
            rec = {"id": f"KGSS-{v}-{yr}", "var": v, "src": "KGSS", "y": int(yr), "t": text, "o": opts, "ord": ordinal,
                   "n": int(m.sum()), "all": d(np.ones(len(x), bool)),
                   "sex": {k: d(sex == c) for k, c in (("남자", 1), ("여자", 2))},
                   "age": {g: d(ai == i) for i, g in enumerate(AGES)},
                   "edu": {g: d(edu == i) for i, g in enumerate(EDU)}}
            for k in ("sex", "age", "edu"):
                rec[k] = {g: p for g, p in rec[k].items() if p}
            if rec["all"] and len(rec["sex"]) == 2:
                out.append(rec)
    if a.kosis:
        old = json.loads(lzma.decompress(Path(a.kosis).read_bytes()).decode("utf-8"))
        kos = [it for it in old["items"] if it["src"] != "KGSS"]
        if ex:
            keep = []
            for it in kos:
                tv = ngram_vec(it["t"])
                if any(cosine(tv, et) >= 0.8 and it["y"] >= ey for et, _, ey in ex):
                    dropped += 1
                    continue
                keep.append(it)
            kos = keep
        out += kos
    data = {"version": 2,
            "citation": {"KGSS": "김지범 외. (2025). 한국종합사회조사 2003-2025. 서울: 성균관대학교 출판부.",
                         "통계청 사회조사": "통계청. 사회조사. 국가통계포털(KOSIS, kosis.kr)."},
            "note": "문항 x 조사연도별 전체·성별·연령대·학력별 응답 비율(가중, 무응답 제외). 원자료 아님.",
            "items": out}
    p = Path(a.out)
    p.write_bytes(lzma.compress(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")))
    print(f"{len(out)} entries ({len(vars_)} KGSS vars) -> {p} ({p.stat().st_size // 1024} KB), excluded {dropped}")


if __name__ == "__main__":
    main()
