# Cell Studio

[English](README.md)

배터리 충방전기 raw data를 읽어 voltage profile, cycle 지표, dQ/dV를 계산하고, 편집 가능한 OriginLab 프로젝트(`.opju`)로
내보내는 Windows 데스크톱 앱입니다. 화면은 한국어입니다.

![합성 데모 데이터를 연 Voltage profile 탭](docs/images/01_voltage_profile.png)

*모든 화면은 합성 데모 데이터이며 실제 측정값이 아닙니다.*

## 풀려는 문제

충방전기가 내보낸 파일은 시간, 전압, 용량이 이어지는 긴 표입니다. 그림 하나를 만들려면 충전과 방전 구간을 나누고, cycle별 용량과 효율을
계산하고, 질량이나 면적으로 정규화한 뒤, 셀마다 같은 그래프를 Origin에서 다시 만들어야 합니다. 이 과정의 실수는 눈에 잘 띄지
않습니다. 없는 구간이 0으로 그려지거나, 계산한 전류를 측정값으로 착각하거나, 임의로 가정한 1C로 C-rate를 적는 경우입니다.

Cell Studio는 이 과정을 한곳에서 처리하고, 원본 행과의 연결을 남깁니다. 값이 계산값이거나, 없거나, 데이터로 뒷받침되지 않으면 그렇다고 표시합니다.

## 기능

- **가져오기**: 끌어다 놓거나 폴더를 고릅니다. 상위 폴더를 고르면 여러 셀을 한꺼번에 읽고, 실패한 셀만 표시한 뒤 나머지는 계속합니다.
- **지원하는 raw data 형식 2종**
  - `ContinuationData.csv`와 선택 사항인 `CycleData.csv` (파일에 제조사 이름이 없어 제조사는 '미확정'으로 표시)
  - 원아테크(WonATech) 보고서 텍스트 `<이름>_DC.txt`, `<이름>_CYC.txt` (cp949, 탭 구분). `_CYC` 요약만 있으면 cycle 지표만 보여 주고 곡선은 만들지 않습니다.
- **컬럼 매핑 표**: 원본 컬럼마다 단위와 변환, 그리고 측정값, 계산값, 장비 보고값, 없음 중 무엇인지 보여 줍니다.
- **Cycle 지표**: 용량, coulombic efficiency, retention, 에너지, 평균 및 median 전압, hysteresis, CV 용량비, 추정 DCIR, capacity fade fitting, 전류가 같은 연속 cycle 묶음.
- **dQ/dV**: 구간별로 계산하며 voltage bin과 Savitzky-Golay 평활을 조절할 수 있습니다.
- **정규화**: 활물질 질량, 전극 질량, 면적 기준. 사용자가 입력한 값만 씁니다.
- **여러 셀 겹쳐 보기**와 방전 용량의 평균 ± SD.
- **Origin 내보내기**: 그래프마다 워크북 하나와 편집 가능한 native plot을 만듭니다. 페이지, 축, 글꼴, 범례, 색을 조절할 수 있습니다.
- **프로젝트 파일**: 설정, 원본 경로, SHA-256 fingerprint를 저장합니다. 열 때 원본에서 다시 계산하고, 원본이 바뀌었으면 알립니다.

| | |
|---|---|
| ![dQ/dV 탭](docs/images/02_dqdv.png) | ![Rate capability 탭](docs/images/03_rate_capability.png) |
| dQ/dV. 방전은 관례대로 음수 | 전류별 cycle 묶음. 1C 전류를 입력했기 때문에 C-rate로 표시됨 |
| ![컬럼 매핑 탭](docs/images/05_column_mapping.png) | ![Origin 탭](docs/images/04_origin_export.png) |
| 원아테크 형식 셀의 컬럼 매핑 | Origin 내보내기 설정과 생성 예정 그래프 |

## 빠른 시작

Windows, Python 3.11 이상 (3.13.5에서 확인).

```
run.bat
```

처음 실행하면 이 폴더에 `.venv`를 만들고 `requirements.txt`를 설치합니다. 합성 데모 셀을 바로 열려면 다음과 같이 실행합니다.

```
run.bat examples
```

셀 4개가 열립니다. CSV 형식의 rate test 1개와 원아테크 형식 3개이고, 그중 하나는 요약 파일만 있습니다.
`python examples/make_demo_data.py`를 실행하면 고정된 seed로 같은 파일을 다시 만듭니다.

Origin 탭은 라이선스가 있는 Origin 설치가 필요합니다. 나머지 기능은 Origin 없이 동작합니다.

## 동작 방식

```mermaid
flowchart LR
  A[Raw 파일] --> B[parsers<br>형식 감지, 컬럼 매핑, 구간 나누기]
  B --> C[calculations<br>구간, cycle 표, 곡선]
  C --> D[GraphSpec]
  D --> E[Matplotlib 미리보기]
  D --> F[job.json]
  F --> G[Origin worker 프로세스<br>COM + LabTalk]
  G --> H[.opju, 선택 시 이미지]
```

