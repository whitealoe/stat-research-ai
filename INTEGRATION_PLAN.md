# Phase 2.4 통합 및 사용자 인터페이스 개선 계획

## Phase 2.4.1 진행 결과 (2026-12-07)

- 논문 보관함에 제목·초록 검색, 안전한 정렬 키(최근 갱신·출판일·관련성·제목), 오름/내림차순을 추가했습니다. SQLite count/list 쿼리가 같은 필터를 사용하고 정렬 열은 허용 목록으로 제한합니다.
- 대시보드의 관련성 평가 및 초록/원문 요약을 프로세스 공용 lock으로 직렬화했습니다. 다른 세션의 AI 작업 중 lock을 5초 안에 얻지 못하면 한국어 안내를 보여 주어 중복 모델 적재를 방지합니다.
- CLI 도움말과 README 역할 선택지 불일치를 고쳤습니다. `relevance` 평가는 별도 검색 평가 흐름임을 안내합니다.
- `scripts/validate_phase_2_4_1_live.py`에서 실제 세 출처 검색, 관련성 평가, 초록 3편, 공개 arXiv PDF 13페이지 파싱·원문 분석, 캐시·상태·보고서 UI·SQLite 재접속을 Streamlit AppTest로 확인했습니다.
- 전체 모의 회귀 70개와 라이브 AppTest 통합 흐름 통과. 상세 근거와 미실시 시나리오는 [PHASE_2_4_1_REPORT.md](PHASE_2_4_1_REPORT.md) 및 [TEST_PLAN.md](TEST_PLAN.md)에 있습니다.
- 남은 제한: 사용자 PDF 업로드는 실제 브라우저에서 실행하지 않았고, 브라우저 수동 검수/OS 프로세스 재시작/작업 취소·세부 진행률은 후속 과제입니다. `VERIFIED`는 부여하지 않았습니다.

현재 아키텍처·메뉴 계획은 아래 조사 내용을 보존하며, 기능 현황은 [FEATURE_MATRIX.md](FEATURE_MATRIX.md)에 갱신합니다.

## 현재 구조와 연결 기준

검색·논문·분석 기능은 아래 기존 계층을 계속 재사용합니다. UI별 별도 구현을 만들지 않습니다.

| 책임 | 기존 모듈 | 향후 메뉴가 호출할 공개 경로 |
|---|---|---|
| 검색 출처 연결·중복·가중 통합 | `sources/common.py`, `sources/engine.py`, `sources/openalex.py`, `sources/pubmed.py`, `sources/arxiv.py` | `dashboard/service.py::perform_multi_search` |
| 주제 관련성·유형 | `analysis/relevance.py`, `storage/database.py` | `dashboard/service.py::evaluate_search_run` 및 기존 `assess_papers` |
| 논문/검색/상태 저장 | `storage/database.py` | `ResearchDatabase`와 `AnalysisStore` |
| 초록/PDF 분석·캐시·Map-Reduce | `analysis/summarizer.py`, `analysis/documents.py` | `dashboard/service.py::summarize_paper` |
| 공개 PDF 확보·업로드·파싱 | `pdf/fetcher.py`, `pdf/security.py`, `pdf/parser.py`, `pdf/repository.py` | `dashboard/service.py::acquire_paper_pdf`, `upload_paper_pdf` |
| 골드셋·품질 점수·모델 대응 | `analysis/quality.py` | `QualityEvaluationStore`, `run_evaluation`, `export_evaluation` |
| 보고서 | `dashboard/reporting.py`, `sources/openalex.py` | 기존 Markdown/CSV 생성과 `export_search_run` |

메뉴 페이지는 서비스 함수를 부르고 결과 상태만 표시해야 합니다. 검색 API, 요약 prompt, PDF 다운로드, 평가 계산을 Streamlit 화면 안에 복제하지 않습니다. `perform_search`의 OpenAlex 전용 경로와 현재 UI의 `perform_multi_search` 중복 진입점은 호환성/테스트 사용을 확인하고 정리 여부를 구현 단계에서 결정합니다.

## 제안 메뉴 구조

