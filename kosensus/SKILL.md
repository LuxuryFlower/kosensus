---
name: kosensus
description: 설문 질문지(PDF·HWP·DOCX·텍스트)를 받아 한국인 합성 페르소나 100만 명 중 조건(성별·연령·지역·직업·학력 등, 일반인 또는 전문가)에 맞는 페르소나 전원(모두 전체면 100만 명)의 가상 응답을 만들고 A4 지면 HTML 보고서로 낸다. 설문 예비조사, 문항 점검, 응답 분포 미리보기, "이 설문 돌려봐", "가상 설문", "페르소나 설문", "kosensus" 요청에 쓴다.
---

# kosensus — 한국인 페르소나 가상 설문

질문지를 받아 → 응답자 조건을 고르고 → 가상 응답을 만들어 → HTML 보고서 한 장으로 준다.
응답자는 NVIDIA Nemotron-Personas-Korea(통계청 분포 기반 합성 인구 100만 명, CC BY 4.0)에서 뽑는다.
**결과는 실제 응답이 아니다.** 예비조사·문항 점검·분포 예상용이라는 점을 처음과 끝에 분명히 말한다.

**외부 AI API 를 부르지 않는다.** 응답 규칙·해석·문항 점검은 지금 대화 중인 Claude 가 직접 쓰고,
응답 생성·통계·보고서는 동봉한 스크립트가 계산한다. API 키·계정 정보를 요구하거나 파일에 적지 않는다.

**응답자는 조건에 맞는 페르소나 전원**이다(표본을 뽑지 않는다). 모든 항목이 '전체'면 1,000,000명이 응답한다. 응답자 수를 묻지 않는다.

스크립트는 파이썬 3.9 이상과 numpy 를 쓴다(Claude 앱 코드 실행 환경에 기본으로 있다. 없으면 `pip install numpy`). 100만 명 × 70문항 응답 생성이 20초 안팎이다. 모든 명령은 이 스킬 폴더 기준:
`python scripts/kosensus.py <명령>` (스킬 경로를 앞에 붙여 실행. 결과 파일은 작업 폴더에 둔다)

## 작업 순서

### 1. 먼저 응답자 조건 선택 화면을 띄운다

스킬을 쓰면 **가장 먼저** 응답자 조건을 고르게 한다. 항목: 응답자 유형(일반인/전문가), 지역, 성별, 혼인 상태, 연령대, 학력, 직업군, 가구 형태. 응답자 수는 묻지 않는다(조건 해당자 전원). 항목마다 **'전체'가 기본으로 선택**돼 있고, 세부 값을 하나 이상(지역·연령대 등은 여러 개) 고를 수 있다. 값 옆에 100만 명 기준 인원이 붙는다.

- 선택 화면 위젯을 띄울 수 있는 환경(Claude 앱의 시각화 위젯 `show_widget` 등)이면:
  `python scripts/kosensus.py selector` 가 출력한 HTML 조각을 **그대로** 위젯 내용으로 넘긴다(고치지 않는다). 띄운 뒤에는 "고르고 '이 조건으로 진행'을 누르세요. 그동안 질문지를 읽어 둘게요." 한 줄만 쓰고 끝낸다.
- 위젯이 없으면: `python scripts/kosensus.py selector --text` 결과를 그대로 보여 주고 답을 받는다. 선택지 도구(질문 카드)는 보기 수가 적어 이 용도에 맞지 않으니 쓰지 않는다.
- 사용자가 첫 메시지에 이미 조건을 말했으면("30~40대 수도권 여성") 화면을 띄우지 않고 그 조건으로 간다. 인원을 말해도 조건 해당자 전원으로 하며, 그 점을 한 줄로 알린다.

선택 결과는 `설문 응답자 details — 지역: 서울, 경기 · 성별: 여자 · …` 같은 한 줄로 돌아온다(대화로 받은 답도 같은 형식이면 된다). 그대로 넘겨 조건 파일을 만든다:

```
python scripts/kosensus.py parse-selection --text "<받은 한 줄>" --out filters.json
```

