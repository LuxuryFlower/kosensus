# kosensus

설문 질문지를 주면 한국인 합성 페르소나 100만 명 가운데 원하는 조건의 응답자를 뽑아 가상 응답을 만들고, 결과를 HTML 보고서 한 장으로 정리해 주는 Claude 스킬입니다.

- 질문지: PDF, HWP, DOCX, 텍스트 어느 것이든 Claude에 첨부
- 응답자 조건: 성별, 연령대, 지역, 직업군, 학력, 혼인 상태, 가구 형태, 직업명 키워드
- 응답자 수: 조건에 맞는 페르소나 **전원**. 모든 항목을 '전체'로 두면 100만 명이 응답합니다(표본 추출 없음)
- 응답자 유형: **일반인**(성인) 또는 **전문가**(직업명으로 근사, 직군별 할당 가능)
- 결과: A4 지면으로 조판된 HTML 보고서 한 개(표지, 조사 개요, 결과 요약, 문항별 세부 결과, 참고자료). 'PDF로 저장'으로 그대로 인쇄
- 외부 AI API를 부르지 않습니다. 응답 규칙과 해석은 대화 중인 Claude가 쓰고, 계산은 동봉한 스크립트가 합니다. API 키가 필요 없습니다.

> **가상 응답입니다.** 실제 조사를 대신하지 않습니다. 논문 본조사 데이터나 여론조사 결과로 쓰면 안 되고, 질문지를 다듬는 예비조사, 응답 분포 예상, 분석 계획 점검에 쓰는 도구입니다.

[예시 보고서 보기](examples/sample_report.html) (내려받아 브라우저로 열기)

## 설치

**Claude 앱(claude.ai, 데스크톱)**

