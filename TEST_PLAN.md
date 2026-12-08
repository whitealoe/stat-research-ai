# Phase 2.4 사용자 시나리오 기반 E2E 검증 계획

상태: Phase 2.4.5 실통합 검증 수행 (2026-12-08). 아래 최신 결과는 문서 끝의 Phase 2.4.5 보충 기록을 기준으로 합니다. 실제 API/Ollama/PDF 시험은 격리 DB를 사용했으며 브라우저 수동 검수와 실제 앱 프로세스 재시작은 별도입니다.

## 판정 방법

- `MOCK_TESTED`: 테스트에서 네트워크/Ollama 대신 모의 응답을 사용해 오류·저장·화면 동작을 확인.
- `INTEGRATION_TESTED`: 실제 출처/Ollama/PDF를 이용해 해당 계층이 실행됐으나 전체 화면 사용자 여정은 아님.
- `VERIFIED`: 사용자가 실제 화면에서 시작해 저장 결과를 확인하고, 재시작 뒤에도 동일 결과를 다시 열어봄.
- 네트워크/localhost 권한이 막히면 실제 통합 칸은 `BLOCKED` 또는 `NOT_RUN`으로 남기고 아래 사용자의 로컬 실행 명령으로 분리합니다. 모의 테스트를 실제 API 통과로 바꾸지 않습니다.

## 안전한 실제 실행 환경

실제 검증은 기본 `data/papers.db`를 건드리지 않도록 임시 설정과 DB를 씁니다.

1. `config.yaml`을 `/tmp/statresearch-phase24.yaml`로 복사합니다.
2. 복사본의 `database.path`를 `/tmp/statresearch-phase24.sqlite`, `openalex.output_csv`를 `/tmp/statresearch-phase24.csv`, `pdf.storage_path`를 `/tmp/statresearch-phase24-pdf`로 바꿉니다.
3. 첫 시험은 검색 키워드 1개, 결과 수 2~3편, 짧은 날짜 범위로 설정합니다. 실제 외부 API 이용 한도를 존중합니다.
4. 환경이 허용하면 Ollama를 로컬에서 실행하고 `ollama list`에 사용할 모델이 있는지 확인합니다. 연결 상태만 조회하려면 다음을 사용합니다.

```bash
ollama list
curl --fail --silent --show-error --max-time 3 http://127.0.0.1:11434/api/tags
```

다중 출처 실제 검색:

```bash
PYTHONPATH=src .venv/bin/python run_multi_search.py --config /tmp/statresearch-phase24.yaml
```

임시 DB의 첫 논문을 모델 하나로 요약:

```bash
PYTHONPATH=src .venv/bin/python run_summarizer.py --config /tmp/statresearch-phase24.yaml --database /tmp/statresearch-phase24.sqlite --limit 1 --output /tmp/statresearch-phase24-analysis.jsonl
```

동일 논문 모델 대응 벤치마크(모델은 로컬 설치된 것만 지정):

```bash
PYTHONPATH=src .venv/bin/python run_summarizer.py --config /tmp/statresearch-phase24.yaml --database /tmp/statresearch-phase24.sqlite --benchmark --paper-index 1 --models qwen3:8b,qwen3:14b --output /tmp/statresearch-phase24-benchmark.jsonl
```

임시 설정으로 대시보드를 띄웁니다.

```bash
STATRESEARCH_CONFIG=/tmp/statresearch-phase24.yaml .venv/bin/python -m streamlit run run_dashboard.py
```

공개 API 실행이 네트워크 정책으로 막히면 앱 기능을 통과 처리하지 않습니다. 현재 테스트는 저장소를 변경하지 않는 모의 실행으로 확인할 수 있습니다.

```bash
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -v
```

## 시나리오별 계획

