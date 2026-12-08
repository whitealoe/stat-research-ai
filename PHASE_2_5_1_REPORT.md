# Phase 2.5.1 — 잔여 검증 및 릴리스 안정화

작성일: 2026-12-08

## 요약

- 시나리오 C: 실제 공개 arXiv PDF 8페이지를 격리 DB의 Streamlit 업로더로 넣고 PyMuPDF 파싱, 실제 Qwen3:8B 원문 분석, 완료 큐 상태, 분석 행·p. 7 근거·SQLite 무결성을 확인했습니다. 전용 검증기는 정상 종료 코드 `0`을 반환했습니다. 실제 작업 시간은 약 8분 31초였습니다.
- 시나리오 G: 외부 API에 장애를 일으키지 않고 PubMed 429→503→성공, timeout, Ollama 형식 오류를 주입했습니다. 실제 작업 worker 프로세스를 실행 중 강제 종료하고 완료 분석 보존, 미완료 작업 복구, 중복 등록 방지를 확인했습니다. 실사용 Ollama 프로세스 자체는 중단하지 않았습니다.
- 시나리오 H: 임시 DB로 실제 Streamlit 서버를 실행해 OpenAlex 검색 3편, Qwen3:8B 초록 분석과 벤치마크, 즐겨찾기·읽음·검토 완료 상태를 저장했습니다. 실행 중인 검색 작업을 둔 채 서버를 종료하고 재시작해 worker가 작업을 복구·완료하는 것을 확인했습니다. 같은 검색을 다시 수행해도 DB 논문 수는 3편이었습니다.
- 백업: 기존 `papers_before_phase_2_4_4_20261207.db`를 덮어쓰지 않고 임시 복사본으로 복원했습니다. 원본과 복원본 모두 `integrity_check=ok`, 백업의 논문 30편·분석 3건을 읽었고, 복원 DB를 연결한 Streamlit AppTest에서 저장 논문 수 30을 표시했습니다.
- 실제 브라우저: 메뉴 이동, 실제 검색, 논문 선택, 분석 결과/근거 조회, 검토 상태 저장, Markdown·CSV·JSONL 다운로드 컨트롤을 조작했습니다. JSONL 파일은 로컬에서 다시 열어 레코드·모델·상태·측정치를 검증했습니다. 브라우저가 저장한 Markdown/CSV 파일 경로와 바이트를 직접 읽는 단계는 이 브라우저 자동화 인터페이스가 노출하지 않아 미검증으로 남겼습니다.
- 골드셋: 필드별 답과 근거 입력, 버전 저장 및 사람 검증 체크 UI를 확인했습니다. 사람 검증된 evaluation 골드는 없으므로 정확도 점수 버튼이 비활성 상태이고 공식 점수는 계속 `BLOCKED`입니다.

## 시나리오·검증 근거