- '전체'만 고른 항목은 조건 없음. '전체'와 세부 값을 같이 골랐으면 세부 값만 적용한다.
- '전남광주'는 광주와 전남 둘 다로 바뀐다. 연령대 '20대'에는 19세가 포함된다.
- `parse-selection` 이 응답자 수(`respondents`)를 같이 알려 준다. 이 숫자를 사용자에게 한 줄로 알린다(예: "조건에 맞는 페르소나 53,541명 전원이 응답합니다"). 1,000명 미만이면 집단 비교가 약해진다고 덧붙인다.
- 사용자가 '전체로 진행'(건너뛰기)을 누르면 전국 성인 100만 명 전원으로 간다.

### 2. 질문지 읽기 → survey.json, 전문가 모드면 직업 조건 추가

- 첨부 파일을 읽는다(PDF·DOCX·HWP·이미지). 표 안의 척도, 보기 번호, "※ ①② → 문22" 같은 분기, "모두 골라", "2개까지"를 놓치지 않는다.
- `references/survey_format.md` 형식으로 옮긴다. 아직 `rubric` 은 비워 둔다.
- 사용자에게 짧게 확인: 문항 수, 섹션, 읽어낸 분기·복수응답 규칙, 애매한 곳(있으면). 길게 나열하지 않는다.

응답자 유형이 **전문가**면 filters.json 에 직업 조건을 더한다:
- 질문지의 대상(예: "방재시설 계획·설계·관리 실무자")에 맞는 직업 키워드를 Claude 가 정한다.
  `python scripts/kosensus.py options --search 토목,방재,행정,도시` 로 실제 직업명과 인원을 본다.
- `occupation_keywords`(포함), `occupation_exclude`(예: "전직", "단순 종사원"), `expert_label`(집단 설명)을 넣는다. 직군별 비율을 맞추려면 `quotas` 를 쓴다.
- 페르소나는 일반 성인 합성 인구라 실제 전문가 집단과 다르다는 점을 한 줄로 알린다.

filters.json 예(전문가):

```json
{"mode": "expert", "expert_label": "방재·토목·공공행정 실무자(근사)", "sex": ["여자"],
 "occupation_keywords": ["토목", "방재", "지방행정", "국가행정", "도시 계획"],
 "occupation_exclude": ["전직", "단순 종사원"], "age_min": 25, "age_max": 64,
 "quotas": [{"label": "공공행정", "share": 0.5, "occupation_keywords": ["행정"]},
            {"label": "토목·방재 기술자", "share": 0.5, "occupation_keywords": ["토목", "방재"]}]}
```

쓸 수 있는 키: `mode`, `sex`, `age_band`, `age_min`, `age_max`, `province`, `region_group`, `occupation_group`, `education_level`, `marital_status`, `family_group`, `occupation_keywords`, `occupation_exclude`, `expert_label`, `quotas`. 값 표기는 `options` 결과 그대로.

### 3. 응답 규칙 쓰기

`references/rubric_guide.md` 를 읽고 문항마다 `rubric` 을 채운다. 핵심:
- 먼저 `python scripts/kosensus.py priors --survey survey.json` 으로 문항마다 비슷한 실제 설문(KGSS·통계청 사회조사)의 성별·연령별 응답을 본다.
- likert·single 은 **보기별 전체 비율을 `target` 으로 직접** 적는다(합 1). `mean`·로짓으로 간접 조절하지 않는다.
- 같은 문항의 과거 실측이 `priors` 에 있으면 가장 최근 회차의 비율을 그대로 쓰고(추세를 늘리지 않는다), 집단별 값은 `group_targets` 로 옮긴다(가감점으로 어림하지 않는다).
- 같은 질문 묶음(예: "기관 신뢰 1~16", "직업 가치 1~10")은 묶음 요인을 만들어 `factor_loadings` 0.5 로 묶는다. 참고 자료에 같은 문항이 있으면 그 문항의 공통 성향 부하(F·S·T)를 작은 값까지 모두 옮긴다. 이렇게 해야 교차분석(문항 A × 문항 B)이 실제처럼 나온다.
- **성별·연령·학력(`edu3`) 차이는 모든 문항에 적는다.** 방향과 크기는 `priors` 의 실측을 따르고, 상식과 다르면 실측을 따른다. 비슷한 실측이 없거나 차이가 없다고 보면 `no_group_diff` 에 근거를 쓴다.
- 근거가 있는 문항은 공개 조사 분포에 맞추고 `basis` 에 적는다. 검색 도구가 있으면 핵심 문항 몇 개는 찾아본다.
- 설명 상자를 읽고 답한다는 점, 앞 문항과의 일관성(`answer_drivers`, `latent_factors`), 분기 대상자의 특성을 반영한다.

