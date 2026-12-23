"""보기별 '왜 골랐나'의 재료를 뽑고, Claude 가 쓴 이유(reasons.txt)를 읽고 검사한다.

재료: 그 보기를 고른 사람이 전체보다 많은 집단, 다른 문항에서의 답, 실제로 그 보기를 고른 페르소나.
reasons.txt 한 줄 = 보기 하나:  Q1|4|이유|이유|...|"목소리|"목소리   (큰따옴표로 시작하는 칸이 페르소나의 말)
"""
from __future__ import annotations

import re

import numpy as np

ATTRS = ["quota", "sex", "age_band", "edu3", "occupation_group", "region_group", "marital_status", "family_group"]
SMALL = 0.01  # 이보다 적은 보기는 이유 1개만 있어도 된다


def options_of(q: dict) -> list[tuple[int, str]]:
    if q["type"] == "likert":
        sc = q["scale"]
        out = [(i, sc.get("labels", {}).get(str(i), str(i))) for i in range(int(sc["min"]), int(sc["max"]) + 1)]
        return out + ([(int(q["dk"]["code"]), q["dk"]["label"])] if q.get("dk") else [])
    if q["type"] in ("single", "multi"):
        return [(int(o["code"]), o["label"]) for o in q["options"]]
    return []


def needs_reason(q: dict) -> bool:
    """소속·경력처럼 고른 이유가 없는 사실 문항은 질문에 "no_reason": true 를 단다."""
    return q["type"] in ("likert", "single", "multi") and not q.get("no_reason")


def chose(q: dict, a: np.ndarray, code: int) -> np.ndarray:
    if q["type"] == "multi":
        bi = [int(o["code"]) for o in q["options"]].index(code)
        return (a >= 0) & ((a >> bi) & 1 == 1)
    if q["type"] == "likert" and q.get("dk") and code == int(q["dk"]["code"]):
        return (a == code) | (a == -1)
    return a == code


def asked(q: dict, a: np.ndarray) -> np.ndarray:
    return a != -2


def _num(q):
    return q.get("number", q["id"])


def build(survey: dict, ans: dict, people, w: np.ndarray, seed: int = 0) -> dict:
    """{문항: {보기 코드: {label, p, traits, related, people}}}"""
    rng = np.random.default_rng([seed, 5151])
    sub = np.arange(people.n) if people.n <= 120_000 else np.sort(rng.choice(people.n, 120_000, replace=False))
    ws = w[sub]
    qs = [q for q in survey["questions"] if q["type"] in ("likert", "single", "multi")]
    # 다른 문항 답의 지시행렬(척도는 양끝 두 단계씩 묶음)
    ind = []
    for q in qs:
        a = ans[q["id"]][sub]
        if q.get("no_reason") or q.get("ask_if"):
            continue
        if q["type"] == "likert" and len(options_of(q)) - bool(q.get("dk")) >= 4:
            hi, lo = int(q["scale"]["max"]), int(q["scale"]["min"])
            lab = dict(options_of(q))
            ind.append((q, f"‘{lab[hi - 1]}’ 이상", (a == hi) | (a == hi - 1)))
            ind.append((q, f"‘{lab[lo + 1]}’ 이하", (a == lo) | (a == lo + 1)))
        else:
            for c, lab in options_of(q):
                ind.append((q, f"‘{lab}’", chose(q, a, c)))
    M = np.array([m for _q, _l, m in ind], dtype=np.float64) if ind else np.zeros((0, len(sub)))
    used: set = set()
    out: dict = {}
    for q in qs:
        if not needs_reason(q):
            continue
        a = ans[q["id"]]
        base = asked(q, a) & (w > 0)
        bs = base[sub]
        den = w[base].sum()
        overall = (M[:, bs] @ ws[bs]) / max(ws[bs].sum(), 1e-9) if len(M) else np.zeros(0)
        out[q["id"]] = {}
        for code, label in options_of(q):
            m = chose(q, a, code) & base
            p = float(w[m].sum() / den) if den else 0.0
            item = {"label": label, "p": p, "n": int(m.sum()), "traits": [], "related": [], "people": []}
            out[q["id"]][code] = item
            if not m.any():
                continue
            tr = []
            if m.sum() >= 30:
                skip = "occupation_group" if people.values.get("quota") else ""
                for key in ATTRS:
                    if key == skip:
                        continue
                    c, vals = people.attr(key)
                    if not vals:
                        continue
                    ok = base & (c >= 0)
                    b = np.bincount(c[ok], weights=w[ok], minlength=len(vals)) / w[ok].sum()
                    g = np.bincount(c[m & ok], weights=w[m & ok], minlength=len(vals)) / w[m & ok].sum()
                    for i, v in enumerate(vals):
                        if g[i] - b[i] >= max(0.03, 3 * (b[i] * (1 - b[i]) / m.sum()) ** 0.5) and g[i] >= 1.12 * b[i]:
                            tr.append((float(g[i] - b[i]), str(v), float(g[i]), float(b[i])))
            item["traits"] = [t[1:] for t in sorted(tr, reverse=True)[:3]]
            ms = m[sub]
            if ms.sum() >= 30 and len(M):
                mine = (M[:, ms] @ ws[ms]) / ws[ms].sum()
                seen: set = set()
                for i in np.argsort(-np.abs(mine - overall)):
                    oq, lab, _ = ind[i]
                    if oq["id"] == q["id"] or oq["id"] in seen:
                        continue
                    if abs(mine[i] - overall[i]) < max(0.06, 3 * (overall[i] * (1 - overall[i]) / ms.sum()) ** 0.5) or len(seen) >= 2:
                        break
                    seen.add(oq["id"])
                    item["related"].append((_num(oq), lab, float(mine[i]), float(overall[i]), oq["id"]))
            cand = np.where(m)[0]
            pr = w[cand] / w[cand].sum()
            k = 2 if p >= 0.20 else 1
            pick = []
            for j in rng.choice(cand, size=60, p=pr):
                if int(j) not in used and int(j) not in pick:
                    pick.append(int(j))
                if len(pick) == k:
                    break
            pick = pick or [int(cand[0])]
            used.update(pick)
            item["people"] = pick
    return out