| 메뉴 | 책임과 재사용 경로 | 현재 연결 상태 | 제안할 사용자 동작 |
|---|---|---|---|
| 1. 대시보드 | `ResearchDatabase` count/history 및 작업 상태 | 저장 논문/즐겨찾기/미읽음 수만 표시 | 최근 검색, 진행/실패 작업, 최근 분석, 연결 상태 요약 |
| 2. 논문 검색 | `perform_multi_search`, `evaluate_search_run` | 사이드바 검색 폼 | 출처·키워드·기간·한도·가중치, 캐시/부분 실패 표시, 검색 후 선택 실행 |
| 3. 논문 보관함 | `list_papers`, `analysis_results_many` | 25편 목록/일부 필터 | 제목·DOI 검색, 출처/유형/관련성/읽음 필터, 정렬·페이지 상태 보존 |
| 4. PDF 원문 분석 | `acquire_paper_pdf`, `upload_paper_pdf`, `summarize_paper`, `PDFRepository` | 논문 상세 내 PDF 영역 | 공개 PDF 확보 또는 업로드, 상태/경고, 페이지 원문 및 근거 이동, 초록 fallback |
| 5. AI 분석 관리 | `AnalysisStore`, `process_papers`/`summarize_paper` | 논문 상세 즉시 실행 | 미분석/완료/실패 캐시 목록, 대상·모델 선택, 재시도·중복 건너뜀 |
| 6. 즐겨찾기 | `set_favorite`, `count_papers`, `list_papers` | 목록 radio와 논문 상세 버튼 | 검색 필터와 동일한 보관함 테이블 재사용 |
| 7. 모델 벤치마크 | `benchmark_models`, `save_jsonl_records` | CLI만 있음 | 동일 논문 선택, 순차 실행, 로드 모델 표시, 결과 CSV/JSONL·품질 평가로 전달 |
| 8. 골드셋 관리 | `QualityEvaluationStore.save_gold`, `gold_sets`, `gold_revisions` | 논문 상세 expander | 논문/범위/분할별 정답 수정, 출처 페이지, 확인자, 버전 및 변경 이력 |
| 9. 분석 검토 | 분석 JSON 및 PDF 원문, `set_review_status`, `set_human_judgment` | 검토 상태·품질 평가는 각각 논문 상세 하단 | 필드별 주장/인용/페이지/골드 나란히 보기, 확인/수정 필요/사람 의미 판정 |
| 10. 환경 설정 | `config.yaml`, `load_config` 검증기 | 일부 검색 파라미터/요약 모델은 세션에서만 선택 | 설정 읽기·검증·저장, 원자적 갱신과 이전 파일 백업, 변경 범위/재시작 안내 |
| 11. 시스템 상태 | Ollama `list/ps`, DB integrity, 파일 저장 경로·용량 확인 | 작업 시작 때 모델 목록 검사 일부 | 연결 가능/모델 로드 여부/DB·PDF 경로/버전 상태를 read-only로 표시 |
| 12. 실행 로그 | `search_history`, `source_history`, `paper_analyses`, 품질 run 저장소 | 최근 검색 이력만 | 시간·작업 종류·논문·모델·상태·오류·재시도 필터, 안전한 오류 상세 |

단일 선택 화면에 12개의 긴 폼을 모두 합치지 않고, 메뉴별 얇은 페이지/렌더 함수로 나눕니다. 먼저 메뉴 네비게이션을 붙인 뒤 페이지마다 위 기존 서비스 계층을 연결하는 방식으로 확장합니다.

## UX 및 운영 작업 우선순위

### P0 — 실제 사용의 안전한 기본 경로

1. 메뉴 네비게이션 및 선택 논문/검색 실행 컨텍스트를 유지합니다.
2. 검색·분석 실행 전에 예상 작업량(논문 수, 선택 모델 수, PDF 페이지 수, 캐시 hit 수)을 보여줍니다.
3. `작업 상태` 레코드를 SQLite에 기록해 Streamlit 재실행 후 진행/완료/실패를 복구하고, 중복 버튼 클릭에 같은 작업을 두 번 만들지 않게 합니다.
4. Ollama 작업은 **프로세스 전체에서 하나씩** 실행합니다. 현재 코드의 순차 벤치마크만으로 다중 Streamlit 세션의 동시 모델 호출이 제한되지는 않습니다.
5. 오류 문구에는 어느 단계에서 실패했는지와 가능한 재시도 동작을 한국어로 표시합니다. API 응답/키/긴 원문을 일반 로그에 무조건 저장하지 않습니다.
6. 설정/DB 변경 전에 기존 백업 경로·성공 여부를 표시하며, 복구는 대상 DB를 덮기 전 현재 파일의 별도 백업과 integrity 검사를 요구하도록 설계합니다.