| ID | 사용자 여정 / 사전조건 | 단계 및 기대 결과 | 현재 증거 | 필요한 추가 검증 |
|---|---|---|---|---|
| A. 검색→초록 분석 | 임시 DB, 실제 세 API, Ollama | 세 출처 검색·중복 통합 → 저장 → 관련성 평가 → 초록 3편 분석 → 캐시·상태 확인 | Phase 2.4.5 AppTest 실제 검색 5편, 출처 3개, Qwen3:8B 분석 3편, 캐시/상태 유지 | PASS · 브라우저 수동 검수와 OS 앱 재시작은 별도 |
| B. 검색→공개 PDF 분석 | 임시 DB, 공개 PDF, 네트워크/Ollama | 검색 → PDF 확보·파싱 → 원문 분석 → 페이지 근거와 저장 조회 | Phase 2.4.5 AppTest에서 Deep Survival Analysis 13페이지 실제 다운로드/파싱·Qwen3:8B 원문 분석·DB 재접속 | PASS · 의미 정확성 전문가 판정은 미실시 |
| C. 사용자 PDF 업로드→분석 | 임시 DB, 공개 PDF bytes | 상세 → 파일 업로드 → 검증/파싱 → 원문 분석 → DB 조회 | Phase 2.5.1 전용 검증기가 실제 공개 arXiv PDF 8페이지를 UI 업로더로 올려 Qwen3:8B 원문 분석·페이지 근거·DB·무결성 확인 후 종료 코드 0 반환 | PASS · 실제 수동 브라우저 업로드 별도 |
| D. 분석/근거 검토 | 완료 분석, 원문/초록 보유 | AI 초안·근거 확인 → 검토 상태 저장 | 실제 초록 결과 3편에 검토 완료 상태를 저장하고 재조회 | PASS · 전문가 의미 검토/본문 직접 편집은 미실시 |
| E. 골드셋→모델 비교 평가 | 동일 논문, 설치 모델 2개, 사람 검증 골드 | 골드 작성/검증 → 모델 대응 평가 → 점수와 내보내기 | 실제 모델 평가 UI에서 공개 초록을 Qwen3.5:9B·Qwen3:8B로 실행하고 JSONL/다운로드 확인. UI 단위 시험은 미검증 골드의 평가 차단 확인 | 벤치마크 부분 PASS; 공식 점수는 사람 검증 골드가 없어 BLOCKED. 14B는 별도 시험에서 메모리 예약 기준으로 skip |
| F. 저장·보고서 | 검색 결과 및 분석 | 선택 논문 Markdown/CSV 내보내기 → 실제 DB 비교 | AppTest에서 실제 검색/분석 데이터 선택 및 두 다운로드 컨트롤 클릭, 예외 없이 완료 | PASS · 브라우저 파일 저장 후 열기 확인은 미실시 |
| G. API/Ollama 장애 후 복구 | 격리 DB/설정 | 오류 기록 → 복구 후 재시도 → 캐시 보존 | Phase 2.5.1: 429→503→200 및 timeout 주입, 임시 localhost Ollama protocol endpoint timeout→복구, 잘못된 JSON 거부, 실제 worker subprocess 강제 종료 후 작업 복구/완료 데이터 보존 | 제어 주입 및 worker 복구 PASS; 사용 중인 Ollama daemon 자체를 중단한 시험은 영향 방지를 위해 미실시 |
| H. 재시작 후 데이터 유지 | 격리 DB | 검색·분석 → 서버 종료/재시작 → 작업 복구·상태 조회 | 실제 localhost Streamlit 서버 종료·재시작; `running` 검색 job 복구 후 OpenAlex 3편 완료, 분석·즐겨찾기·읽음·검토 상태 지속, 중복 검색 후 논문 수 3 유지, 무결성 `ok` | PASS · 최초 주입의 malformed payload harness 실패는 수정 입력으로 재실행 완료 |

## E2E 승인 기준

각 시나리오는 아래 모든 항목을 확인한 경우에만 `VERIFIED`로 올립니다.

1. 사용자 입력 및 화면의 진행/오류 문구가 명확합니다.
2. 기존 서비스 계층만 호출하고 데이터가 격리된 SQLite에 기록됩니다.
3. 실제 실행에서 생성된 결과의 출처·범위·모델/설정이 추적됩니다.
4. 새로고침/재시작 이후 저장 결과가 다시 조회됩니다.
5. 실패를 주입했을 때 오류가 사용자에게 설명되고 재시도로 복구됩니다.
6. 해당 시나리오의 자동화된 회귀 테스트와 실제 UI 검증 증거가 모두 있습니다.