| 항목 | 판정 | 실행 및 근거 | 남은 제한 |
|---|---|---|---|
| C PDF 업로드 → 원문 분석 | **PASS** | `scripts/validate_phase_2_5_1.py`; 실제 공개 `Deep Recurrent Survival Analysis` PDF 8페이지, Streamlit AppTest 업로드, Qwen3:8B 원문 분석, 큐 `completed`, DB 재조회 및 무결성 `ok`, `PHASE_2_5_1_CLEAN_EXIT=0` | AppTest 업로드 경로를 사용했습니다. 실제 브라우저에서 파일 선택 후 분석하는 수동 확인은 별도 |
| G 학술 API 429/5xx/timeout | **PASS (제어된 주입)** | PubMed 어댑터에 로컬 가짜 응답 429→503→200 및 timeout을 주입; 재시도 2회 후 성공, timeout은 `PubMedError`로 보고 | 실제 외부 학술 API에 장애를 유발하거나 요청을 보내지 않음 |
| G Ollama 연결 실패·복구·잘못된 JSON | **PASS (격리 localhost simulator)** | `scripts/validate_local_ollama_fault_injection.py`; 임시 동적 localhost 포트에서 요청 timeout, Ollama 호환 tags/chat 응답 복구, 잘못된 JSON을 실제 production parser가 거부 | 현재 사용 중인 Ollama를 중지하지 않았으므로 실제 Ollama daemon 자체의 중단·복구는 시험하지 않음. 실제 daemon은 별도로 연결/모델 목록을 조회했고 5개 모델을 확인 |
| G 모델 응답 오류·부분 JSON | **PASS (모의 회귀)** | `test_model_error_retries_then_succeeds`, `test_truncated_json_keeps_only_complete_fields_and_marks_rest_unknown`, 신규 malformed JSON parser 경로 | 실제 모델 서버 연결을 끊은 것은 아님 |
| G worker 비정상 종료·복구 | **PASS (격리 프로세스)** | 신규 `test_worker_process_crash_recovery_preserves_completed_and_deduplicates`; 별도 Python 프로세스의 실제 SQLite worker handler 실행 중 `os._exit`, 새 연결에서 미완료 항목 복구, 기존 완료 결과 보존, 중복 등록 차단, `integrity_check=ok` | 운영 중 사용자 DB 또는 worker에는 영향 없음 |
| G 실패 작업 재시도·캐시·중복 | **PASS (회귀 테스트)** | 기존 `test_pending_cancel_and_retry_only_failed_items`는 실패 항목만 재등록; 기존 분석 결과 유지; 중복 활성 작업은 하나만 생성 | 장애 유형별 운영 로그를 사용자 환경에서 확인하는 점검은 별도 |
| H Streamlit 프로세스 재시작 | **PASS (격리 실제 서버)** | 임시 설정/DB의 Streamlit 서버를 실제로 종료·재시작. DB에서 `running`이던 실제 검색 작업을 복구한 뒤 OpenAlex 검색이 완료됨. 완료 분석, 즐겨찾기, 읽음, `reviewed` 상태를 새 서버와 새 UI에서 재조회 | 정상 종료/재시작을 검사했으며 OS 강제 종료와 전원 손실은 시험하지 않음 |
| H 검색 중복 방지·DB 지속성 | **PASS** | 활성 동일 idempotency key를 두 번 등록해 두 번째 등록은 `created=false`; 서버 재시작 이후 작업 완료. 같은 실제 검색 재수행 후 논문 수 3 유지, 분석 1건·검토 상태·사용자 상태 유지, `integrity_check=ok` | 실패한 첫 test harness 시도는 아래 harness 차이 기록 참고 |
| 백업 복원 | **PASS (격리 복원 copy)** | Python SQLite backup API 백업을 별도 임시 파일로 복사, 무결성/30편/3분석 조회, 복원본 config를 가리키는 Streamlit AppTest의 `저장 논문=30` 확인 | 기본 DB에 복원하지 않음. 백업 원본은 수정하지 않음 |
| 실제 브라우저 | **PARTIAL** | IAB localhost 실제 브라우저에서 메뉴 이동, 검색, 선택, 결과·인용·검토 표시, 즐겨찾기·읽음 상태 및 재시작 지속성, Markdown/CSV 다운로드 컨트롤, JSONL 다운로드 컨트롤 확인. JSONL 파일을 직접 파싱하여 1개 완료 행 확인 | 브라우저가 다운로드 파일 저장 경로를 자동화 인터페이스에 노출하지 않아 Markdown/CSV 브라우저 파일 내용은 직접 열지 못함 |
| 골드셋 | **UI PASS / 정확도 BLOCKED** | 골드셋 논문·범위·분야·평가 분할·필드 답·근거 입력 및 사람 확인 체크/버전 저장 UI 확인. 평가 화면은 검증 골드 없음과 disabled 점수 실행을 표시 | 사용자 연구자가 실제 논문을 검토한 검증 골드를 입력해야 점수 계산 가능 |

## Harness 실패와 앱 실패 구분

