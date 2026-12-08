# StatResearch AI 릴리스 준비 보고서

최신 상태: Phase 2.5.1 잔여 검증 완료 (2026-12-08). 자세한 신규 실행 증거는 [PHASE_2_5_1_REPORT.md](PHASE_2_5_1_REPORT.md)를 참조하세요.

## Phase 2.5.1 업데이트

- 시나리오 C 전용 검증기가 공개 PDF 업로드→Qwen3:8B 원문 분석→SQLite 저장을 완료하고 정상 종료 코드 `0`을 반환했습니다.
- 시나리오 G의 제어된 429/503/timeout, 격리 localhost Ollama protocol 실패·복구, 잘못된 JSON 거부 및 별도 worker process 강제 종료/복구 회귀가 통과했습니다. 사용 중인 실제 Ollama daemon을 중지하는 시험은 하지 않았습니다.
- 시나리오 H는 실제 격리 Streamlit 서버를 종료·재시작했습니다. 복구된 검색 작업은 실제 OpenAlex에서 3편을 찾아 완료했고, 기존 초록 분석과 즐겨찾기·읽음·검토 상태를 새 UI에서 확인했습니다. 동일 검색 후에도 논문 수는 3편이었습니다.
- 기존 SQLite 백업을 임시 복사본으로 복원해 30편·분석 3건, 두 DB의 `integrity_check=ok`, 복원본 Streamlit 통계를 확인했습니다. 백업 원본과 기본 사용자 DB는 변경하지 않았습니다.
- 실제 브라우저에서 Markdown·CSV·JSONL 다운로드 버튼을 조작했습니다. JSONL 저장 파일은 파싱·측정값 확인까지 했고, Markdown/CSV 브라우저 다운로드의 실제 저장 파일은 자동화 인터페이스에서 읽지 못해 미검증으로 남았습니다.
- 정확도 평가는 사람 검증 evaluation 골드가 없어 계속 `BLOCKED`입니다. Phase 3는 골드셋 평가 준비 전까지 보류합니다.
- 자동 회귀 90개 통과, `compileall`과 Phase 2.5.1 작업분 `git diff --check` 통과. 이전 staged 파일의 whitespace는 `TEST_PLAN.md`에 분리 기록했습니다.

## Phase 2.4.5 기준선 기록

아래 항목은 Phase 2.4.5 당시 검증 및 제한을 보존한 기록입니다. C/G/H의 최신 결과는 위 Phase 2.5.1 업데이트와 신규 보고서를 우선합니다.

작성일: 2026-12-08  
검증 DB: 임시 격리 SQLite 및 `/private/tmp` 벤치마크 DB  
사용자 기본 DB: 테스트에 연결하지 않음

## 1. 전체 기능 구현 현황

| 영역 | 구현 상태 | Phase 2.4.5 판정 |
|---|---|---|
| OpenAlex·PubMed·arXiv 검색 및 SQLite 저장 | 세 어댑터, 출처 기록, 검색 작업 큐 연결 | 실제 다중 출처 검색 5편 확인 |
| 중복 통합·관련성 평가 | 기존 식별/중복 처리와 키워드·로컬 AI 평가 연결 | 실제 검색 흐름에서 실행, 출처 결과 보존 확인 |
| 초록 분석·캐시 | 단일 worker가 Ollama 순차 호출, 중복 분석 캐시 | Qwen3:8B로 서로 다른 논문 초록 3편 및 캐시 재사용 확인 |
| PDF 공개 다운로드·파싱·원문 분석 | 안전한 공개 PDF 경로, 페이지/섹션 파싱, Map-Reduce 분석 | 실제 13페이지 다운로드 분석 및 8페이지 사용자 업로드 분석 확인 |
| 즐겨찾기·읽음·검토·보고서 | UI에서 상태 저장, 선택 논문 보고서 다운로드 | 실제 UI 조작 및 DB 재조회 확인 |
| 작업 큐·오류 복구 | SQLite 영속 큐, 순차 worker, 재시도/복구 코드 | 실제 검색·분석·벤치마크 작업 완료 확인; 강제 종료 복구는 모의 테스트만 |
| 모델 벤치마크 | 설치 모델 선택, 순차 실행, 작업별 JSONL 결과/다운로드 | Qwen3.5:9B·Qwen3:8B 실제 UI 실행 확인 |
| 골드셋 정확도 평가 | 버전·분야·필드 근거·사람 검증 표시·평가·내보내기 | 사람 검증 골드가 없어 공식 점수 평가 불가 |
| 일간/주간 자동화·Europe PMC XML·독립 PDF로 신규 논문 생성 | 미구현 | Phase 2.4.5 범위 밖 또는 후속 과제 |

