"""응답자 조건 선택 화면(인원 표시)과 그 답을 filters.json 으로 바꾸는 도구.

Claude 앱에서는 이 HTML 조각을 선택 화면(위젯)으로 띄운다. 사용자가 고른 결과는
'지역: 서울, 경기 · 성별: 여자 · …' 한 줄로 돌아오고, parse_answer 가 조건으로 바꾼다.
각 항목은 '전체'가 기본이며, 세부 값을 하나 이상 고르면 그 값들만 적용한다.
응답자 수는 묻지 않는다: 조건에 맞는 페르소나 전원이 응답한다(모두 '전체'면 100만 명).
"""
from __future__ import annotations

import html
import re

import population
from personas import AGE_BANDS, PersonaPool

# 화면에 보이는 순서(사용자 화면과 같게). 광주·전남은 한 칸으로 묶는다.
REGIONS = [("서울", ["서울"]), ("부산", ["부산"]), ("대구", ["대구"]), ("인천", ["인천"]), ("대전", ["대전"]),
           ("울산", ["울산"]), ("세종", ["세종"]), ("경기", ["경기"]), ("강원", ["강원"]), ("충북", ["충북"]),
           ("충남", ["충남"]), ("전북", ["전북"]), ("전남광주", ["전남", "광주"]), ("경북", ["경북"]),
           ("경남", ["경남"]), ("제주", ["제주"])]
EDU = ["무학", "초등학교", "중학교", "고등학교", "2~3년제 전문대학", "4년제 대학교", "대학원"]
MARITAL = ["미혼", "배우자있음", "사별", "이혼"]

# 항목 이름(data-name) -> (조건 키, 질문, 설명)
GROUPS = [
    ("기준연도", "base_year", "언제 시점으로 물어볼까요?",
     "그 해의 인구 비율로 계산하고, 그 해까지 나온 실제 조사와 사건만 참고합니다."),
    ("대상직업", "mode", "특정 직업에게만 묻는 질문지인가요?",
     "‘질문지 대상 직업만’을 고르면 Claude가 질문지를 읽고 맞는 직업을 찾아 보여 줍니다."),
    ("지역", "province", "어느 지역 사람에게 물어볼까요?", "여러 곳을 고를 수 있습니다."),
    ("성별", "sex", "성별을 좁힐까요?", "한쪽만 묻고 싶을 때 고르세요."),
    ("혼인상태", "marital_status", "혼인 상태를 좁힐까요?", "여러 개를 고를 수 있습니다."),
    ("연령대", "age_band", "연령대를 좁힐까요?", "여러 개를 고를 수 있습니다. 20대에 19세가 들어 있습니다."),
    ("학력", "education_level", "학력을 좁힐까요?", "여러 개를 고를 수 있습니다."),
    ("직업군", "occupation_group", "직업군을 좁힐까요?", "여러 개를 고를 수 있습니다."),
    ("가구형태", "family_group", "가구 형태를 좁힐까요?", "여러 개를 고를 수 있습니다."),
]
HOWTO = ["처음에는 전부 ‘전체’로 골라져 있습니다. 그대로 진행하면 전국 성인 100만 명이 답합니다.",
         "좁히고 싶은 항목만 누르세요. 한 항목에서 여러 개를 고르면 그중 하나라도 해당하는 사람이 답합니다.",
         "두 항목 이상을 고르면 모두 해당하는 사람만 답합니다. 예: 여자 + 30대 = 30대 여자.",
         "옆의 숫자는 그 값에 해당하는 사람 수입니다."]
PRO = "질문지 대상 직업만"
ALL = "전체"


def _e(s) -> str:
    return html.escape(str(s), quote=True)


def _pill(value: str, label: str, pressed: bool = False) -> str:
    on = ' aria-pressed="true"' if pressed else ""
    return f'<button type="button" class="elicit-pill" data-value="{_e(value)}"{on}>{label}</button>'


def _count_label(name: str, n: int) -> str:
    return f'{_e(name)} <span style="color:var(--text-muted)">{n:,}</span>'


