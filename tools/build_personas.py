"""Nemotron-Personas-Korea 원본에서 kosensus 동봉용 압축 데이터를 만든다.

입력: 원본 또는 구조화 parquet (열: sex, age, province, region_group,
      occupation_group, occupation, education_level, marital_status, family_group)
출력: kosensus/data/personas_ko.csv.xz (코드값 CSV), kosensus/data/codebook.json

필요 패키지: duckdb (이 도구만. 스킬 실행에는 필요 없음)
사용: python tools/build_personas.py <입력.parquet>
"""
import csv, io, json, lzma, sys
from pathlib import Path

import duckdb

COLS = ["sex", "age", "province", "region_group", "occupation_group",
        "occupation", "education_level", "marital_status", "family_group"]

def main(src: str) -> None:
    out_dir = Path(__file__).resolve().parents[1] / "kosensus" / "data"
    out_dir.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    safe = src.replace("'", "''")
    order = "province, occupation_group, sex, age, education_level, marital_status, family_group, occupation"
    rows = con.sql(f"SELECT {', '.join(COLS)} FROM read_parquet('{safe}') ORDER BY {order}").fetchall()
    books = {k: {} for k in COLS if k != "age"}
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    for r in rows:
        rec = []
        for k, v in zip(COLS, r):
            if k == "age":
                rec.append(int(v))
                continue
            book = books[k]
            if v not in book:
                book[v] = len(book)
            rec.append(book[v])
        w.writerow(rec)
    (out_dir / "personas_ko.csv.xz").write_bytes(
        lzma.compress(buf.getvalue().encode("utf-8"), preset=9 | lzma.PRESET_EXTREME))
    codebook = {
        "columns": COLS,
        "n": len(rows),
        "values": {k: [v for v, _ in sorted(b.items(), key=lambda t: t[1])] for k, b in books.items()},
        "source": {
            "name": "NVIDIA Nemotron-Personas-Korea",
            "url": "https://huggingface.co/datasets/nvidia/Nemotron-Personas-Korea",
            "license": "CC BY 4.0",
            "note": "필요한 인구통계 열만 남기고 코드값으로 압축함. 페르소나 서술문은 포함하지 않음.",
        },
    }
    (out_dir / "codebook.json").write_text(json.dumps(codebook, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(rows):,} rows -> {out_dir}")

if __name__ == "__main__":
    main(sys.argv[1])