상태는 `FEATURE_MATRIX.md`에도 반영했습니다. 실제 API 또는 Ollama 일부 호출이 성공한 사실을 전체 기능 `VERIFIED`로 확대하지 않았습니다.

## 2. 기능별 실제 검증 결과

| TEST_PLAN 시나리오 | 결과 | 근거 및 제한 |
|---|---|---|
| A. 검색→초록 분석 | **PASS** | 실제 OpenAlex·PubMed·arXiv를 선택한 Streamlit AppTest 작업에서 논문 5편 검색 및 세 출처 이력 확인. Qwen3:8B 초록 3편 분석, 완료 캐시 재사용, 즐겨찾기·읽음·검토 상태를 DB에서 확인 |
| B. 검색→공개 PDF 원문 분석 | **PASS** | 실제 공개 PDF를 UI에서 다운로드, 13페이지 파싱 및 Qwen3:8B 원문 분석 완료. 닫은 SQLite를 다시 열어 결과와 페이지 자료, `integrity_check=ok` 확인 |
| C. 사용자 PDF 업로드→분석 | **PASS (harness 주의)** | 실제 공개 arXiv PDF 8페이지 파일을 Streamlit 파일 업로더에 입력, 검증·파싱 후 Qwen3:8B 원문 분석 완료와 SQLite 결과를 확인. 최종 출력 직전 임시 검증 명령이 `json` 미import로 예외를 냈으나 앱 결과 검증 뒤 발생한 harness 출력 오류임 |
| D. 분석·근거 검토 | **PASS** | 실제 초록 분석 결과에 `검토 완료`를 저장하고 재조회. 기존 PDF 원문 분석 결과에 페이지 근거도 저장됨. 인용 의미의 전문가 검수는 아님 |
| E. 골드셋→모델 비교 평가 | **BLOCKED (정확도 평가)** | 모델 평가 UI에서 동일한 실제 공개 논문 초록으로 Qwen3.5:9B와 Qwen3:8B를 순차 실행하고 JSONL 결과·다운로드 버튼 확인. 사람 검증 `evaluation` 골드가 없어 P/R/F1 등 공식 점수는 만들지 않음. Qwen3:14B는 정확한 원문 실험에서 메모리 예약 기준 미달로 실행 전 skip |
| F. 저장·보고서 | **PASS** | 실제 검색/분석 결과에서 논문을 선택하고 Markdown·CSV 다운로드 컨트롤 실행, 예외 없이 완료. AppTest는 브라우저가 내려받은 파일을 실제 디스크에서 다시 열어보는 시험은 아님 |
| G. API/Ollama 장애 후 복구 | **NOT RUN (실서비스 장애)** | HTTP 오류, Ollama 재시도, 실패 논문 후속 처리 회귀 테스트는 통과. 실제 API/Ollama를 의도적으로 끊었다가 다시 복구하는 E2E는 수행하지 않음 |
| H. 재시작 후 데이터 유지 | **PARTIAL** | 실제 A/B 흐름에서 SQLite 연결을 닫고 새 연결로 결과·상태 및 무결성을 확인. 별도 Python 프로세스에서 논문과 완료 벤치마크 작업을 재조회. 실행 중인 Streamlit OS 프로세스를 종료·재기동하는 시험은 미실시 |

시나리오 기준 집계: **PASS 5, 애플리케이션 실패 0, PARTIAL 1, BLOCKED 1, NOT RUN 1**. C의 테스트 명령은 앱 경로 검증 이후 마지막 JSON 출력에서만 예외가 있었습니다. 실제 상호작용은 완료됐지만 결과 보고 코드를 깨끗한 종료로 재실행하진 않았으므로 해당 harness 제한을 숨기지 않았습니다.

## 3. 테스트 수와 종류

- 자동 회귀 테스트: **87/87 통과**. 단위/모의 테스트와 Streamlit AppTest 포함.
- 실제 API: OpenAlex, PubMed, arXiv 공식 endpoint smoke 요청 모두 응답. Streamlit 작업 큐를 통한 통합 검색 결과는 5편이며 세 출처가 기록됐습니다.
- 실제 Ollama: 초록 3편, 13페이지 공개 PDF 원문, 8페이지 업로드 공개 PDF 원문 분석 완료. 모델 평가 UI의 9B/8B 실제 benchmark 완료.
- BLOCKED: 사람 검증 골드가 없어 공식 품질 점수 계산을 차단했습니다.
- NOT RUN: 실제 장애를 유발한 API/Ollama 복구 E2E.
- PARTIAL: 실제 DB 새 연결 및 별도 Python 프로세스 재조회는 했으나 Streamlit 전체 OS 프로세스 재시작은 안 했습니다.
- `compileall`, `git diff --check`: 보고서 작성 후 전체 회귀와 함께 재실행합니다.