1. [kosensus.zip](https://github.com/LuxuryFlower/kosensus/raw/main/kosensus.zip)을 받습니다(저장소 맨 위의 파일).
2. Claude 설정의 **Customize > Skills**에서 zip을 올립니다. 코드 실행 기능이 켜져 있어야 합니다.

**Claude Code**

```bash
git clone https://github.com/LuxuryFlower/kosensus.git
cp -r kosensus/kosensus ~/.claude/skills/kosensus
```

파이썬 3.9 이상과 numpy가 필요합니다. Claude 앱의 코드 실행 환경에는 기본으로 들어 있습니다. 100만 명 × 70문항 응답 생성에 20초 안팎이 걸립니다.

## 쓰는 법

질문지를 첨부하고 이렇게 말하면 됩니다.

```
이 설문 kosensus로 돌려줘. 30~40대 수도권 여성으로.
```

```
이 질문지는 방재 실무자 대상이야. 전문가 모드로 공무원 40%, 토목 기술자 40%, 연구자 20%로 뽑아서 보고서 만들어 줘.
```

Claude가 하는 일:

1. 먼저 응답자 조건 선택 화면을 띄웁니다. 응답자 유형(일반인/전문가), 지역, 성별, 혼인 상태, 연령대, 학력, 직업군, 가구 형태를 고릅니다. 항목마다 '전체'가 기본이고 세부 값을 여러 개 고를 수 있으며, 값마다 인원이 표시됩니다. 응답자 수는 묻지 않고 조건에 맞는 사람 전원이 응답합니다.
2. 질문지를 읽어 문항·보기·분기(예: "①② → 문22")·복수응답 규칙을 정리합니다. 전문가 모드면 질문지 대상에 맞는 직업명을 찾아 인원을 보여 줍니다.
3. 문항마다 응답 규칙을 씁니다. 기본 분포, 인구집단별 차이, 앞 문항 응답과의 연관, 여러 문항에 같이 작용하는 성향(예: 기후위기 우려)이 들어갑니다.
4. 규칙을 페르소나 한 명 한 명에 계산으로 적용해 응답을 만듭니다. 같은 설문·조건·시드면 결과가 같습니다.
5. 결과를 보고 해석과 문항 점검 의견을 붙여 보고서를 만듭니다.

## 보고서에 들어가는 것

| 장 | 내용 |
|---|---|
| 표지 | 조사명, 응답자 수, 대상, 조사일, 가상 응답 표시 |
| 01 조사 개요 | 조사 설계(방법·대상·할당·시드), 응답자 특성, 응답자 대비 전국 성인 비교 |
| 02 전반적인 조사결과 요약 | 핵심 발견, 문항별 대표 수치, 문항을 가로지르는 패턴, 예비조사 문항 점검, 시사점 및 제언 |
| 03 세부 조사 결과 | 문항마다 [Base: 대상, N, 문항 유형, 단위], 분포 막대, 평균·신뢰구간, 주목할 점, 차이가 큰 집단 비교 |
| 04 참고자료 | 주요 용어, 방법론, 전체 교차 분석표, 가상 응답 원자료 CSV |

예비조사 문항 점검은 천장·바닥효과, 판단 유보 과다, 분기 후 응답자 부족, 거의 선택되지 않는 보기, 기타 비중을 자동으로 잡고, Claude가 본 이중 질문·분기 누락·표현 문제를 함께 싣습니다.

## 직접 실행하기

스킬 없이 명령줄로도 쓸 수 있습니다. 설문 정의 형식은 [kosensus/references/survey_format.md](kosensus/references/survey_format.md), 응답 규칙 쓰는 법은 [kosensus/references/rubric_guide.md](kosensus/references/rubric_guide.md)에 있습니다.

```bash
cd kosensus/scripts
python kosensus.py selector --text                     # 조건 선택지와 인원
python kosensus.py parse-selection --text "지역: 서울, 경기 · 성별: 여자 · 연령대: 30대, 40대" --out filters.json
python kosensus.py options --search 토목,방재            # 조건별 인원, 직업명 찾기
python kosensus.py validate --survey ../../examples/ai_service_survey.json
python kosensus.py run --survey ../../examples/ai_service_survey.json \
  --filters ../../examples/filters_general.json --seed 1 --out run1          # 100만 명 전원
python kosensus.py stats --results run1/results.json      # 해석용 요약 수치
python kosensus.py report --results run1/results.json --out report.html
python kosensus.py export-csv --results run1/results.json --out all.csv.gz   # 전원 원자료(선택)
```

## 한계

- 응답 규칙은 공개 통계와 상식에 기댄 추정입니다. 결과의 질은 규칙의 질을 넘지 못합니다.
- 페르소나는 만 19세 이상 일반 성인을 통계 분포에 맞춰 합성한 인구입니다. 직업명은 있지만 소속 기관·경력·담당 업무는 없어서, 전문가 모드는 근사일 뿐입니다.
- 응답자 개인의 내면(가치관, 경험)을 모델링하지 않습니다. 집단 차이와 문항 간 일관성을 숫자로 흉내 냅니다.
- 조건 해당자 전원이 응답하는 전수 계산이라 표본오차는 없지만, 결과는 응답 규칙의 정확도를 넘지 못합니다.
- 직군 할당을 쓰면 표본을 뽑지 않고 가중치로 비율을 맞춥니다.

## 데이터와 라이선스

- 페르소나: NVIDIA, [Nemotron-Personas-Korea](https://huggingface.co/datasets/nvidia/Nemotron-Personas-Korea) (CC BY 4.0). 인구통계 열(성별, 나이, 시도, 권역, 직업군, 직업명, 학력, 혼인 상태, 가구 형태)만 남겨 압축했습니다(1.3MB). 만드는 방법은 `tools/build_personas.py`.
- 코드: MIT 라이선스(`LICENSE`). 데이터 출처 표기는 `NOTICE`.

## 개발

```bash
python -m unittest discover -s tests    # 시험
python tools/package_skill.py           # kosensus.zip 다시 만들기
```
