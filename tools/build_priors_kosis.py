"""KOSIS 공유서비스(OpenAPI)로 받은 통계표(전국, 특성별)를 kosensus 참고 자료 항목으로 바꾼다.

입력: 표마다 JSON 하나({"t": 표 정보, "rows": [{C1_NM, C2_NM, ITM_NM, PRD_DE, DT, UNIT_NM}, ...]}).
       받는 방법은 README 참고(statisticsData getMeta + Param/statisticsParameterData, 행정구역은 전국만).
출력: 참고 자료 항목 목록(JSON). build_priors_kgss.py --kosis-json 으로 합친다.
보기별 비율(%)이 합 100 근처인 표만 쓴다(복수응답·평균·인원수 표는 뺀다).
"""
import glob
import json
import re
import sys
from collections import defaultdict

AGES = ["20대", "30대", "40대", "50대", "60대", "70대 이상"]
ORD_WORDS = ("매우", "약간", "다소", "비교적", "보통", "전혀", "별로", "항상", "자주", "가끔", "그렇다", "만족", "불만족",
             "충분", "부족", "높", "낮", "좋", "나쁘", "증가", "감소", "안전", "불안")
SRC = {"101": "통계청 사회조사", "417": "사회통합실태조사"}


def norm(s):
    return re.sub(r"[\s\u00a0]+", "", str(s or ""))


def age_key(lab):
    s = norm(lab)
    if "*" in s:
        return None
    m = re.fullmatch(r"(\d+)[∼~\-](\d+)세", s)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        if b < 20:
            return None
        if a >= 70:
            return ("70+", a)
        if a >= 60 and b <= 69:
            return ("60대", a) if (a, b) == (60, 69) else ("60sub", a)
        if a >= 19 and b <= 29:
            return ("20대", a)
        if b - a == 9 and a % 10 == 0:
            return (f"{a}대", a)
        return None
    m = re.fullmatch(r"(\d+)세이상", s)
    if m:
        a = int(m.group(1))
        return {60: ("60+", a), 65: ("65+", a), 70: ("70+", a), 80: ("80+", a)}.get(a)
    return None


def edu_key(lab):
    s = norm(lab)
    if "*" in s:
        return None
    if s in ("초졸이하", "초등학교이하", "초졸", "무학"):
        return "low1"
    if s in ("중졸", "중학교", "중졸이하"):
        return "low2" if s != "중졸이하" else "중졸 이하"
    if s in ("고졸", "고등학교"):
        return "고졸"
    if s in ("대졸이상", "대학이상", "대졸", "대학교이상"):
        return "대졸 이상"
    return None


def clean_title(t):
    t = re.sub(r",?\s*\d+세\s*이상\s*(?:인구|가구주|취업자|임금근로자)?[^,)]*(?=\))", "", t)
    t = re.sub(r"\(\s*\)", "", t)
    return re.sub(r"\s+", " ", t).strip()