초기 테스트 환경에서 일반 sandbox 실행은 DNS와 `127.0.0.1:11434` 권한에 막혔습니다. 승인된 실제 통합 실행에서는 Python 프로세스가 공식 API와 localhost Ollama에 접근했고, 이후 실제 AppTest가 완료됐습니다. 최초 검증 스크립트가 작업 큐를 기다리지 않아 결과를 0편으로 오판한 문제는 완료 상태 polling을 추가해 수정했습니다.

## 4. 실제 API 및 Ollama 실행 근거

- API smoke 요청: OpenAlex `/works`, NCBI E-utilities `esearch.fcgi`, arXiv Atom API `api/query`에서 실제 JSON/XML 응답을 받았습니다.
- 대시보드 실 검색: `search_run`에 OpenAlex·PubMed·arXiv 결과가 기록됐고, 저장 논문 5편과 관련성 처리 오류 없음(`relevance_error: null`)을 확인했습니다.
- 실제 원문: `Deep Survival Analysis` arXiv 공개 PDF 13페이지와 `Deep Recurrent Survival Analysis` 공개 PDF 8페이지를 각각 다운로드 또는 업로드 경로로 파싱·분석했습니다.
- 모델 벤치마크 원문 입력은 `Deep Survival Analysis` 공개 초록입니다. 전체 응답 시간은 작업 요청부터 요약을 저장할 때까지 측정했으며, 모델은 차례로 실행했습니다.

### 실제 모델 측정

| 모델 | 상태 | 전체 시간 | 입력 토큰 | 출력 토큰 | 생성 속도 | 모델 메모리 |
|---|---|---:|---:|---:|---:|---:|
| Qwen3.5:9B | 완료 | 26.327초 | 967 | 821 | 35.479 token/s | 7.80 GB |
| Qwen3:8B | 완료 | 39.347초 | 1,166 | 821 | 23.606 token/s | 5.80 GB |
| Qwen3:14B | 메모리 기준으로 skip | — | — | — | — | — |

측정 파일: [phase2_4_5_dashboard_benchmark_9b_8b.jsonl](reports/phase2_4_5_dashboard_benchmark_9b_8b.jsonl). 같은 논문·프롬프트의 단일 실행 결과라 반복 변동을 대표하지 않습니다. 입력 토큰 수 차이는 Ollama/모델 토크나이저의 모델별 계수 차이로 기록된 값입니다.

14B 모델 크기는 약 9.28 GB이고 설정된 추가 메모리 예약은 4 GB입니다. 실행 시 가용 메모리가 약 13.13 GB여서 필요한 약 13.57 GB에 미치지 못했습니다. 해당 모델은 로드하지 않았습니다. 27B는 현재 Ollama 설치 모델 목록에 없어 다운로드하거나 실행하지 않았습니다.

원문 분석 관측 시간은 13페이지 다운로드 논문 약 17분, 8페이지 업로드 논문 약 20.6분이었습니다. PDF 분석 속도는 논문 내용, chunk 수, 모델 메모리 상태 및 출력 길이에 따라 달라집니다. AppTest worker의 논문 단위 진행률은 긴 원문 처리 중 세부 chunk 상태를 보여주지 않습니다.

과거 별도 성능 기록의 8B/14B 초록 평균치는 [local_ai_benchmark.md](reports/local_ai_benchmark.md), 5편 PDF 원문 시간은 [phase2_2_pdf_validation.md](reports/phase2_2_pdf_validation.md)에 있습니다. 서로 다른 테스트 입력·설정이므로 위 2.4.5 측정 표와 합산하지 않았습니다.

## 5. 남은 결함 및 제한사항