def who(people, i: int) -> str:
    g = people.get
    return f"{g('age', i)}세 {g('sex', i)}, {g('province', i)}, {g('occupation', i)}"


def who_long(people, i: int) -> str:
    return f"{who(people, i)}, {people.get('education_level', i)}, {people.get('marital_status', i)}"


def brief_text(survey: dict, info: dict, people) -> str:
    out = ["보기마다 한 줄씩 reasons.txt 를 쓴다. (▲ 전체보다 많은 집단, ↔ 다른 문항 답, ☺ 이 보기를 고른 페르소나: 이 사람의 말로 쓴다)"]
    for q in survey["questions"]:
        if q["id"] not in info:
            continue
        out.append(f"\n[{q['id']}] {q['text']}")
        for c, it in info[q["id"]].items():
            s = f" {c} {it['label']} {100 * it['p']:.1f}%"
            if it["traits"]:
                s += " ▲" + ", ".join(f"{v} {100 * g:.0f}%({100 * b:.0f})" for v, g, b in it["traits"])
            if it["related"]:
                s += " ↔" + "; ".join(f"{n} {l} {100 * g:.0f}%({100 * b:.0f})" for n, l, g, b, _ in it["related"])
            s += " ☺" + " / ".join(who_long(people, i) for i in it["people"])
            out.append(s)
    return "\n".join(out)


def parse(text: str) -> dict:
    """reasons.txt -> {문항: {코드: {"why": [...], "voices": [...]}}}"""
    out: dict = {}
    for ln, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split("|")]
        if len(parts) < 3 or not parts[1].lstrip("-").isdigit():
            raise SystemExit(f"reasons {ln}번째 줄 형식 오류: {line[:60]}")
        why = [p for p in parts[2:] if p and not p.startswith(('"', "“"))]
        voices = [p.strip('"“” ') for p in parts[2:] if p.startswith(('"', "“"))]
        out.setdefault(parts[0], {})[int(parts[1])] = {"why": why, "voices": voices}
    return out


def check(info: dict, got: dict) -> list[str]:
    errs, seen = [], {}
    for qid, opts in info.items():
        for c, it in opts.items():
            if it["n"] == 0:
                continue
            r = got.get(qid, {}).get(c)
            tag = f"{qid} {c}({it['label'][:12]})"
            if not r:
                errs.append(f"{tag}: 이유 없음")
                continue
            need = 1 if it["p"] < SMALL else 2
            if len(r["why"]) < need:
                errs.append(f"{tag}: 이유 {len(r['why'])}개, {need}개 필요")
            if len(r["voices"]) != len(it["people"]):
                errs.append(f"{tag}: 목소리 {len(r['voices'])}개, 페르소나는 {len(it['people'])}명")
            known = {round(100 * x) for _v, g, b in it["traits"] for x in (g, b)} | {round(100 * x) for t in it["related"] for x in t[2:4]}
            known |= {round(100 * it["p"])} | {a + b for a in list(known) for b in list(known)} | {100 - x for x in known}
            for t in r["why"]:  # 이유에 쓴 %는 재료에 있는 숫자(또는 두 숫자의 합)여야 한다
                for m in re.findall(r"(\d+(?:\.\d+)?)%", t):
                    if round(float(m)) not in known:
                        errs.append(f"{tag}: {m}% 는 재료에 없는 숫자 “{t[:40]}”")
            for t in r["why"] + r["voices"]:
                if len(t) < 15:
                    errs.append(f"{tag}: 너무 짧음 “{t}”")
                if t in seen:
                    errs.append(f"{tag}: {seen[t]} 와 같은 문장")
                seen[t] = tag
    for qid, d in got.items():
        for c in d:
            if c not in info.get(qid, {}):
                errs.append(f"{qid} {c}: 없는 보기")
    return errs