### P1 — 장시간 실행 및 탐색성

1. 각 논문 Map/Reduce 단계와 전체 배치 진행률, 현재 모델, 완료/실패 수를 보여줍니다. 단순 spinner를 실제 진행 표시로 오인시키지 않습니다.
2. 취소 요청은 다음 논문/Map chunk 경계에서 협조적으로 처리하고 이미 완료한 저장은 유지합니다. Ollama 단일 HTTP 요청 중 즉시 중단이 보장된다고 약속하지 않습니다.
3. 실패 항목만 재시도하고 완료 캐시를 유지합니다. 진행 중인 요청은 취소/재시작 후 중복 분석하지 않도록 DB 작업 키를 사용합니다.
4. 제목/저자/DOI/검색어 필터와 페이지네이션 상태를 URL/session state에 안정적으로 유지합니다.
5. 현재 모델·컨텍스트·메모리 예약·예상 출력 상한을 사전 표시하고 다른 모델이 이미 로드된 경우 사용자에게 대기/종료 선택을 제공합니다. 실제 메모리 확보량은 모델 파일 크기만으로 확정하지 않습니다.

### P2 — 설정/운영 완성

1. 설정을 수정하면 YAML 형식/범위/로컬 Ollama URL을 검증하고 기존 파일을 백업한 뒤 임시 파일 교체 방식으로 저장합니다.
2. 백업 내역과 복원 검증을 별도 운영 기능으로 둡니다.
3. 검색·분석·PDF·평가의 실행 이력을 한 화면에서 추적합니다. 개인 연구 원문을 기록 로그에 중복 저장하지 않습니다.
4. 일간/주간 예약 실행은 현재 범위에서 구현하지 않습니다. 추후 별도 승인과 운영 설계가 필요합니다.

## 메모리 및 동시 실행 정책 제안

- 단일 사용자 MacBook Air 24GB 사용을 전제로 Ollama generation/embedding/benchmark 작업에 공통 독점 잠금을 둡니다. 서로 다른 탭/브라우저 세션이 동시에 호출해도 한 모델 호출만 허용합니다.
- 모델 변경은 현재 호출 종료, unload 확인, 다음 모델 적재의 순서로 합니다. 이미 다른 모델이 로드된 경우 자동 unload보다 명시적 상태와 대기를 우선합니다.
- SQLite에는 `queued/running/cancel_requested/completed/failed` 및 단계 정보를 저장합니다. 실행 중 Streamlit rerun은 같은 작업 ID를 다시 보여 줍니다.
- worker 방식은 UI 응답성 개선이 목적이며, API/Ollama 요청의 병렬 실행을 뜻하지 않습니다. 우선 단일 로컬 worker로 직렬 처리합니다.

## 승인 뒤 구현 순서 제안

1. Phase 2.4a: 기능 매트릭스의 누락·불일치 정리, 메뉴/작업/오류 데이터 계약 결정, 안전 백업 정책.
2. Phase 2.4b: 네비게이션 및 기존 화면 분할, 서비스 호출 중복 제거, 설정/상태/로그 조회 화면.
3. Phase 2.4c: 단일 작업 큐·진행/재시도·협조적 취소, Ollama 전역 동시성 잠금.
4. Phase 2.4d: 메뉴별 AppTest, 임시 DB E2E, 필요 접근 허용 후 실제 API/Ollama/PDF 사용자 흐름 검증.
5. Phase 2.4e: 테스트 결과를 바탕으로 `FEATURE_MATRIX.md`, `TEST_PLAN.md`, `PLANS.md` 상태를 갱신합니다.

Phase 3의 RAG, 개인화 추천, Research Gap 탐색은 이번 계획에 포함하지 않습니다.