- 공식 품질 평가에는 사람 검증 evaluation 골드가 필요합니다. 현재 테스트용 사용자 골드가 없으므로 accuracy, precision, recall, F1은 공개 논문 성능으로 보고할 수 없습니다.
- 실제 서비스 장애 후 복구와 Streamlit OS 프로세스 강제 종료·재시작은 아직 E2E로 검증하지 않았습니다.
- 실제 브라우저에서 다운로드한 파일을 열어보는 검수는 하지 않았습니다. AppTest 다운로드 컨트롤과 산출 경로 생성까지만 확인했습니다.
- UI 업로드는 기존 논문 DB 레코드를 대상으로 합니다. 단독 PDF에서 서지 레코드를 자동 생성하지 않습니다.
- 14B 이상의 모델은 이 실행의 예약 메모리 조건 때문에 일부 검증을 건너뛰었습니다. 27B는 미설치 상태입니다.
- 테스트 harness에서 C의 최종 JSON 출력 import 누락이 발생했습니다. 이 예외는 UI에서 분석 결과 및 DB 행 검증을 마친 뒤였으나, C 전체 명령의 종료 코드는 0이 아니었습니다.
- 코드에서 Critical/High 수준의 앱 오류는 관찰되지 않았습니다. 처리 시간이 긴 PDF 분석, 공식 gold 미확보 및 라이브 복구/재시작 미검증은 운영 전 확인할 항목입니다.

## 6. 데이터 보존 및 복구 검증

- 전체 실통합 시험은 기본 사용자 DB가 아닌 임시 경로를 사용했습니다. 벤치마크 JSONL만 `reports/`에 별도 증거로 저장했습니다.
- Phase 2.4.4 이전 백업 [papers_before_phase_2_4_4_20261207.db](data/backups/papers_before_phase_2_4_4_20261207.db)은 논문 30편과 `PRAGMA integrity_check=ok`를 확인했습니다.
- H 시험에서 새 SQLite 연결로 원문 분석 및 상태를 다시 조회했고, 별도 Python 프로세스가 분리 benchmark DB의 논문 1편·완료 작업 1건과 integrity `ok`를 읽었습니다.
- 백업에서 새 경로로 복원한 뒤 앱 전체를 여는 복원 리허설은 실행하지 않았습니다. 사용자가 쓰는 원본 DB를 복원 대상으로 삼지 않았습니다.

## 7. 사용자가 직접 확인해야 하는 항목

1. 모델 평가 → 골드셋 관리에서 분야별 공개 논문을 고르고 원문을 읽어 필드 정답·근거를 입력하세요. 각 새 버전에서 직접 확인 체크를 한 뒤에만 공식 평가에 사용할 수 있습니다.
2. Ollama 메모리 여유를 확보한 상태에서 14B 비교가 필요한지 결정하고, 충분한 여유가 있을 때만 재실행하세요. 현재 설정은 모델 크기 외 4GB 예약을 요구합니다.
3. 브라우저를 열어 모델 평가 결과 다운로드, 보고서 다운로드, 메뉴 이동을 한 번 확인하세요. AppTest는 OS 브라우저의 실제 파일 저장을 대체하지 않습니다.
4. 유지보수 시간에 실제 Streamlit 서버를 종료·재기동해 진행 중 작업 복구, 완료 분석/즐겨찾기/읽음/검토 상태가 유지되는지 확인하세요.
5. 별도 격리 환경에서 API/Ollama 오류를 주입해 작업 실패 상태와 복구/재시도 경로를 확인하세요.

## 8. 실행 방법

대시보드:

```bash
.venv/bin/python -m streamlit run run_dashboard.py
```

전체 자동 회귀 테스트:

```bash
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -v
```

실제 세 출처·Ollama·공개 PDF AppTest E2E (임시 DB를 사용하며 오래 걸릴 수 있음):

```bash
PYTHONPATH=src .venv/bin/python scripts/validate_phase_2_4_1_live.py
```

실제 호출이 필요하므로 Ollama가 실행 중이고 필요한 모델이 설치되어야 합니다. 보통 사용자 터미널 권한으로 실행하면 되며, 개발 도구의 제한된 sandbox에서 호출이 차단되면 사용자가 위 명령을 직접 실행해야 합니다.

## 9. Phase 3 진입 가능 여부

**권고: 아직 보류합니다.** 핵심 검색·요약·PDF·검토·보고서 경로에서 앱 수준 실패는 발견되지 않았고 실제 통합 흐름은 확인됐습니다. 다만 Phase 2.4.5의 “전체 최종 검증” 기준에서 사람 검증 골드 평가가 막혀 있고, 라이브 장애 복구 및 실제 앱 프로세스 재시작 검증이 남았습니다. 이 세 가지를 확인한 뒤 Phase 3를 시작하는 편이 안전합니다. 현재 Phase 3 기능(RAG, 개인 추천, Research Gap)은 구현하지 않았습니다.

