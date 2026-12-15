---
name: kosensus
description: 설문 질문지(PDF·HWP·DOCX·텍스트)를 받아 한국인 합성 페르소나 100만 명 중 조건(성별·연령·지역·직업·학력 등, 일반인 또는 전문가)에 맞는 표본의 가상 응답을 만들고 HTML 보고서 한 장으로 낸다. 설문 예비조사, 문항 점검, 응답 분포 미리보기, "이 설문 돌려봐", "가상 설문", "페르소나 설문", "kosensus" 요청에 쓴다.
---

# kosensus — 한국인 페르소나 가상 설문

질문지를 받아 → 응답자 조건을 고르고 → 가상 응답을 만들어 → HTML 보고서 한 장으로 준다.
응답자는 NVIDIA Nemotron-Personas-Korea(통계청 분포 기반 합성 인구 100만 명, CC BY 4.0)에서 뽑는다.
**결과는 실제 응답이 아니다.** 예비조사·문항 점검·분포 예상용이라는 점을 처음과 끝에 분명히 말한다.

**외부 AI API 를 부르지 않는다.** 응답 규칙·해석·문항 점검은 지금 대화 중인 Claude 가 직접 쓰고,
응답 생성·통계·보고서는 동봉한 스크립트가 계산한다. API 키·계정 정보를 요구하거나 파일에 적지 않는다.

스크립트는 파이썬 표준 라이브러리만 쓴다(설치 없음). 모든 명령은 이 스킬 폴더 기준:
`python scripts/kosensus.py <명령>` (스킬 경로를 앞에 붙여 실행. 결과 파일은 작업 폴더에 둔다)

## 작업 순서

### 1. 질문지 읽기 → survey.json 초안

- 첨부 파일을 읽는다(PDF·DOCX·HWP·이미지). 표 안의 척도, 보기 번호, "※ ①② → 문22" 같은 분기, "모두 골라", "2개까지"를 놓치지 않는다.
- `references/survey_format.md` 형식으로 옮긴다. 아직 `rubric` 은 비워 둔다.
- 사용자에게 짧게 확인: 문항 수, 섹션, 읽어낸 분기·복수응답 규칙, 애매한 곳(있으면). 길게 나열하지 않는다.

### 2. 응답자 조건 정하기

먼저 `python scripts/kosensus.py options` 로 인원을 확인하고, 사용자에게 묻는다(선택지 질문 도구가 있으면 그걸로, 한 번에):

1. **응답자 유형**: 일반인(성인 전체 또는 조건) / 전문가(직업으로 근사)
2. **조건**: 성별, 연령대, 시도·권역, 직업군, 학력 등 — 고르지 않으면 전국 성인
3. **표본 수**: 기본 300 (100~2000. 집단 비교를 많이 볼수록 크게)
4. **집단 비교 기준**: 기본 일반인 = 성별·연령대, 전문가 = 연령대·직업군

전문가를 고르면:
- 질문지의 대상(예: "방재시설 계획·설계·관리 실무자")에 맞는 직업 키워드를 Claude 가 제안한다.
  `python scripts/kosensus.py options --search 토목,방재,행정,도시` 로 실제 직업명과 인원을 본다.
- `occupation_keywords`(포함), `occupation_exclude`(예: "전직", "단순 종사원")로 거르고 `expert_label` 에 집단 설명을 적는다.
- 조건에 맞는 인원이 표본 수보다 적으면 알리고 키워드를 넓히거나 표본을 줄인다.
- 페르소나는 일반 성인 합성 인구라 실제 전문가 집단과 다르다는 점을 한 줄로 알린다.

filters.json 예:

```json
{"mode": "general", "sex": ["여자"], "age_band": ["30대", "40대"], "region_group": ["수도권"]}
{"mode": "expert", "expert_label": "방재·토목·공공행정 실무자(근사)",
 "occupation_keywords": ["토목", "방재", "지방행정", "국가행정", "도시 계획"],
 "occupation_exclude": ["전직", "단순 종사원"], "age_min": 25, "age_max": 64}
```

쓸 수 있는 키: `mode`, `sex`, `age_band`, `age_min`, `age_max`, `province`, `region_group`, `occupation_group`, `education_level`, `marital_status`, `family_group`, `occupation_keywords`, `occupation_exclude`, `expert_label`. 값 표기는 `options` 결과 그대로.

사용자가 자리에 없거나 "알아서"라고 하면: 질문지 대상에 맞춰 정하고(전문가 대상이면 전문가 모드), 보고서 요약 첫 줄에 고른 조건과 이유를 적는다.

### 3. 응답 규칙 쓰기