1. C: Phase 2.4.5 때의 inline 요약 harness는 `json` 미import로 마지막 출력에서 실패했습니다. 전용 스크립트에서 필요한 import와 queue polling을 갖춰 같은 UI 업로드→파싱→분석→DB 흐름을 재실행했고 종료 코드 `0`을 확인했습니다. 앱 실패가 아니었습니다.
2. H: 첫 재시작 복구 주입은 화면이 실제로 저장하는 `keywords` 문자열 대신 목록을 payload에 넣어 `list.splitlines` 예외를 냈습니다. 이것은 harness payload 오류로 격리 DB에 실패 작업 하나를 남겼습니다. 화면과 같은 payload로 두 번째 running 작업을 만든 뒤 재시작하자 검색 3편이 정상 완료됐습니다. 앱 검색 결함으로 분류하지 않았고, 격리 실패 행은 테스트 이력으로 보존했습니다.
3. Ollama stub의 첫 연결 확인은 예상된 제한 시간 초과(ReadTimeout)였습니다. 1초 timeout을 명시했고, 동일 임시 서버에 호환 endpoint를 열자 `tags` 및 chat 호출이 복구됐습니다. 끊어진 첫 연결의 BrokenPipe는 stub 응답기가 조용히 처리하도록 수정한 뒤 재실행했습니다.

## 실제 처리 수치

| 시험 | 결과 |
|---|---|
| C 8페이지 PDF 원문 분석 | 약 511초, Qwen3:8B, 근거 페이지 p. 7 |
| H 실제 브라우저 초록 분석 | Qwen3:8B, 격리 검색 결과 3편 중 1편 실행; 결과를 UI 및 SQLite에서 재조회 |
| 실제 브라우저 모델 벤치마크 | 64.377초; 입력 1,457 tokens, 출력 1,400 tokens, 23.146 tokens/s, 모델 메모리 5,801,708,093 bytes |
| 실제 재검색 | 검색 결과 3편; 기존 제목/DOI 논문은 통합되어 논문 총계가 3으로 유지 |

벤치마크 JSONL: `reports/dashboard_benchmarks/3c6ce154-b766-4b84-aee7-ab2caa9e9537.jsonl`. 이 값은 특정 논문·프롬프트·단일 실행의 실측이며 일반 성능 보증이 아닙니다.

## 신규/재실행 테스트

- 신규 회귀: `tests.test_phase_2_5_1_recovery` 3개 통과 (429/5xx 재시도, timeout, 실제 worker 프로세스 강제 종료 후 복구·중복·보존).
- 격리 Ollama protocol fault script: unavailable timeout → local stub 복구 → malformed JSON 거부, 정상 종료.
- C 및 백업 복원 검증기: 정상 종료 코드 0.
- 전체 자동 회귀: **90개 통과** (기존 87개 + 신규 3개), 3.131초.
- `compileall` 및 변경 작업의 `git diff --check` 통과.
- `git diff --cached --check`는 Phase 2.5.1 이전부터 staged였던 AUDIT/기존 보고서·소스에서 whitespace 경고가 있어 실패했습니다. 이전 staged 파일은 보존했고 고치지 않았습니다.

## 결론

Phase 2.4.5에서 남았던 C harness 오류, 시나리오 H 재시작 지속성, DB 백업 복원은 격리 환경에서 검증했습니다. G는 제어된 API/worker/Ollama-protocol 장애 주입을 통과했지만 실사용 Ollama daemon을 강제로 끊는 검증은 사용자 서비스 보호를 위해 하지 않았습니다. 핵심 사용자 흐름의 신규 앱 실패는 발견되지 않았습니다. 다만 공식 모델 정확도는 사람 검증 골드가 없어 산출할 수 없고, Markdown/CSV 다운로드 파일을 브라우저 저장 경로에서 직접 읽지는 못했습니다. Phase 3 정확도 개선을 논하기 전에 연구자가 검증한 evaluation gold를 준비해야 합니다.
