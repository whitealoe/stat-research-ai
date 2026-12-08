# Phase 2.4.3 — 작업 실행 관리 및 시스템 상태 보고서

작성일: 2026-12-07

## 구현 내용

- `dashboard/jobs.py`에 SQLite 영속 작업(`research_jobs`), 논문별 항목(`research_job_items`), 통합 이벤트 로그(`research_job_logs`)를 추가했습니다. 상태는 `pending`, `running`, `completed`, `failed`, `cancelled`입니다.
- 논문 검색, 수동/자동 관련성 평가, 초록·원문 분석을 대기열에서 처리합니다. 기존 검색·평가·`summarize_paper` 서비스를 사용하며 Streamlit rerun 시 버튼이 같은 활성 idempotency key를 등록하면 기존 작업 ID를 돌려줍니다.
- 단일 worker가 항목을 한 번에 하나씩 claim합니다. SQLite `BEGIN IMMEDIATE`와 running 항목 검사, DB별 OS 파일 잠금으로 동시 claim 및 별도 Streamlit 프로세스의 worker 중복을 방지합니다. Ollama 호출도 앱 프로세스 간 파일 잠금으로 한 번에 하나만 허용합니다.
- 작업 관리에서 논문별 상태, 전체 완료/실패/취소 수, 모델, 오류, 실제 완료 항목 경과 시간 기반의 잔여 예상 시간, 취소, 실패 항목만 새 작업으로 재시도, 통합 로그를 확인할 수 있습니다.
- 진행 중 API/Ollama 호출을 강제 종료하지 않습니다. 취소 플래그를 DB에 기록하고, 검색은 현재 검색 요청 전체가 반환된 뒤, 분석은 현재 논문 항목이 끝난 뒤 다음 항목부터 중단합니다. 완료 항목 및 기존 분석 캐시는 유지됩니다.
- worker 시작 시 DB에 남은 `running` 작업과 항목만 `pending`으로 복구합니다. 완료된 논문 항목은 재처리하지 않습니다.
- `dashboard/health.py`와 화면 상태 탭에서 Ollama localhost, SQLite `quick_check`, OpenAlex·PubMed·arXiv HTTPS API, psutil 메모리·디스크 상태를 버튼으로 점검합니다. 외부 호출에는 4초 timeout, 리다이렉션 미허용을 적용했습니다.

## 데이터 보호

- 스키마 추가 전 `data/backups/papers_before_phase_2_4_3_20261207.db`를 SQLite 온라인 백업으로 생성했습니다. 백업 무결성은 `ok`, 논문 30편과 분석 3건을 확인했습니다.
- 기본 DB에는 테이블을 추가하는 방식으로만 적용했습니다. 적용 후 논문 30편, 분석 3건, 기존 검색 기록 1건과 `PRAGMA integrity_check=ok`를 확인했습니다.
- 작업 대기열은 비어 있었습니다. DB 경로와 기존 Python 가상환경을 유지했습니다.

## 검증

명령: `PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -v`

- 전체 82개 테스트 통과.
- 신규 큐 테스트 7개: 동시 중복 등록, 서로 다른 작업의 단일 실행 제한, 상태 전이·진행률, 안전 경계 취소, 실패 항목만 재시도, 완료 항목 보존 및 재시작 복구, 기존 분석 서비스 호출 연결.
- 신규 시스템 상태 테스트 2개: 구성요소별 측정값, 리다이렉션 및 비로컬 Ollama 제한.
- Ollama OS 잠금 테스트 1개 및 기존 8개 메뉴 AppTest 통과.
- 실제 DB에 additive schema 적용 후 행 수/무결성 확인.
- `.venv/bin/python -m compileall -q src tests scripts` 및 `git diff --check` 통과.

## 실제로 실행하지 않은 검증 및 제한

- 실제 Ollama 분석 job, 다중 논문 장시간 처리, 모델 실행 중 취소의 체감 동작은 호출하지 않았습니다. 테스트에서는 서비스 연결을 mock으로 확인했습니다.
- 강제 프로세스 종료를 발생시켜 재시작한 실험은 하지 않았습니다. SQLite에 `running` 상태를 남긴 뒤 복구 메서드를 재실행하는 테스트로 상태 전이를 검증했습니다.
- 실제 OpenAlex·PubMed·arXiv health endpoint와 Ollama localhost 상태는 이 실행에서 호출하지 않았습니다. 상태 화면에서 사용자가 요청하면 확인할 수 있습니다.
- 검색 작업은 단일 검색 요청 단위로 진행률을 보입니다. 관련성/분석 배치에서는 논문별 진행률을 제공합니다. API/Ollama 내부 단계 단위 진행률은 제공하지 않습니다.
- 취소는 현재 API 또는 모델 호출의 즉시 중단을 의미하지 않습니다. 장시간 현재 논문 호출 동안에는 상태가 취소 요청으로 표시되고 호출이 끝난 뒤 대기 항목을 중단합니다.
- 예상 시간은 최소 한 개 완료/실패 항목이 있어야 표시됩니다. 이전 측정이 없으면 `측정 데이터 없음`으로 나타납니다.
- 작업 및 이벤트 로그의 자동 보존기간/정리 기능은 아직 없습니다. 장기 사용 시 SQLite DB 크기를 확인해야 합니다.

## 변경 파일

- `src/stat_research_ai/dashboard/jobs.py`
- `src/stat_research_ai/dashboard/health.py`
- `src/stat_research_ai/dashboard/app.py`
- `src/stat_research_ai/dashboard/service.py`
- `tests/test_jobs.py`
- `tests/test_health.py`
- `tests/test_dashboard.py`
- `AGENTS.md`, `README.md`, `FEATURE_MATRIX.md`, `PLANS.md`
- `data/backups/papers_before_phase_2_4_3_20261207.db`