`references/rubric_guide.md` 를 읽고 문항마다 `rubric` 을 채운다. 핵심:
- 근거가 있는 문항은 공개 조사 분포에 맞추고 `basis` 에 적는다. 검색 도구가 있으면 핵심 문항 몇 개는 찾아본다.
- 설명 상자를 읽고 답한다는 점, 앞 문항과의 일관성(`answer_drivers`, `latent_factors`), 분기 대상자의 특성을 반영한다.
- 집단 차이는 근거 있는 것만, 작게.

`python scripts/kosensus.py validate --survey survey.json` 이 OK 가 될 때까지 고친다.

### 4. 실행

```
python scripts/kosensus.py run --survey survey.json --filters filters.json --n 300 --seed 1 --out run1
python scripts/kosensus.py stats --results run1/results.json
```

`stats` 의 긍정률·보기 비율이 규칙을 쓸 때 의도한 값과 크게 다르면(예: 의도 70%인데 45%) `mean`·로짓을 고쳐 다시 돌린다. 한 번에 몰아서 고친다.

### 5. 해석 메모 → 보고서

보고서는 A4 지면 조판 문서다: 표지 → 01 조사 개요(설계·응답자 특성·표본 대비 모집단) → 02 전반적인 조사결과 요약(핵심 발견·문항별 대표 수치·문항을 가로지르는 패턴·예비조사 문항 점검·시사점) → 03 세부 조사 결과(문항별 [Base] 표기·분포·주목할 점·차이가 큰 집단 비교) → 04 참고자료(용어·방법론·전체 교차 분석표). 브라우저에서 'PDF로 저장'하면 지면 그대로 인쇄된다.

`stats` 결과를 보고 `notes.json` 을 쓴다. 모든 칸은 선택이며 빈 칸은 자동 요약으로 채워진다:

```json
{"summary": [{"headline": "핵심 발견 한 줄(수치 포함)", "detail": "근거·맥락 한두 문장"}],
 "insights": [{"title": "문항을 가로지르는 패턴", "body": "두세 문장", "confidence": "HIGH 또는 MEDIUM", "evidence": ["문21", "문32"]}],
 "pretest": [{"q": "문51", "kind": "응답 방식", "msg": "번호를 직접 쓰게 하면 무응답이 늘 수 있어 보기형을 권함"}],
 "implications": "시사점 및 제언(줄바꿈 가능)",
 "sections": {"S1": "섹션 한두 문장 해석"},
 "questions": {"Q21": {"text": "문항 해석 한 줄", "notable": "주목할 점"}}}
```

- `summary` 3~6개, `insights` 2~4개. `insights` 는 여러 문항을 묶어야 보이는 것만. HIGH 는 여러 문항이 같은 방향을 가리킬 때.
- `notable`(주목할 점)은 수치를 다시 읽는 말이 아니라, 1위·평균만 보면 놓치는 것(쏠림, 하위 응답, 분기로 줄어든 표본), 이 결과로 판단하면 안 되는 것, 결론 전에 더 볼 것 중 하나. "전략을 수립해야 한다" 같은 일반 제언은 쓰지 않는다.
- `pretest` 에는 자동 점검이 못 보는 것: 이중 질문, 유도 표현, 분기 누락·오류, 보기 누락·중복, 척도 표기 불일치, 응답 부담.
- 수치는 `stats` 결과에 있는 것만 쓴다. 합계·차이를 새로 말하려면 results.json 에서 계산해 확인한 뒤 쓴다.
- "실제로 ○○%가 그렇다"처럼 실측처럼 쓰지 않는다.

```
python scripts/kosensus.py report --results run1/results.json --notes notes.json --out kosensus_report.html
```

### 6. 전달

- HTML 파일 하나를 사용자에게 준다(지면 조판, 그래프·표·원자료 CSV 내장. 인터넷이 없으면 시스템 글꼴로 열림).
- 답장은 짧게: 응답자 조건과 인원, 눈에 띄는 결과 2~3개, 문항 점검에서 고칠 만한 것 1~3개, "가상 응답이라 예비조사용" 한 줄.
- 조건을 바꿔 다시 보고 싶다고 하면 survey.json 은 그대로 두고 filters 만 바꿔 다시 실행한다(같은 시드면 비교가 쉽다).

## 지켜야 할 것

- 보고서의 "가상 응답" 경고와 출처 표기(NVIDIA Nemotron-Personas-Korea, CC BY 4.0)를 지우지 않는다.
- 가상 결과를 실제 조사 결과·논문 데이터·여론으로 제시하도록 돕지 않는다. 그런 요청이면 예비조사 용도로만 쓸 수 있다고 말한다.
- 특정 실존 인물·단체의 의견을 흉내 내는 용도로 쓰지 않는다.
- 질문지 원문 파일과 결과는 사용자 것이다. 다른 곳에 올리지 않는다.
