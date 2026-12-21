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


FACTOR_LABELS = ["디지털 어려움·사회 기여 인식", "권위·질서 중시(권리 제한 수용)", "성공 요인·노인 인식", "한국인 자격요건·국적",
                 "이웃·지인 지지와 존중", "직업 가치·시민 권리", "정서 경험·효능감", "기관·공직자 신뢰"]


def _varimax(phi, q=100):
    p, k = phi.shape
    rot = np.eye(k)
    last = 0.0
    for _ in range(q):
        lam = phi @ rot
        u, s, vh = np.linalg.svd(phi.T @ (lam ** 3 - (1.0 / p) * lam @ np.diag(np.diag(lam.T @ lam))))
        rot = u @ vh
        if last and s.sum() / last < 1 + 1e-6:
            break
        last = s.sum()
    return phi @ rot


def factor_loadings(df, labs, vars_, skip, k=8):
    """문항별 공통 성향 부하(인구특성 효과를 뺀 뒤 남는 상관 구조).

    해마다 그 해 응답자 대부분(90% 이상)이 답한 순서형 문항으로 요인 k개를 뽑고(varimax),
    겹치는 문항으로 해마다의 요인 축을 맞춘다(Procrustes). 부하는 보기 위치(0=첫 보기) 기준.
    skip: {(변수, 연도)} 계산에서 뺄 칸(시험 문항의 그 해·이후).
    """
    Y = df["YEAR"].values.astype(int)
    sex, age, e = df["SEX"].values, df["AGE"].values, df["EDUC"].values
    pos = {}
    for v, (_, opts, ordinal) in vars_.items():
        if not ordinal:
            continue
        inv = {}
        for c, l in labs.get(v, {}).items():
            inv.setdefault(str(l).strip(), c)
        cs = [inv.get(o) for o in opts]
        if None in cs:
            continue
        x = df[v].values
        p = np.full(len(x), np.nan)
        ok = np.isin(x, cs)
        p[ok] = [cs.index(c) / (len(cs) - 1) for c in x[ok]]
        pos[v] = p
    years = sorted(set(Y.tolist()))
    YL = {}
    for y in years:
        m = Y == y
        items = [v for v, p in pos.items() if (v, y) not in skip and np.mean(~np.isnan(p[m])) >= 0.9]
        if len(items) < 3 * k:
            continue
        a, ee = age[m], e[m]
        D = np.column_stack([np.ones(m.sum()), sex[m] == 2] + [np.clip(a // 10 - 2, 0, 5) == j for j in range(1, 6)]
                            + [np.isin(ee, [0, 1, 2, 8]), np.isin(ee, [4, 5, 6, 7])]).astype(float)
        X = np.column_stack([pos[v][m] for v in items])
        ok = ~np.isnan(X).any(1)
        X, D = X[ok], D[ok]
        R = X - D @ np.linalg.lstsq(D, X, rcond=None)[0]
        R = (R - R.mean(0)) / (R.std(0) + 1e-9)
        A = np.corrcoef(R.T)
        ev, vec = np.linalg.eigh(A)
        YL[y] = dict(zip(items, _varimax(vec[:, -k:] * np.sqrt(np.clip(ev[-k:], 0, None)))))
    ref = max(YL, key=lambda y: len(YL[y]))
    cons = {v: l.copy() for v, l in YL[ref].items()}
    cnt = {v: 1 for v in cons}
    for y in sorted((y for y in YL if y != ref), key=lambda y: -len(set(YL[y]) & set(cons))):
        sh = [v for v in YL[y] if v in cons]
        if len(sh) < 15:
            continue
        u, _, vt = np.linalg.svd(np.array([YL[y][v] for v in sh]).T @ np.array([cons[v] for v in sh]))
        rot = u @ vt
        for v, l in YL[y].items():
            l = l @ rot
            if v in cons:
                cons[v] = (cons[v] * cnt[v] + l) / (cnt[v] + 1)
                cnt[v] += 1
            else:
                cons[v] = l
                cnt[v] = 1
    # 요인 순서·부호를 이름표에 맞춘다(기준: 각 요인을 대표하는 문항)
    return cons


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("sav")
    ap.add_argument("items")
    ap.add_argument("--kosis", help="예전 형식(통계청 2023 성별·연령) 참고 자료 파일")
    ap.add_argument("--kosis-json", help="build_priors_kosis.py 가 만든 KOSIS 항목(JSON). 주면 --kosis 대신 쓴다")
    ap.add_argument("--kosis-factors", help="MDIS 원자료에서 구한 공통 성향 부하 {\"S\": {...}, \"T\": {...}}")
    ap.add_argument("--out", default=str(Path(__file__).resolve().parents[1] / "kosensus" / "data" / "priors_kr.json.xz"))
    ap.add_argument("--exclude")
    ap.add_argument("--factors", action="store_true", help="문항별 공통 성향 부하(fl, 8개)를 넣는다")
    ap.add_argument("--align", help="요인 축을 맞출 기준 부하 JSON {변수: [8]} (이름표 순서 유지용)")
    ap.add_argument("--dump-loadings", help="계산한 부하를 JSON 으로 저장")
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
    skip = set()
    for _, ev_, ey in ex:
        if ev_:
            for yy in range(ey, 2100):
                skip.add((ev_, yy))
    fl = factor_loadings(df, labs, vars_, skip) if a.factors else {}
    if fl and a.align:
        ref = json.loads(Path(a.align).read_text(encoding="utf-8"))
        sh = [v for v in fl if v in ref]
        u, _, vt = np.linalg.svd(np.array([fl[v] for v in sh]).T @ np.array([ref[v] for v in sh]))
        rot = u @ vt
        fl = {v: l @ rot for v, l in fl.items()}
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
            if v in fl:
                rec["fl"] = [round(float(z), 2) for z in fl[v]]
            if rec["all"] and len(rec["sex"]) == 2:
                out.append(rec)
    if a.kosis_json:
        kos = json.loads(Path(a.kosis_json).read_text(encoding="utf-8"))
        if a.kosis_factors:
            spaces = json.loads(Path(a.kosis_factors).read_text(encoding="utf-8"))  # {"S": {var: [8]}, "T": {...}}
            for it in kos:
                for pre, table in spaces.items():
                    if it["var"] in table:
                        it["fl2"] = {f"{pre}{i + 1}": z for i, z in enumerate(table[it["var"]]) if abs(z) >= 0.05}
    elif a.kosis:
        old = json.loads(lzma.decompress(Path(a.kosis).read_bytes()).decode("utf-8"))
        kos = [it for it in old["items"] if it["src"] != "KGSS"]
    else:
        kos = []
    if kos:
        if ex:
            keep = []
            for it in kos:
                tv = ngram_vec(it["t"])
                if any((ev_ == it.get("var") or cosine(tv, et) >= 0.8) and it["y"] >= ey for et, ev_, ey in ex):
                    dropped += 1
                    continue
                keep.append(it)
            kos = keep
        out += kos
    if a.dump_loadings and fl:
        Path(a.dump_loadings).write_text(json.dumps({v: [float(z) for z in l] for v, l in fl.items()}), encoding="utf-8")
    data = {"version": 3, "factor_labels": FACTOR_LABELS if fl else [],
            "citation": {"사회통합실태조사": "한국행정연구원. 사회통합실태조사. 국가통계포털(KOSIS, kosis.kr).", "KGSS": "김지범 외. 한국종합사회조사(KGSS) 2003-2025 누적자료(public v2). 성균관대학교 동아시아학술원 서베이리서치센터. https://kgss.skku.edu",
                         "통계청 사회조사": "통계청. 사회조사. 국가통계포털(KOSIS, kosis.kr)."},
            "factor_spaces": {"F": "KGSS", "S": "통계청 사회조사(MDIS 원자료)", "T": "사회통합실태조사(MDIS 원자료)"},
            "note": "문항 x 조사연도별 전체·성별·연령대·학력별 응답 비율(가중, 무응답 제외)과 문항별 공통 성향 부하(fl). 원자료 아님.",
            "items": out}
    p = Path(a.out)
    p.write_bytes(lzma.compress(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")))
    print(f"{len(out)} entries ({len(vars_)} KGSS vars) -> {p} ({p.stat().st_size // 1024} KB), excluded {dropped}")


if __name__ == "__main__":
    main()
