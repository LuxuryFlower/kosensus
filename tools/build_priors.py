"""실측 설문(KGSS·통계청 사회조사)의 성별·연령별 응답 분포를 kosensus 참고 자료로 묶는다.

입력: 문항별 실측 분포 parquet (열: item_id, source, year, question_text, response_options(JSON),
      ordinal, real_distribution(JSON {sex:{..}, age_group:{..}}), n_total, split)
출력: kosensus/data/priors_kr.json.xz  (split == calibration 인 문항만)

사용: python tools/build_priors.py <parquet ...> [--out PATH] [--exclude-like ITEMS.json --sim 0.8]
  --exclude-like: 시험 문항 목록(JSON, 각 항목에 text). 그 문항과 글자가 거의 같은 문항은 뺀다(시험용 빌드).
"""
import argparse
import json
import lzma
import sys
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "kosensus" / "scripts"))
from priors import ngram_vec, cosine  # noqa: E402

DROP = {"DK/Refusal", "Refusal"}
AGES = ["20대", "30대", "40대", "50대", "60대", "70대 이상"]


def clean(opts, dist):
    keep = [i for i, o in enumerate(opts) if o.strip() not in DROP]
    out = {}
    for g, v in dist.items():
        v = [v[i] for i in keep if i < len(v)]
        s = sum(v)
        if s > 0:
            out[g] = [round(x / s, 3) for x in v]
    return [opts[i].strip() for i in keep], out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("parquet", nargs="+")
    ap.add_argument("--out", default=str(Path(__file__).resolve().parents[1] / "kosensus" / "data" / "priors_kr.json.xz"))
    ap.add_argument("--exclude-like")
    ap.add_argument("--sim", type=float, default=0.8)
    a = ap.parse_args()
    ex = []
    if a.exclude_like:
        ex = [ngram_vec(x["text"]) for x in json.loads(Path(a.exclude_like).read_text(encoding="utf-8"))]
    items, dropped = [], 0
    for p in a.parquet:
        rows = duckdb.sql(f"select item_id, source, year, question_text, response_options, ordinal, "
                          f"real_distribution, n_total from '{p}' where split = 'calibration'").fetchall()
        for iid, src, year, text, opts, ordinal, dist, n in rows:
            if ex:
                v = ngram_vec(text)
                if any(cosine(v, e) >= a.sim for e in ex):
                    dropped += 1
                    continue
            opts = json.loads(opts)
            d = json.loads(dist)
            o2, sex = clean(opts, d.get("sex", {}))
            _, age = clean(opts, d.get("age_group", {}))
            if len(o2) < 2 or len(sex) < 2:
                continue
            items.append({"id": iid, "src": "통계청 사회조사" if "kosis" in iid.lower() else "KGSS",
                          "y": int(year), "t": text.strip(), "o": o2, "ord": bool(ordinal),
                          "n": int(n or 0), "sex": sex, "age": {k: age[k] for k in AGES if k in age}})
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    data = {"version": 1,
            "citation": {
                "KGSS": "김지범 외. 한국종합사회조사(KGSS) 2003-2025 누적자료(public v2). 성균관대학교 동아시아학술원 서베이리서치센터. https://kgss.skku.edu",
                "통계청 사회조사": "통계청. 사회조사. 국가통계포털(KOSIS, kosis.kr)."},
            "note": "문항별 성별·연령대별 응답 비율(무응답·거절 제외 후 재계산). 원자료가 아니라 집계 분포.",
            "items": items}
    out.write_bytes(lzma.compress(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")))
    print(f"{len(items)} items -> {out} ({out.stat().st_size // 1024} KB), excluded near-duplicates {dropped}")


if __name__ == "__main__":
    main()
