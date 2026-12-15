"""응답자 조건 선택 화면(인원 표시)과 그 답을 filters.json 으로 바꾸는 도구.

Claude 앱에서는 이 HTML 조각을 선택 화면(위젯)으로 띄운다. 사용자가 고른 결과는
'지역: 서울, 경기 · 성별: 여자 · …' 한 줄로 돌아오고, parse_answer 가 조건으로 바꾼다.
각 항목은 '전체'가 기본이며, 세부 값을 하나 이상 고르면 그 값들만 적용한다.
"""
from __future__ import annotations

import html
import re

from personas import AGE_BANDS, PersonaPool

# 화면에 보이는 순서(사용자 화면과 같게). 광주·전남은 한 칸으로 묶는다.
REGIONS = [("서울", ["서울"]), ("부산", ["부산"]), ("대구", ["대구"]), ("인천", ["인천"]), ("대전", ["대전"]),
           ("울산", ["울산"]), ("세종", ["세종"]), ("경기", ["경기"]), ("강원", ["강원"]), ("충북", ["충북"]),
           ("충남", ["충남"]), ("전북", ["전북"]), ("전남광주", ["전남", "광주"]), ("경북", ["경북"]),
           ("경남", ["경남"]), ("제주", ["제주"])]
MARITAL = ["미혼", "배우자있음", "사별", "이혼"]

# 항목 이름(data-name) -> (조건 키, 질문)
GROUPS = [
    ("응답자유형", "mode", "누구에게 물어볼까요?"),
    ("지역", "province", "어느 지역 사람에게 물어볼까요? (여러 곳 고를 수 있음)"),
    ("성별", "sex", "성별은요?"),
    ("혼인상태", "marital_status", "혼인 상태는요? (여러 개 고를 수 있음)"),
    ("연령대", "age_band", "연령대는요? (여러 개 고를 수 있음, 20대에 19세 포함)"),
    ("학력", "education_level", "학력은요? (여러 개 고를 수 있음)"),
    ("직업군", "occupation_group", "직업군은요? (여러 개 고를 수 있음)"),
    ("가구형태", "family_group", "가구 형태는요? (여러 개 고를 수 있음)"),
]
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
             '<div class="elicit-body">']
    for name, key, question in GROUPS:
        parts.append(f'<div class="elicit-group"><label class="elicit-question">{_e(question)}</label>')
        if key == "mode":
            card = ('<button type="button" class="elicit-pill" data-value="{v}"{p} style="border-radius:12px;padding:12px 14px;'
                    'display:flex;gap:10px;align-items:flex-start;text-align:left;min-width:200px;box-shadow:0 1px 2px rgba(0,0,0,0.04)">'
                    '<i class="ti ti-{icon}" style="font-size:18px" aria-hidden="true"></i><span>'
                    '<span style="font-size:13px;font-weight:500">{t}</span><br>'
                    '<span style="font-size:11px;color:var(--text-muted)">{s}</span></span></button>')
            parts.append('<div class="elicit-pills" data-name="응답자유형" data-multi="false">'
                         + card.format(v="일반인", p=' aria-pressed="true"', icon="users", t="일반인", s="만 19세 이상 성인")
                         + card.format(v="전문가", p="", icon="briefcase", t="전문가", s="질문지 대상 직업으로 근사")
                         + "</div></div>")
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
        else:
            c = counts(key)
            pills += [_pill(v, _count_label(v, c.get(v, 0))) for v in sorted(c)]
        parts.append(f'<div class="elicit-pills" data-name="{name}" data-multi="{multi}">' + "".join(pills) + "</div></div>")
    parts.append('<div class="elicit-group"><label class="elicit-question">몇 명에게 물어볼까요?</label>'
                 '<input type="range" data-name="표본수" min="100" max="2000" step="100" value="300" style="width:100%">'
                 '<div style="display:flex;justify-content:space-between;font-size:12px;color:var(--text-muted)">'
                 '<span>100명(빠른 확인)</span><span>2,000명(집단 비교)</span></div></div>')
    parts.append('</div><div class="elicit-footer"><button type="button" class="elicit-skip">전체로 진행</button>'
                 '<button type="button" class="elicit-submit">이 조건으로 진행</button></div></form>')
    return "".join(parts)


def build_text(pool: PersonaPool) -> str:
    """위젯을 띄울 수 없을 때 대화로 보여 줄 선택지 목록."""
    idx = range(pool.n)
    lines = ["응답자 조건을 골라 주세요. 항목마다 '전체' 또는 세부 값(여러 개 가능)을 말씀해 주시면 됩니다."]
    c = dict(pool.breakdown(idx, "province"))
    lines.append("- 응답자 유형: 일반인 / 전문가(질문지 대상 직업으로 근사)")
    lines.append("- 지역: 전국 전체 / " + ", ".join(f"{l} {sum(c.get(v, 0) for v in vs):,}" for l, vs in REGIONS))
    lines.append("- 성별: 전체 / 남자 / 여자")
    for name, key, _ in GROUPS[3:]:
        cc = dict(pool.breakdown(idx, key))
        order = AGE_BANDS if key == "age_band" else MARITAL if key == "marital_status" else sorted(cc)
        lines.append(f"- {name}: 전체 / " + ", ".join(f"{v} {cc.get(v, 0):,}" for v in order))
    lines.append("- 표본 수: 기본 300명 (100~2,000)")
    return "\n".join(lines)


def parse_answer(text: str) -> tuple[dict, int | None]:
    """'설문 응답자 details — 지역: 서울, 경기 · 성별: 여자 · 표본수: 500' -> (filters, n).
    대화로 받은 답('지역: 서울, 경기 / 연령대: 30대')도 같은 방식으로 읽는다."""
    text = text.replace("\n", " · ")
    text = re.sub(r"^.*?details\s*[—-]\s*", "", text)
    label_to = {name.replace(" ", ""): key for name, key, _ in GROUPS}
    label_to.update({"혼인상태": "marital_status", "가구형태": "family_group", "표본수": "n", "응답자유형": "mode"})
    filters: dict = {"mode": "general"}
    n = None
    for part in re.split(r"\s*[·/|]\s*(?=[가-힣A-Za-z ]+\s*:)", text):
        if ":" not in part:
            continue
        label, val = part.split(":", 1)
        key = label_to.get(label.strip().replace(" ", ""))
        if not key:
            continue
        vals = [v.strip() for v in re.split(r"[,，、]", val) if v.strip()]
        vals = [re.sub(r"\s+[\d,]+$", "", v) for v in vals]  # '서울 185,228' 처럼 인원이 붙어 와도
        if key == "n":
            digits = re.sub(r"\D", "", val)
            n = int(digits) if digits else None
            continue
        if key == "mode":
            filters["mode"] = "expert" if any("전문가" in v for v in vals) else "general"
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
    return filters, n