`python scripts/kosensus.py validate --survey survey.json` 이 OK 이고 경고가 없을 때까지 고친다. 그다음 `python scripts/kosensus.py check --survey survey.json --filters filters.json` 으로 비율·집단 방향이 의도대로인지 본다(10만 명, 몇 초). 문항마다 "→ 가장 기운 집단" 줄을 읽고, 의도한 방향과 반대면 가감점 부호를 고친다(척도 첫 보기가 긍정 끝이면 부호가 뒤집힌다).

정확도가 중요한 조사(보고서를 밖에 낼 때)는 규칙을 처음부터 한 번 더 따로 써서(`survey_b.json`, 앞의 것을 보지 않고) `python scripts/kosensus.py merge --surveys survey.json survey_b.json --out survey_m.json` 으로 평균한 뒤 그것을 돌린다. 한 번 쓴 규칙은 실행마다 1%p 안팎 흔들리고, 두 번 평균이 어느 한 번보다 실측에 가까웠다.

### 4. 실행

```
python scripts/kosensus.py run --survey survey.json --filters filters.json --seed 1 --out run1
python scripts/kosensus.py stats --results run1/results.json
```

`stats` 의 보기 비율·집단 차이가 의도와 크게 다르면 규칙을 고쳐 다시 돌린다. 한 번에 몰아서 고친다.

### 5. 해석 메모 → 보고서

보고서는 A4 지면 조판 문서다: 표지 → 01 조사 개요(설계·응답자 특성·응답자 대비 전국 성인) → 02 전반적인 조사결과 요약(핵심 발견·문항별 대표 수치·문항을 가로지르는 패턴·예비조사 문항 점검·시사점) → 03 세부 조사 결과(문항별 [Base] 표기·분포·주목할 점·차이가 큰 집단 비교) → 04 참고자료(용어·방법론·전체 교차 분석표). 브라우저에서 'PDF로 저장'하면 지면 그대로 인쇄된다.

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

- 결과는 `run1/results.json`(설문·조건) + `run1/answers.npz`(응답 배열). 보고서에는 무작위 1,000명 원자료 CSV가 들어간다. 전원 원자료가 필요하면 `python scripts/kosensus.py export-csv --results run1/results.json --out all.csv.gz` (100만 명이면 수십 MB).
- 전수라 표본오차가 없다. 해석할 때 "오차범위" 같은 말을 쓰지 않는다. 불확실성은 응답 규칙(추정)에서 온다고 말한다.
- 직군 할당(quotas)이 있으면 표본을 뽑지 않고 가중치로 맞춘다. 비율·평균은 가중, N은 실제 인원이다.

### 6. 전달

- HTML 파일 하나를 사용자에게 준다(지면 조판, 그래프·표·원자료 CSV 내장. 인터넷이 없으면 시스템 글꼴로 열림).
- 답장은 짧게: 응답자 조건과 인원, 눈에 띄는 결과 2~3개, 문항 점검에서 고칠 만한 것 1~3개, "가상 응답이라 예비조사용" 한 줄.
- 조건을 바꿔 다시 보고 싶다고 하면 선택 화면을 다시 띄우고, survey.json 은 그대로 둔 채 filters 만 바꿔 다시 실행한다(같은 시드면 비교가 쉽다).

## 지켜야 할 것

- 보고서의 "가상 응답" 경고와 출처 표기(NVIDIA Nemotron-Personas-Korea, CC BY 4.0)를 지우지 않는다.
- 가상 결과를 실제 조사 결과·논문 데이터·여론으로 제시하도록 돕지 않는다. 그런 요청이면 예비조사 용도로만 쓸 수 있다고 말한다.
- 특정 실존 인물·단체의 의견을 흉내 내는 용도로 쓰지 않는다.
- 질문지 원문 파일과 결과는 사용자 것이다. 다른 곳에 올리지 않는다.
