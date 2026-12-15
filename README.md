# kosensus

설문 질문지를 주면 한국인 합성 페르소나 100만 명 가운데 원하는 조건의 응답자를 뽑아 가상 응답을 만들고, 결과를 HTML 보고서 한 장으로 정리해 주는 Claude 스킬입니다.

- 질문지: PDF, HWP, DOCX, 텍스트 어느 것이든 Claude에 첨부
- 응답자 조건: 성별, 연령대, 시도·권역, 직업군, 학력, 혼인 상태, 가구 형태, 직업명 키워드
- 응답자 유형: **일반인**(성인) 또는 **전문가**(직업명으로 근사, 직군별 할당 가능)
- 결과: 문항별 분포·평균·95% 신뢰구간, 집단별 비교, 예비조사 문항 점검, 가상 응답 원자료 CSV가 들어 있는 HTML 한 장

> **가상 응답입니다.** 실제 조사를 대신하지 않습니다. 논문 본조사 데이터나 여론조사 결과로 쓰면 안 되고, 질문지를 다듬는 예비조사, 응답 분포 예상, 분석 계획 점검에 쓰는 도구입니다.

[예시 보고서 보기](examples/sample_report.html) (내려받아 브라우저로 열기)

## 설치

**Claude 앱(claude.ai, 데스크톱)**

1. [Releases](https://github.com/LuxuryFlower/kosensus/releases)에서 `kosensus.zip`을 받습니다. 저장소를 받았다면 `kosensus` 폴더를 zip으로 묶어도 됩니다.
2. Claude 설정의 **Customize > Skills**에서 zip을 올립니다. 코드 실행 기능이 켜져 있어야 합니다.

**Claude Code**

```bash
git clone https://github.com/LuxuryFlower/kosensus.git
cp -r kosensus/kosensus ~/.claude/skills/kosensus
```

파이썬 3.9 이상만 있으면 됩니다. 추가로 설치할 패키지는 없습니다.

## 쓰는 법

질문지를 첨부하고 이렇게 말하면 됩니다.

```
이 설문 kosensus로 돌려줘. 30~40대 수도권 여성 300명으로.
```

```
이 질문지는 방재 실무자 대상이야. 전문가 모드로 공무원 40%, 토목 기술자 40%, 연구자 20%로 뽑아서 보고서 만들어 줘.
```

Claude가 하는 일:

1. 질문지를 읽어 문항·보기·분기(예: "①② → 문22")·복수응답 규칙을 정리합니다.
2. 응답자 조건을 묻습니다. 전문가 모드면 질문지 대상에 맞는 직업명을 찾아 인원을 보여 줍니다.
3. 문항마다 응답 규칙을 씁니다. 기본 분포, 인구집단별 차이, 앞 문항 응답과의 연관, 여러 문항에 같이 작용하는 성향(예: 기후위기 우려)이 들어갑니다.
4. 규칙을 페르소나 한 명 한 명에 계산으로 적용해 응답을 만듭니다. 같은 설문·조건·시드면 결과가 같습니다.
5. 결과를 보고 해석과 문항 점검 의견을 붙여 보고서를 만듭니다.

## 보고서에 들어가는 것

- 핵심 요약, 응답자 구성
- 문항별 결과: 척도형은 분포 막대·평균·상위 응답 비율(같은 척도 문항은 한 그래프로 묶음), 선택형은 보기별 비율, 숫자형은 평균·중앙값·사분위, 주관식은 주제별 비율과 예시 문장
- 집단별 보기: 성별·연령대(일반인), 할당 집단·연령대(전문가) 등. 차이가 큰 문항에 표시
- 예비조사 문항 점검: 천장·바닥효과, 판단 유보 과다, 분기 후 응답자 부족, 거의 선택되지 않는 보기, 기타 비중. Claude가 본 이중 질문·분기 누락·표현 문제도 함께
- 방법·한계·데이터 출처, 가상 응답 원자료 CSV 내려받기

## 직접 실행하기

스킬 없이 명령줄로도 쓸 수 있습니다. 설문 정의 형식은 [kosensus/references/survey_format.md](kosensus/references/survey_format.md), 응답 규칙 쓰는 법은 [kosensus/references/rubric_guide.md](kosensus/references/rubric_guide.md)에 있습니다.

```bash
cd kosensus/scripts
python kosensus.py options --search 토목,방재            # 조건별 인원, 직업명 찾기
python kosensus.py validate --survey ../../examples/ai_service_survey.json
python kosensus.py run --survey ../../examples/ai_service_survey.json \
  --filters ../../examples/filters_general.json --n 300 --seed 1 --out run1
python kosensus.py stats --results run1/results.json      # 해석용 요약 수치
python kosensus.py report --results run1/results.json --out report.html
```

## 한계

- 응답 규칙은 공개 통계와 상식에 기댄 추정입니다. 결과의 질은 규칙의 질을 넘지 못합니다.
- 페르소나는 만 19세 이상 일반 성인을 통계 분포에 맞춰 합성한 인구입니다. 직업명은 있지만 소속 기관·경력·담당 업무는 없어서, 전문가 모드는 근사일 뿐입니다.
- 응답자 개인의 내면(가치관, 경험)을 모델링하지 않습니다. 집단 차이와 문항 간 일관성을 숫자로 흉내 냅니다.
- 신뢰구간은 가상 표본 안의 흔들림만 나타냅니다.

## 데이터와 라이선스

- 페르소나: NVIDIA, [Nemotron-Personas-Korea](https://huggingface.co/datasets/nvidia/Nemotron-Personas-Korea) (CC BY 4.0). 인구통계 열(성별, 나이, 시도, 권역, 직업군, 직업명, 학력, 혼인 상태, 가구 형태)만 남겨 압축했습니다(1.3MB). 만드는 방법은 `tools/build_personas.py`.
- 코드: MIT 라이선스(`LICENSE`). 데이터 출처 표기는 `NOTICE`.

## 개발

```bash
python -m unittest discover -s tests    # 시험
python tools/package_skill.py           # dist/kosensus.zip
```