def convert(files):
    out, skipped = [], defaultdict(int)
    for f in files:
        d = json.load(open(f, encoding="utf-8"))
        rows, t = d.get("rows") or [], d["t"]
        if not rows:
            skipped["no rows"] += 1
            continue
        rows = [r for r in rows if (r.get("UNIT_NM") or "%") in ("%", "퍼센트")]
        if not rows:
            skipped["unit"] += 1
            continue
        dims = [k for k in ("C1", "C2", "C3") if rows[0].get(k + "_OBJ_NM")]
        def has_sex(k):
            vals = {norm(r.get(k + "_NM")) for r in rows}
            return ("남자" in vals and "여자" in vals) or ("남" in vals and "여" in vals)
        gdim = next((k for k in dims if has_sex(k)), None) or \
            next((k for k in dims if "특성" in str(rows[0][k + "_OBJ_NM"]) or "응답자" in str(rows[0][k + "_OBJ_NM"])), None)
        rdim = next((k for k in dims if k != gdim and any(w in str(rows[0][k + "_OBJ_NM"]) for w in ("행정", "시도", "지역"))), None)
        rest = [k for k in dims if k not in (gdim, rdim)]
        multi_itm = len({r.get("ITM_NM") for r in rows}) > 1
        if multi_itm:
            odim, sdim = "ITM", (rest[0] if rest else None)
        elif rest:
            odim, sdim = rest[-1], (rest[0] if len(rest) > 1 else None)
        else:
            skipped["shape"] += 1
            continue
        if gdim is None:
            skipped["no group dim"] += 1
            continue
        seen = defaultdict(int)
        for r in rows:
            if rdim and norm(r.get(rdim + "_NM")) not in ("전국", "계"):
                continue
            key = (r.get(sdim + "_NM") if sdim else None, r.get("PRD_DE"), norm(r.get(gdim + "_NM")),
                   norm(r.get("ITM_NM") if odim == "ITM" else r.get(odim + "_NM")))
            seen[key] += 1
        if any(v > 1 for v in seen.values()):
            skipped["duplicate labels"] += 1  # 한 표에 여러 문항의 보기가 같은 이름으로 섞인 경우
            continue
        cube = defaultdict(lambda: defaultdict(dict))  # (sub, year) -> group label -> {option: value}
        items = []
        names = {}
        for r in rows:
            if rdim and norm(r.get(rdim + "_NM")) not in ("전국", "계"):
                continue
            ov = r.get("ITM_NM") if odim == "ITM" else r.get(odim + "_NM")
            it = norm(ov)
            names[it] = str(ov).strip()
            if it not in items:
                items.append(it)
            try:
                v = float(str(r.get("DT")).replace(",", ""))
            except ValueError:
                v = 0.0
            cube[(r.get(sdim + "_NM") if sdim else None, r.get("PRD_DE"))][norm(r.get(gdim + "_NM"))][it] = v
        opts = [i for i in items if i not in ("계", "전체", "합계") and not re.search(r"평균|점수|\(점\)|명\)|천명", i)]
        if len(opts) < 2:
            skipped["options"] += 1
            continue
        SUBMARK = ("-", "·", "•", "＝", "=", "ㆍ", "※")
        base_opts = [o for o in opts if o != "소계" and not names[o].lstrip().startswith(SUBMARK)
                     and not re.search(r"횟수|권수|시간|금액|비용|\(인원\)|\(명\)", names[o])]
        for (sub, yr), groups in cube.items():
            tot = groups.get("계") or groups.get("전체") or groups.get("전체평균")
            if not tot:
                skipped["no total"] += 1
                continue
            opts = [o for o in base_opts if o in tot and any(g.get(o, 0) > 0 for g in groups.values())]
            binary = None
            if len(opts) == 1 and 0 < tot.get(opts[0], 0) < 100:
                binary = opts[0]  # 예: '독서함' 62.1% -> [독서함, 하지 않음]
            elif len(opts) < 2:
                skipped["options"] += 1
                continue
            s = sum(tot.get(o, 0) for o in opts)
            if binary is None and not 95 <= s <= 105:
                skipped["sum"] += 1
                continue

            def dist(g):
                if binary:
                    p_ = g.get(binary)
                    return None if p_ is None else [round(p_ / 100, 3), round(1 - p_ / 100, 3)]
                v = [g.get(o, 0.0) for o in opts]
                ss = sum(v)
                return [round(x / ss, 3) for x in v] if ss > 0 else None
            age_parts, edu_parts, sex = {}, {}, {}
            for lab, g in groups.items():
                if lab in ("남자", "남"):
                    sex["남자"] = dist(g)
                elif lab in ("여자", "여"):
                    sex["여자"] = dist(g)
                ak = age_key(lab)
                if ak:
                    age_parts[ak[0]] = dist(g)
                ek = edu_key(lab)
                if ek:
                    edu_parts[ek] = dist(g)
            age = {k: age_parts[k] for k in ("20대", "30대", "40대", "50대") if age_parts.get(k)}
            if age_parts.get("60대"):
                age["60대"] = age_parts["60대"]
            elif age_parts.get("60+"):
                age["60대"] = age_parts["60+"]
            if age_parts.get("70+"):
                age["70대 이상"] = age_parts["70+"]
            elif age_parts.get("65+"):
                age["70대 이상"] = age_parts["65+"]
            elif age_parts.get("60+"):
                age["70대 이상"] = age_parts["60+"]
            edu = {}
            if edu_parts.get("중졸 이하"):
                edu["중졸 이하"] = edu_parts["중졸 이하"]
            elif edu_parts.get("low1") and edu_parts.get("low2"):
                edu["중졸 이하"] = [round((a + b) / 2, 3) for a, b in zip(edu_parts["low1"], edu_parts["low2"])]
            for k in ("고졸", "대졸 이상"):
                if edu_parts.get(k):
                    edu[k] = edu_parts[k]
            sex = {k: v for k, v in sex.items() if v}
            if len(sex) < 2:
                skipped["no sex"] += 1
                continue
            lab = [names[o] for o in opts] if not binary else [names[binary], "그렇지 않음(해당 없음)"]
            ordinal = not binary and len(opts) >= 3 and sum(any(w in x for w in ORD_WORDS) for x in lab) >= len(opts) - 1
            title = clean_title(t["name"]) + (f" - {sub}" if sub and norm(sub) not in ("계", "전체") else "")
            out.append({"id": f"KOSIS-{t['tbl']}-{norm(sub) or 'x'}-{yr}", "var": f"{t['tbl']}:{norm(sub)}",
                        "src": SRC.get(t["org"], t["org"]), "y": int(str(yr)[:4]), "t": title,
                        "domain": " > ".join(t.get("path", [])[1:]), "o": lab, "ord": ordinal, "n": 0,
                        "all": dist(tot), "sex": sex, "age": age, "edu": edu})
    return out, dict(skipped)


if __name__ == "__main__":
    items, sk = convert(sorted(glob.glob(sys.argv[1] + "/*.json")))
    json.dump(items, open(sys.argv[2], "w", encoding="utf-8"), ensure_ascii=False)
    print(len(items), "entries", len({i["var"] for i in items}), "questions; skipped", sk)