## Phase 2.4.5 보충 결과 (2026-12-08)

- 시나리오 분류: A/B/D/F `PASS`; C 앱 흐름은 `PASS`(단, 임시 실행기의 마지막 JSON 출력에서 `NameError`); E 모델 벤치마크는 `PASS`, 사람 검증 골드 기반 공식 점수는 `BLOCKED`; G 라이브 장애복구는 `NOT_RUN`(모의 회귀 PASS); H는 `PARTIAL`.
- 실제 API: 공식 OpenAlex, PubMed, arXiv smoke 응답 및 대시보드의 실제 3출처 검색 5편을 확인했습니다.
- 실제 Ollama: Qwen3:8B 초록 3편, 13페이지 원문, 8페이지 업로드 PDF 원문을 분석했습니다. 실제 원문 초록 평가 UI는 Qwen3.5:9B와 Qwen3:8B를 순차 처리했습니다.
- 테스트 실행기가 Phase 2.4.3 작업 큐를 기다리지 않던 부분은 queue 상태를 polling하도록 수정했습니다. 사용자가 직접 실행할 수 있는 재실행 명령은 아래의 `실제 E2E 재실행`을 사용합니다.
- 전체 end-to-end `VERIFIED`는 부여하지 않습니다. 제한은 [RELEASE_READINESS.md](RELEASE_READINESS.md)에 정리했습니다.

## 실제 E2E 재실행

Ollama에 `qwen3:8b`가 설치되어 있고 OpenAlex/PubMed/arXiv 및 `127.0.0.1:11434`에 접근 가능해야 합니다. 스크립트는 임시 설정·SQLite·PDF 경로를 만들고 종료 시 정리합니다.

```bash
PYTHONPATH=src .venv/bin/python scripts/validate_phase_2_4_1_live.py
```

## Phase 2.5.1 보충 검증 (2026-12-08)

- C: `PYTHONPATH=src .venv/bin/python scripts/validate_phase_2_5_1.py` — 격리 backup 복원 대시보드 통계 및 실제 공개 PDF 업로드→Qwen3:8B 원문 분석. 종료 코드 `0` 확인.
- G API/worker/JSON: `PYTHONPATH=src .venv/bin/python -m unittest tests.test_phase_2_5_1_recovery -v` — PubMed 429/503 재시도, timeout, subprocess worker 강제 종료/복구. 사용 중 Ollama daemon은 중지하지 않습니다.
- G localhost Ollama protocol: `PYTHONPATH=src .venv/bin/python scripts/validate_local_ollama_fault_injection.py` — 임시 포트 unavailable→protocol stub 복구 및 malformed JSON 거부. 실제 Ollama 서비스 장애 시험과는 구분합니다.
- H/browser: 격리 config·SQLite로 localhost Streamlit을 띄운 뒤 실제 브라우저에서 OpenAlex 검색, 요약, 검토, 상태 저장, 서버 재시작 및 작업 복구를 확인했습니다. 검색 3편 재수집 후 논문 수도 3편으로 유지됐고 DB 무결성은 `ok`였습니다.
- 백업: `papers_before_phase_2_4_4_20261207.db` 복사본만 임시 경로에 복원하여 원본 30편·분석 3건과 대시보드 통계를 확인했습니다.
- 최종 자동 회귀: 90개 통과. `compileall` 및 작업 변경의 `git diff --check` 통과. 이전 단계부터 staged였던 자료의 whitespace를 포함한 `git diff --cached --check`는 기존 `AUDIT.md`, 이전 보고서·모듈 등에서 trailing whitespace/EOF blank-line 경고가 있어 실패했습니다. Phase 2.5.1에서 만든 변경사항의 `git diff --check`는 통과했으며 기존 staged 내용을 수정하지 않았습니다.
- 상세 실행 로그·수치·제한: [PHASE_2_5_1_REPORT.md](PHASE_2_5_1_REPORT.md). 사람 검증 evaluation gold는 아직 없어 공식 정확도 점수는 계속 `BLOCKED`입니다.
