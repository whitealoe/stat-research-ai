# Phase 2.4.1 구현 및 검증 보고서

작성일: 2026-12-07

## 완료 항목

- 대시보드 논문 목록에 제목·초록 검색과 정렬(최근 갱신, 출판일, 관련성 점수, 제목 / 오름차순·내림차순)을 추가했습니다. 검색 문자열은 SQL 파라미터로 처리하고 `%`, `_`, `\`는 escape합니다. 정렬 기준은 허용 목록에서만 SQL에 포함됩니다. 페이지 건수와 목록 조회는 같은 필터를 사용합니다.
- Streamlit 프로세스의 Ollama 관련성 평가와 초록/원문 요약을 하나의 lock으로 직렬화했습니다. 다른 세션이 5초 안에 lock을 얻지 못하면 한국어 재시도 안내를 표시합니다. 이 제한은 한 Python 프로세스 안에서만 동작합니다.
- README의 잘못된 CLI 역할 안내를 실제 선택지(`general_summary`, `deep_analysis`)에 맞췄습니다. `relevance`는 별도의 검색 관련성 평가 경로라고 밝혔습니다.
- 실제 출처·Ollama·PDF를 쓰는 격리형 UI 검증기 `scripts/validate_phase_2_4_1_live.py`를 추가했습니다. 기본 `config.yaml`, `data/papers.db`, `data/pdf`를 수정하지 않습니다.

## 데이터 보호 및 변경 전 기준선

- 작업 시작 시 Git 작업 트리는 이미 여러 수정·미추적 파일을 포함한 상태였습니다. 그 변경을 되돌리거나 덮어쓰지 않았습니다. 이번 요청과 직접 관련된 기존 파일만 필요한 구간을 수정했습니다.
- 기존 `.venv`를 그대로 사용했습니다(Python 3.13.9).
- 기본 SQLite DB를 SQLite online backup으로 `data/backups/papers_before_phase_2_4_1_20261207.db`에 복사했습니다. 백업 시 `PRAGMA integrity_check` 결과는 `ok`였고 파일 크기는 868,352 bytes였습니다.
- 통합 검증은 임시 경로를 사용했습니다. 종료 후 기본 DB와 백업 모두 `integrity_check=ok`, `papers` 행 수 30개로 같음을 확인했습니다.

## 테스트 결과

### 모의·회귀 테스트

- 변경 전: `PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -v` — 68개 통과.
- 변경 후: 동일한 전체 명령 — 70개 통과.
- 신규 검증: 필터 텍스트 검색과 허용 정렬 기준, 잘못된 정렬 열 거부, 동시 Ollama 호출 lock 거부.
- `PYTHONPATH=src .venv/bin/python -m compileall -q src tests scripts` — 통과.
- `git diff --check` — 통과.
- `.venv/bin/python run_summarizer.py --help` — 실제 CLI에 `--role {general_summary,deep_analysis}`만 표시됨을 확인했습니다.
- `PYTHONPATH` 없이 실행한 첫 테스트 시도는 import 오류로 실패했습니다. 프로젝트의 실제 테스트 실행 명령대로 `PYTHONPATH=src`를 적용한 결과를 기준선으로 기록했습니다.

### 실제 API 호출

임시 YAML과 `/tmp/statresearch-phase241.sqlite`를 사용해 실제 다중 출처 검색을 별도로 실행했습니다.

| 출처 | API 결과 | 실제 호출 | 재시도 | 검색 시간 |
|---|---:|---:|---:|---:|
| OpenAlex | 2편 | 1회 | 0회 | 0.90초 |
| PubMed | 2편 | 2회 | 0회 | 1.43초 |
| arXiv | 2편 | 1회 | 0회 | 4.59초 |

원천 검색 결과 6건은 중복 통합되어 SQLite에 논문 5편으로 저장됐고 CSV도 5행으로 생성됐습니다. 임시 DB 무결성은 `ok`였습니다. 검색 속도는 해당 실행 한 번의 값이며 일반적인 API 성능을 의미하지 않습니다.

### 실제 Ollama 및 Streamlit AppTest E2E

`PYTHONPATH=src .venv/bin/python scripts/validate_phase_2_4_1_live.py`가 실제 네트워크와 localhost 권한으로 완료됐습니다.

- 실제 OpenAlex, PubMed, arXiv 세 출처 검색: 5편 SQLite 저장.
- 실제 Ollama 모델: `qwen3:8b`. 실제 관련성 평가, 세 출처 각각의 초록 분석 3건, 원문 Map-Reduce 분석 완료.
- 실제 공개 arXiv PDF: `OPSurv: Orthogonal Polynomials Quadrature Algorithm for Survival Analysis`, 1,589,124 bytes, 13페이지. UI 버튼으로 다운로드·파싱 후 원문 분석.
- 완료 분석을 UI에서 다시 호출했을 때 분석 행 수가 증가하지 않아 기존 분석 경로가 재사용됨을 확인.
- AI 초안의 검토 완료, 즐겨찾기 및 읽음 상태를 UI에서 변경하고 DB에서 재조회.
- 논문 선택 후 Markdown/CSV 다운로드 버튼을 실행.
- 종료된 저장소 연결을 다시 열어 원문 분석 행을 조회했고 `PRAGMA integrity_check=ok` 확인.

이 검증은 Streamlit `AppTest`가 화면 위젯을 조작하는 자동 UI 통합 시험입니다. 브라우저 파일 다운로드가 실제 파일로 저장되는지, 사람이 의미상 인용을 검토했는지, OS 차원에서 앱 프로세스를 종료·재시작했는지는 확인하지 않았습니다. 따라서 기능 상태는 `INTEGRATION_TESTED`로 기록하고 `VERIFIED`로 올리지 않았습니다.

## 남은 과제 및 미실시 항목

- 실제 브라우저에서 수동 전체 흐름, 파일 다운로드, 새 프로세스 재시작 검증.
- 사용자 PDF 업로드 UI 전체 시나리오(C). 서비스와 업로드 저장 경로는 기존 합성 PDF 테스트만 수행했습니다.
- 사람 검증 골드셋으로 모델 평가(E). 골드 데이터가 없어 실제 Precision/Recall/F1은 계산하지 않았습니다.
- 실제 API/Ollama 장애 발생 후 복구 시나리오(G). 모의 오류·재시도 회귀 테스트만 통과했습니다.
- 12개 메뉴 기반 화면 구성, 분석 필드 직접 수정/버전 이력, 취소 가능한 작업 큐, 세부 진행률, 시스템 상태·통합 로그 화면, 다중 세션 부하, DB 백업 복구 리허설.
- 관련성 평가 정확도 및 AI 생성 요약의 의미상 정확성은 전문가가 확인하지 않았습니다.

Phase 3 RAG, 추천, Research Gap 및 정기 자동화는 추가하지 않았습니다.

## 실행 방법

일반 회귀 테스트:

```bash
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -v
```

실제 API/Ollama/PDF UI 통합 시험(오래 걸릴 수 있으며 인터넷 및 Ollama 로컬 서버 필요):

```bash
PYTHONPATH=src .venv/bin/python scripts/validate_phase_2_4_1_live.py
```
