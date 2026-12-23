"""페르소나 불러오기·조건 거르기·표본 뽑기.

데이터: NVIDIA Nemotron-Personas-Korea (CC BY 4.0)
https://huggingface.co/datasets/nvidia/Nemotron-Personas-Korea
파이썬 표준 라이브러리만 쓴다(추가 설치 없음).
"""
from __future__ import annotations

import csv
import io
import json
import lzma
import random
from array import array
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "data"

# 조건으로 쓸 수 있는 열(사용자에게 보이는 이름)
DIMENSIONS = {
    "sex": "성별",
    "age_band": "연령대",
    "province": "시도",
    "region_group": "권역",
    "occupation_group": "직업군",
    "education_level": "학력",
    "marital_status": "혼인 상태",
    "family_group": "가구 형태",
}
AGE_BANDS = ["20대", "30대", "40대", "50대", "60대", "70대 이상"]  # 20대에 19세 포함
LIST_FILTERS = ["sex", "age_band", "province", "region_group", "occupation_group",
                "education_level", "marital_status", "family_group"]
FILTER_KEYS = set(LIST_FILTERS) | {"age_min", "age_max", "occupation_keywords",
                                   "occupation_exclude", "mode", "base_year", "expert_label", "note", "quotas"}


def age_band(age: int) -> str:
    if age < 30:
        return AGE_BANDS[0]
    if age >= 70:
        return AGE_BANDS[5]
    return AGE_BANDS[age // 10 - 2]


class PersonaPool:
    """100만 명을 열별 배열로 들고 있는다(메모리 약 20MB)."""

    def __init__(self, data_dir: Path = DATA_DIR):
        self.codebook = json.loads((data_dir / "codebook.json").read_text(encoding="utf-8"))
        self.columns = self.codebook["columns"]
        self.values = self.codebook["values"]
        raw = lzma.decompress((data_dir / "personas_ko.csv.xz").read_bytes()).decode("utf-8")
        cols = {c: array("H") for c in self.columns}
        order = [cols[c] for c in self.columns]
        for row in csv.reader(io.StringIO(raw)):
            for arr, v in zip(order, row):
                arr.append(int(v))
        self.cols = cols
        self.n = len(cols["sex"])
        self.quota_report: list[dict] = []
        band_index = {b: i for i, b in enumerate(AGE_BANDS)}
        self.cols["age_band"] = array("B", (band_index[age_band(a)] for a in cols["age"]))
        self.values["age_band"] = AGE_BANDS

    # ---------- 조건 ----------
    def check_filters(self, filters: dict) -> list[str]:
        errors = []
        for key, val in (filters or {}).items():
            if key not in FILTER_KEYS:
                errors.append(f"모르는 조건: {key} (쓸 수 있는 것: {', '.join(sorted(FILTER_KEYS))})")
                continue
            if key in LIST_FILTERS and val:
                bad = [v for v in val if v not in self.values[key]]
                if bad:
                    errors.append(f"{DIMENSIONS[key]}({key})에 없는 값: {bad} / 가능한 값: {self.values[key]}")
        quotas = (filters or {}).get("quotas") or []
        if quotas:
            tot = sum(float(qt.get("share", 0)) for qt in quotas)
            if abs(tot - 1.0) > 0.01:
                errors.append(f"quotas 의 share 합이 1 이어야 함(지금 {tot:.2f})")
            for qt in quotas:
                if not qt.get("occupation_keywords") and not qt.get("occupation_group"):
                    errors.append(f"quota '{qt.get('label')}' 에 occupation_keywords 또는 occupation_group 필요")
        by = (filters or {}).get("base_year")
        if by is not None:
            from population import YEARS
            if by not in YEARS:
                errors.append(f"base_year 는 {YEARS} 중 하나")
        mode = (filters or {}).get("mode", "general")
        if mode not in ("general", "expert"):
            errors.append("mode 는 general(일반인) 또는 expert(전문가) 중 하나")
        if mode == "expert" and not (filters.get("occupation_keywords") or filters.get("occupation_group")):
            errors.append("대상 직업만(mode=expert)은 occupation_keywords 또는 occupation_group 이 필요함")
        return errors

    def select(self, filters: dict) -> list[int]:
        """조건에 맞는 행 번호 목록."""
        filters = filters or {}
        errors = self.check_filters(filters)
        if errors:
            raise ValueError("\n".join(errors))
        tests = []
        for key in LIST_FILTERS:
            vals = filters.get(key)
            if vals:
                codes = {self.values[key].index(v) for v in vals}
                tests.append((self.cols[key], codes))
        amin = filters.get("age_min")
        amax = filters.get("age_max")
        occ_ok = None
        kws = [k for k in (filters.get("occupation_keywords") or []) if k]
        exc = [k for k in (filters.get("occupation_exclude") or []) if k]
        if kws or exc:
            occ_ok = set()
            for i, name in enumerate(self.values["occupation"]):
                if kws and not any(k in name for k in kws):
                    continue
                if exc and any(k in name for k in exc):
                    continue
                occ_ok.add(i)
            tests.append((self.cols["occupation"], occ_ok))
        ages = self.cols["age"]
        out = []
        for i in range(self.n):
            ok = True
            for arr, codes in tests:
                if arr[i] not in codes:
                    ok = False
                    break
            if not ok:
                continue
            if amin is not None and ages[i] < amin:
                continue
            if amax is not None and ages[i] > amax:
                continue
            out.append(i)
        return out

    def person(self, i: int) -> dict:
        p = {"pid": i}
        for c in self.columns:
            v = self.cols[c][i]
            p[c] = v if c == "age" else self.values[c][v]
        p["age_band"] = AGE_BANDS[self.cols["age_band"][i]]
        return p

    def _quota_member(self, i: int, qt: dict) -> bool:
        if qt.get("occupation_group"):
            if self.values["occupation_group"][self.cols["occupation_group"][i]] not in qt["occupation_group"]:
                return False
        kws = qt.get("occupation_keywords") or []
        if kws:
            name = self.values["occupation"][self.cols["occupation"][i]]
            return any(k in name for k in kws)
        return True

    def sample(self, filters: dict, n: int, seed: int) -> tuple[list[dict], int]:
        idx = self.select(filters)
        pool_n = len(idx)
        if pool_n == 0:
            raise ValueError("조건에 맞는 페르소나가 0명입니다. 조건을 넓혀 주세요.")
        rng = random.Random(f"kosensus-sample|{seed}")
        quotas = filters.get("quotas") or []
        if not quotas:
            picked = sorted(rng.sample(idx, min(n, pool_n)))
            return [self.person(i) for i in picked], pool_n
        # 할당 표본: 앞 할당에 들어간 사람은 뒤 할당에서 빠진다
        taken: set[int] = set()
        picked = []
        self.quota_report = []
        for qt in quotas:
            members = [i for i in idx if i not in taken and self._quota_member(i, qt)]
            want = round(n * float(qt["share"]))
            got = rng.sample(members, min(want, len(members)))
            taken.update(got)
            picked.extend(got)
            self.quota_report.append({"label": qt.get("label", ""), "share": qt["share"],
                                      "want": want, "got": len(got), "pool": len(members)})
        people = [self.person(i) for i in sorted(picked)]
        for p in people:  # 먼저 맞는 할당 이름(뽑힌 순서와 같은 규칙)
            p["quota"] = next((qt.get("label", "") for qt in quotas if self._quota_member(p["pid"], qt)), "")
        return people, pool_n

    # ---------- 안내용 집계 ----------
    def breakdown(self, idx: list[int], key: str, top: int | None = None) -> list[tuple[str, int]]:
        counts: dict[int, int] = {}
        arr = self.cols[key]
        for i in idx:
            counts[arr[i]] = counts.get(arr[i], 0) + 1
        items = sorted(counts.items(), key=lambda t: -t[1])
        if top:
            items = items[:top]
        return [(self.values[key][c], k) for c, k in items]

    def occupation_search(self, keywords: list[str], idx: list[int] | None = None, top: int = 40):
        arr = self.cols["occupation"]
        names = self.values["occupation"]
        hit = {i for i, nm in enumerate(names) if any(k in nm for k in keywords)}
        counts: dict[int, int] = {}
        it = idx if idx is not None else range(self.n)
        for i in it:
            c = arr[i]
            if c in hit:
                counts[c] = counts.get(c, 0) + 1
        items = sorted(counts.items(), key=lambda t: -t[1])[:top]
        return [(names[c], k) for c, k in items], sum(counts.values())