```
cellstudio/
  models/        표준 기록 schema, 셀 메타데이터, 분석 설정
  parsers/       파서 등록, continuation_csv.py, wonatech.py
  calculations/  core.py, 전극 종류별 기본값
  origin/        서식 preset, 그래프 명세, COM worker, 프로세스 실행기
  projects/      프로젝트 파일, 최신 여부 확인
  ui/            메인 창, 위젯, 백그라운드 작업
examples/        합성 데모 데이터와 생성 스크립트
tests/           pytest
tools/           GUI 자체 점검, 화면 캡처, Origin 점검
```

새 형식을 추가하려면 `ParserBase`를 상속해 `detect`와 `parse`를 구현하고 `register()`를 호출한 뒤, `parsers/__init__.py`에서 import합니다.

## 설계에서 정한 것

- **Origin은 별도 프로세스에서 실행합니다.** GUI가 `job.json`을 쓰고 worker를 띄우면, worker가 COM으로 자기 Origin을 새로 엽니다. 그동안에도 GUI를 쓸 수 있고, 제한 시간과 취소 버튼이 있습니다.
- **기존 `.opju`는 완성된 파일로만 교체합니다.** 임시 이름으로 저장한 뒤 바꿔 넣고, 다시 열어 graph page 수와 plot 수를 요청한 값과 대조합니다.
- **없는 값은 비워 둡니다.** 없는 구간은 0이나 옆 cycle 값으로 채우지 않습니다. NaN으로 두고 경고를 냅니다.
- **계산값은 계산값이라고 표시합니다.** 파일에 전류 컬럼이 없으면 ΔQ/Δt로 구하고 계산값으로 표시합니다. C-rate는 사용자가 1C를 정한 뒤에만 나옵니다.
- **장비 요약값은 계산값 옆에 함께 보여 줍니다.** 차이가 있으면 알리고, 보정하지는 않습니다.
- **dQ/dV는 기록 순서를 유지합니다.** 전압이 bin 이상 움직인 점만 쓰고 전압순으로 정렬하지 않습니다. 비단조 구간은 그대로 보이고 경고도 나옵니다.
- **Cycle 번호가 고유하다고 가정하지 않습니다.** 내부 식별자를 따로 두어, 번호가 다시 시작돼도 두 cycle이 합쳐지지 않습니다.
- **그래프 명세는 하나입니다.** Matplotlib 미리보기와 Origin worker가 같은 `GraphSpec`을 읽습니다.

계산 정의는 앱의 `③ 분석 → 요약 · 정의` 탭에도 나옵니다.

## 테스트

```
.venv\Scripts\python -m pytest tests -q
```

마지막 로컬 실행 결과는 **31개 통과**, 실패 0, 건너뜀 0입니다 (Python 3.13.5, Windows 11). 테스트는 합성 데이터만 씁니다. 두 형식의 파싱, 단위 변환,
도함수를 아는 곡선으로 확인하는 dQ/dV, 데모 파일에서 따로 읽은 값과의 대조, 구간 누락, cycle 번호 재시작, 프로젝트 저장과 열기를 다룹니다.

`tools/gui_selftest.py`는 데모 셀로 실제 메인 창을 조작합니다. Origin 없이 돌린 마지막 실행에서 17개 항목이 모두 통과했습니다.
`--origin`을 주면 `.opju` 생성까지 점검하는데, 이 저장소를 준비하면서 그 부분은 실행하지 않았습니다.

GitHub Actions 설정은 `.github/workflows/tests.yml`에 있습니다.

## 한계

- 위의 두 형식만 지원합니다. Neware, Maccor, Arbin, BioLogic, LAND 파서는 없습니다.
- 개발 기록에 확인 환경으로 적힌 버전은 Origin 2020 (9.7.0.185, 64-bit)입니다. 다른 버전은 확인하지 않았고, 자동 테스트는 Origin 내보내기를 다루지 않습니다.
- Origin 결과물에서 투명 배경과 오차 막대는 지원하지 않습니다. SD 값은 워크북에 들어갑니다.
- DCIR은 휴지 뒤의 전압 변화로 구한 추정값이며 기록 간격에 따라 달라집니다.
- 평활은 점 간격이 일정하다고 가정합니다. Voltage bin을 적용한 뒤의 간격은 대략만 일정합니다.
- 원아테크 파일에서 각 구간의 첫 기록 이전 짧은 구간은 첫 기록 전압으로 적분합니다.
- Origin 작업을 취소하거나 제한 시간을 넘기면, 작업 시작 뒤에 자동화로 새로 뜬 다른 Origin도 함께 종료됩니다.
- 화면은 한국어만 지원하며 설치 프로그램은 없습니다.

## 만든 방식

배터리 연구자인 작성자가 요구사항을 정하고 작업을 지휘했습니다. 코드와 문서는 AI 코딩 도구인 Claude Code로 작성했습니다.

이 공개본은 비공개 버전을 정리한 것입니다. 미공개 측정 파일을 쓰던 테스트는 합성 데이터 테스트로 바꾸었습니다.

## 라이선스

Copyright (c) 2026 Jeong-Rae Jo (조정래). All rights reserved. 소스는 포트폴리오 열람용으로 공개합니다. 자세한 내용은 [LICENSE](LICENSE)를 보세요.
외부 라이브러리는 각자의 라이선스를 따릅니다. [THIRD_PARTY.md](THIRD_PARTY.md)를 보세요.