def build_form(pool: PersonaPool) -> str:
    """선택 화면 HTML 조각. 값마다 100만 명 기준 인원을 붙인다."""
    idx = range(pool.n)

    def counts(key):
        return dict(pool.breakdown(idx, key))

    parts = ['<h2 class="sr-only">설문 응답자 조건을 고르는 화면</h2>',
             '<form class="elicit"><div class="elicit-header" data-icon><span>설문 응답자 details</span></div>',
             '<div class="elicit-body">',
             '<div style="font-size:12px;line-height:1.7;color:var(--text-muted);margin-bottom:8px">'
             '<strong style="color:var(--text-primary)">고르는 방법</strong><ol style="margin:4px 0 0;padding-left:18px">'
             + "".join(f"<li>{_e(t)}</li>" for t in HOWTO) + "</ol></div>"]
    for name, key, question, desc in GROUPS:
        parts.append(f'<div class="elicit-group"><label class="elicit-question">{_e(question)}</label>'
                     f'<div style="font-size:12px;color:var(--text-muted);margin:2px 0 6px">{_e(desc)}</div>')
        if key == "base_year":
            pills = [_pill(str(y), f'{y}년{" (최신)" if y == population.LATEST else ""} '
                                   f'<span style="color:var(--text-muted)">{_e(population.info(y)["label"])} 인구</span>',
                           y == population.LATEST) for y in reversed(population.YEARS)]
            parts.append(f'<div class="elicit-pills" data-name="{name}" data-multi="false">' + "".join(pills) + "</div></div>")
            continue
        if key == "mode":
            parts.append(f'<div class="elicit-pills" data-name="{name}" data-multi="false">'
                         + _pill("일반 성인", "아니요, 일반 성인에게", True) + _pill(PRO, "예, 질문지 대상 직업만") + "</div></div>")
            continue
        multi = "false" if key == "sex" else "true"
        pills = [_pill(ALL, ("전국 전체" if key == "province" else ALL), True)]
        if key == "province":
            c = counts("province")
            pills += [_pill(lab, _count_label(lab, sum(c.get(v, 0) for v in vals))) for lab, vals in REGIONS]
        elif key == "age_band":
            c = counts("age_band")
            pills += [_pill(v, _count_label(v, c.get(v, 0))) for v in AGE_BANDS]
        elif key == "marital_status":
            c = counts(key)
            pills += [_pill(v, _count_label(v, c.get(v, 0))) for v in MARITAL]
        elif key == "education_level":
            c = counts(key)
            pills += [_pill(v, _count_label(v, c.get(v, 0))) for v in EDU]
        else:
            c = counts(key)
            pills += [_pill(v, _count_label(v, c.get(v, 0))) for v in sorted(c)]
        parts.append(f'<div class="elicit-pills" data-name="{name}" data-multi="{multi}">' + "".join(pills) + "</div></div>")
    parts.append('</div><div class="elicit-footer"><button type="button" class="elicit-skip">전체로 진행</button>'
                 '<button type="button" class="elicit-submit">이 조건으로 진행</button></div></form>')
    return "".join(parts)


def build_text(pool: PersonaPool) -> str:
    """위젯을 띄울 수 없을 때 대화로 보여 줄 선택지 목록."""
    idx = range(pool.n)
    lines = ["누구에게 물어볼지 골라 주세요."] + [f"{i}. {t}" for i, t in enumerate(HOWTO, 1)] + [""]
    desc = {k: d for _n, k, _q, d in GROUPS}
    c = dict(pool.breakdown(idx, "province"))
    lines.append("- 기준연도: " + " / ".join(f"{y}{'(최신, 기본)' if y == population.LATEST else ''}" for y in reversed(population.YEARS))
                 + f" — {desc['base_year']}")
    lines.append(f"- 대상직업: 일반 성인(기본) / {PRO} — {desc['mode']}")
    lines.append("- 지역: 전국 전체 / " + ", ".join(f"{l} {sum(c.get(v, 0) for v in vs):,}" for l, vs in REGIONS))
    lines.append("- 성별: 전체 / 남자 / 여자")
    for name, key, _q, _d in GROUPS[4:]:
        cc = dict(pool.breakdown(idx, key))
        order = AGE_BANDS if key == "age_band" else MARITAL if key == "marital_status" else EDU if key == "education_level" else sorted(cc)
        lines.append(f"- {name}: 전체 / " + ", ".join(f"{v} {cc.get(v, 0):,}" for v in order))
    lines.append("답 예시: 기준연도: 2026 · 지역: 서울, 경기 · 연령대: 30대, 40대 (안 적은 항목은 전체)")
    return "\n".join(lines)


def parse_answer(text: str) -> dict:
    """'설문 응답자 details — 지역: 서울, 경기 · 성별: 여자' -> filters. 응답자는 조건 해당자 전원.
    대화로 받은 답('지역: 서울, 경기 / 연령대: 30대')도 같은 방식으로 읽는다."""
    text = text.replace("\n", " · ")
    text = re.sub(r"^.*?details\s*[—-]\s*", "", text)
    label_to = {name.replace(" ", ""): key for name, key, _q, _d in GROUPS}
    label_to.update({"혼인상태": "marital_status", "가구형태": "family_group", "응답자유형": "mode"})
    filters: dict = {"mode": "general", "base_year": population.LATEST}
    for part in re.split(r"\s*[·/|]\s*(?=[가-힣A-Za-z ]+\s*:)", text):
        if ":" not in part:
            continue
        label, val = part.split(":", 1)
        key = label_to.get(label.strip().replace(" ", ""))
        if not key:
            continue
        vals = [v.strip() for v in re.split(r"[,，、]", val) if v.strip()]
        vals = [re.sub(r"\s+[\d,]+$", "", v) for v in vals]  # '서울 185,228' 처럼 인원이 붙어 와도
        if key == "mode":
            filters["mode"] = "expert" if any("전문가" in v or "대상 직업" in v for v in vals) else "general"
            continue
        if key == "base_year":
            m = re.search(r"\d{4}", val)
            if m:
                filters["base_year"] = int(m.group())
            continue
        picked = [v for v in vals if v not in (ALL, "전국 전체", "전국")]
        if not picked:
            continue  # 전체
        if key == "province":
            out = []
            for v in picked:
                hit = next((vs for lab, vs in REGIONS if lab == v), [v])
                out += hit
            picked = out
        filters[key] = picked
    return filters
