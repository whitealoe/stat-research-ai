# Phase 2.4 기능 구현·통합 현황

점검 기준: 저장소 코드와 테스트, `AGENTS.md`, `PLANS.md`, `README.md`, `AUDIT.md`, 기존 `reports/` 벤치마크 및 Phase 2.0~2.3의 실행 기록을 대조했습니다. 이 문서는 함수 존재 여부만으로 완료를 판단하지 않습니다. 이전 단계의 실제 API/Ollama 측정은 해당 범위의 통합 근거로만 쓰며, 실제 Streamlit 사용자 여정의 검증으로 확대 해석하지 않습니다.

## 판정 기준

| 태그 | 의미 |
|---|---|
| `NOT_IMPLEMENTED` | 해당 기능 코드 또는 연결 흐름이 없음 |
| `BACKEND_ONLY` | 핵심 처리 코드는 있으나 제품 UI 경로가 없거나 제한적임 |
| `PARTIAL` | 일부 흐름만 구현되었거나 요구 기능의 일부가 빠짐 |
| `UI_CONNECTED` | Streamlit 입력이 서비스/저장 계층을 호출하고 결과를 표시함 |
| `MOCK_TESTED` | 모의·단위·AppTest로 지정된 경로를 검사함 |
| `INTEGRATION_TESTED` | 실제 API, Ollama 또는 PDF를 이용한 실행 기록이 있음 |
| `VERIFIED` | 실제 사용자가 입력부터 영속 저장·결과 확인까지 전체 흐름을 검증함 |

계층 칸은 `구현`, `부분`, `없음`, `해당 없음`으로 표시합니다. `INTEGRATION_TESTED`는 표에 기재한 범위만 보증합니다. 전체 사용자 화면에서 끝까지 검증된 기능이 아니면 `VERIFIED`를 붙이지 않았습니다.

## 기능별 판정

| 기능 | 백엔드 | 서비스 | DB | CLI | Streamlit | 자동 테스트 | 실제 통합 근거 | 태그 / 사용자 이용 판정 |
|---|---|---|---|---|---|---|---|---|
| OpenAlex 검색 | 구현 | 구현 | 구현 | 구현 | 구현 | `MOCK_TESTED` | Phase 2.4.1 실제 AppTest UI 흐름에서 2편 응답 | `UI_CONNECTED`, `MOCK_TESTED`, `INTEGRATION_TESTED`; AppTest E2E, 브라우저 수동 검수 미실시 |
| PubMed 검색 | 구현 | 구현 | 구현 | 구현 | 구현 | `MOCK_TESTED` | Phase 2.4.1 실제 AppTest UI 흐름에서 2편 응답 | `UI_CONNECTED`, `MOCK_TESTED`, `INTEGRATION_TESTED`; AppTest E2E, 브라우저 수동 검수 미실시 |
| arXiv 검색 | 구현 | 구현 | 구현 | 구현 | 구현 | `MOCK_TESTED` | Phase 2.4.1 실제 AppTest UI 흐름에서 2편 응답 및 arXiv PDF 연결 | `UI_CONNECTED`, `MOCK_TESTED`, `INTEGRATION_TESTED`; AppTest E2E, 브라우저 수동 검수 미실시 |
| DOI/PMID/arXiv ID/제목 중복 처리 및 출처 메타데이터 | 구현 | 구현 | 구현 | 구현 | 간접 연결 | `MOCK_TESTED` | 실제 검색에서 출처별 6건을 5개 통합 논문으로 저장 | `MOCK_TESTED`, `INTEGRATION_TESTED`, `UI_CONNECTED`; 사용자 관계 검토 UI 없음 |
| 출판판-preprint 관계 후보 | 구현 | 구현 | 구현 | 구현 | 출처 메타데이터만 조회 | `MOCK_TESTED` | 관계 생성 정책을 실제 출처 응답과 별도로 확인 | `MOCK_TESTED`, `PARTIAL`; 사용자 관계 확인/확정 화면 없음 |
| 관련성 1차 선별·Ollama 2차 평가 | 구현 | 구현 | 구현 | 자동 실행 선택 가능 | 검색 실행에서 자동/수동 실행 | `MOCK_TESTED` | Phase 2.4.1 실 UI 검색 직후 Qwen3:8B 실제 평가 | `UI_CONNECTED`, `MOCK_TESTED`, `INTEGRATION_TESTED`; 평가 정확도용 골드셋 없음 |
| 논문 유형 분류 | 구현 | 구현 | 구현 | 관련성 실행을 통해 저장 | 상세 근거 영역 | `MOCK_TESTED` | 실제 평가 1건은 실행되었으나 유형 정확도 실측 없음 | `UI_CONNECTED`, `MOCK_TESTED`, `PARTIAL`; 분류 품질 검증 미완료 |
| 논문·검색·분석 SQLite 저장 및 조회 | 구현 | 구현 | 구현 | 검색/분석 명령에서 사용 | 논문 목록·상세·상태 표시 | `MOCK_TESTED` | 실 UI E2E 임시 DB, 재접속 후 분석 조회, `integrity_check=ok` | `UI_CONNECTED`, `MOCK_TESTED`, `INTEGRATION_TESTED`; 기본 사용자 DB는 별도 보존 |
| 초록 분석 및 분석 캐시 | 구현 | 구현 | 구현 | `run_summarizer.py` | 논문 상세의 분석 버튼 | `MOCK_TESTED` | Qwen3:8B로 출처가 다른 초록 3편 실제 UI 분석; 동일 캐시 재호출 시 행 수 유지 | `UI_CONNECTED`, `MOCK_TESTED`, `INTEGRATION_TESTED`; 캐시 재사용 확인 |
| 공개 PDF 다운로드 | 구현 | 구현 | 구현 | 전용 일반 CLI 없음; 검증 스크립트 존재 | 논문 상세에서 버튼 | `MOCK_TESTED` | 실제 arXiv PDF를 UI에서 다운로드·파싱, 13페이지 | `UI_CONNECTED`, `MOCK_TESTED`, `INTEGRATION_TESTED`; 브라우저 수동 검수 미실시 |
| 사용자 PDF 업로드 | 구현 | 구현 | 구현 | 없음 | 기존 논문 상세의 파일 업로더 | `MOCK_TESTED`, AppTest | 공개 arXiv PDF 실제 업로드 UI → 8페이지 파싱 → Qwen3:8B 원문 분석 결과 저장 | `UI_CONNECTED`, `MOCK_TESTED`, `INTEGRATION_TESTED`; 별도 논문 레코드 자동 생성은 없음 |
| PDF 페이지 파싱·섹션·수식/표 후보 | 구현 | 구현 | 구현 | 검증 스크립트로 실행 | PDF 상세 뷰어 | `MOCK_TESTED` | 실제 arXiv PDF 5편 파싱 | `UI_CONNECTED`, `MOCK_TESTED`, `INTEGRATION_TESTED`; OCR 및 수식/표 구조 정확성 미보장 |
| PDF 원문 Map-Reduce 분석 | 구현 | 구현 | 구현 | 검증 스크립트/일반 summarizer | 범위 선택 후 분석·큐 진행 표시 | `MOCK_TESTED` | Phase 2.4.5 실제 UI에서 arXiv 13페이지 다운로드·분석 및 8페이지 업로드 PDF 분석 완료 | `UI_CONNECTED`, `MOCK_TESTED`, `INTEGRATION_TESTED`; 긴 처리 시간 및 의미 정확성 검토 한계 |
| 원문 인용 문자열·페이지 확인 | 구현 | 구현 | 분석 JSON/PDF 결과 | 일반 분석 실행 | 인용 페이지 이동 및 원문 나란히 표시 | `MOCK_TESTED` | 5편 결과의 페이지/문자열 일치 검사 기록 | `UI_CONNECTED`, `MOCK_TESTED`, 제한적 `INTEGRATION_TESTED`; 의미적 근거 일치는 별도 |
| AI 결과 검토 상태·내용 수정 | 검토 상태 구현, 내용 수정 미구현 | 상태 저장 API | 검토 상태 저장 | 상태 조작 CLI 없음 | `미검토/검토 완료/수정 필요`; 본문 수정 기능 없음 | `MOCK_TESTED` 및 AppTest 상태 변경 | 라이브 E2E에서 초안 경고 확인, 검토 완료 상태 저장 | `PARTIAL`, `UI_CONNECTED`, `MOCK_TESTED`, `INTEGRATION_TESTED`; 사람이 내용 수정·의미 검토한 것은 아님 |
| 다중 모델 벤치마크 | 구현 | 기존 순차 벤치마크 서비스 | 작업 큐 + 실행별 JSONL | `--benchmark` | 모델 평가 → 설치 모델 확인·논문/범위/모델 선택·작업 등록·결과 조회/다운로드 | `MOCK_TESTED`, 실 AppTest | 실제 초록에서 Qwen3.5:9B·Qwen3:8B 실행, JSONL 생성과 다운로드 컨트롤 확인; Qwen3:14B는 예약 메모리 기준으로 건너뜀 | `UI_CONNECTED`, `MOCK_TESTED`, `INTEGRATION_TESTED`(완료 모델 한정); 사람 검증 정확도 점수는 별도 |
| 골드셋 직접 입력·분할·수정 이력 | 구현 | 품질 평가 저장소 | 버전 스냅샷, 분야, 필드별 근거 | 전용 CLI 없음 | 모델 평가 → 분야별 골드 입력·AI 후보 초안 복사·이전 버전 조회 | `MOCK_TESTED`, AppTest; 구 스키마 데이터 보존 마이그레이션 테스트 | 사람 검증 데이터셋 생성/사용 기록 없음 | `UI_CONNECTED`, `MOCK_TESTED`, `PARTIAL`; 실제 공개 논문 골드셋은 사용자 검토 필요 |
| 모델 품질 평가(P/R/F1·숫자·JSON·인용·환각 proxy) | 구현 | 검증된 evaluation 골드만 허용 | 실행·필드 점수·사람 오류 판정 | 전용 CLI 없음 | 모델 평가 → SQLite/벤치마크 결과 선택·대응 비교·사람 판정 | `MOCK_TESTED`, AppTest; 빈/미검증 골드 차단 | 공식 점수는 사람 검증 골드가 없어 산출하지 않음 | `UI_CONNECTED`, `MOCK_TESTED`; 실제 점수는 검증 골드 구축 후 가능 |
| CSV/Markdown 보고서 내보내기 | 구현 | 구현 | 검색/분석 저장 결과 사용 | 검색 CSV 및 분석 JSONL | 현재 페이지 선택 후 CSV/Markdown | `MOCK_TESTED` | 라이브 AppTest에서 논문 선택 및 다운로드 컨트롤 호출; 실제 브라우저 파일 저장은 미확인 | `UI_CONNECTED`, `MOCK_TESTED`, `INTEGRATION_TESTED`; CLI/DB 및 UI 컴포넌트 검증 |
| 일간/주간 보고서·주기 검색 자동화 | 없음 | 없음 | 관련 스케줄 상태 없음 | 없음 | 없음 | 없음 | 없음 | `NOT_IMPLEMENTED` |
| 설정 변경·보존 | YAML 로딩 | 기존 서비스에서 소비 | DB 설정 테이블 없음 | `--config` 일부 CLI | 환경 설정 메뉴에서 검색어/기간/수량/출처/모델을 JSON 기본값 파일로 저장 | `MOCK_TESTED` | 격리된 DB로 실제 브라우저에서 저장 확인; AppTest 새 인스턴스 재실행 후 설정과 DB 보존 확인 | `UI_CONNECTED`, `MOCK_TESTED`, 제한적 `INTEGRATION_TESTED`; 앱 프로세스 재시작 실험은 아님 |
| DB 백업/복원 | 마이그레이션 전 백업 일부 | 대시보드 첫 품질 스키마 생성 때 백업 | SQLite 백업 파일 생성 | 백업 관리 CLI 없음 | 복원/백업 관리 없음 | 마이그레이션 테스트 일부 | 기존 백업 및 무결성 기록은 있으나 복원 리허설 없음 | `PARTIAL`, `MOCK_TESTED`; 복원 사용자 기능 미구현 |
| 시스템 상태/Ollama 연결 상태 | `dashboard/health.py` 요청 시 상태 probe | Ollama localhost·SQLite·3개 학술 API, 디스크·메모리 조회 | 상태 검사 요약 로그 | 없음 | 작업 관리 → 시스템 상태에서 명시적 검사 | 연결/오류/리다이렉션 모의 테스트 | 실 Ollama 및 외부 API 상태는 이번 환경에서 미확인 | `UI_CONNECTED`, `MOCK_TESTED`; live probe는 사용자 실행 필요 |
| 실행 로그 및 재시도 현황 | 작업 큐 이벤트·오류 상세 저장 | 상태·재시도 서비스 | `research_job_logs` 및 작업 오류 필드 | 없음 | 작업 관리 → 통합 실행 로그 | 오류·재시도 테스트 | 실제 작업 로그는 아직 없고 기본 DB에 신규 테이블만 확인 | `UI_CONNECTED`, `MOCK_TESTED`; 장기 운영 검증 미실시 |
| 영속 작업 큐·진행률·취소·재시도·복구 | `dashboard/jobs.py` 상태/claim/복구 | 단일 worker가 기존 검색·관련성·요약·벤치마크 서비스를 호출 | `research_jobs`, `research_job_items`, `research_job_logs` | 별도 CLI 없음 | 검색·분석·벤치마크 등록, 작업 관리에서 진행/취소/실패 재시도 | 상태·중복·안전 경계 취소·실패 재시도·복구·AppTest | 실 API 검색·Qwen3 분석 작업과 벤치마크 큐 완료; 분리 Python 프로세스에서 테스트 DB 논문/완료 작업 재조회 | `UI_CONNECTED`, `MOCK_TESTED`, `INTEGRATION_TESTED`; 강제 종료 복구 실험은 미실시 |

## Phase 2.4.2 대시보드 상태 (2026-12-07)

- 8개 메뉴(대시보드, 논문 검색, 논문 보관함, AI 분석, 분석 검토, 모델 평가, 작업 관리, 환경 설정)를 추가하고 기존 서비스 및 DB 호출을 연결했습니다.
- 검색 화면에서 선택 논문을 논문 보관함 상세 또는 AI 분석 화면으로 넘깁니다. 검색 조건은 세션과 별도 기본값 파일에 보존하고, 논문 보관함의 필터·페이지 이동·정렬을 유지합니다.
- 통계 카드는 SQLite 집계에서만 가져옵니다. 작업 관리 페이지는 저장된 검색/분석 상태를 표시하고, 백그라운드 작업 큐·취소·단계별 진행률은 제공하지 않는다고 명시합니다.
- 설정 저장은 루트 `config.yaml`을 덮어쓰지 않는 `dashboard_preferences.json`을 사용합니다. 생성 경로는 SQLite DB 파일과 같은 디렉터리입니다.
- AppTest 72개 전체 통과. 브라우저 수동 확인은 격리 DB에서 메뉴 이동, 검색결과 선택 후 AI 분석 화면의 동일 논문 표시, 기본 설정 저장 성공 메시지까지 확인했습니다. 실제 모델 호출이나 프로세스 재시작은 브라우저 확인에 포함하지 않았습니다.
- 따라서 메뉴와 위 브라우저 여정은 `INTEGRATION_TESTED` 범위로 기록하며, 전체 사용자 흐름의 `VERIFIED`로 분류하지 않습니다.

## Phase 2.4.3 작업 실행 관리 상태 (2026-12-07)

- SQLite 작업·논문별 항목·통합 로그 테이블과 5개 상태, 활성 작업 중복 방지, `BEGIN IMMEDIATE` 단일 claim을 추가했습니다.
- OS 파일 잠금으로 동일 DB worker 및 Ollama 호출을 프로세스 간 직렬화합니다. 실행 중 모델/API 호출은 강제 중단하지 않고 취소 플래그를 다음 안전 경계에서 적용합니다.
- 재시작 때 실행 중인 항목만 pending으로 복구하며 완료 항목·분석 캐시를 보존합니다. 실패 항목만 별도 작업으로 재시도하고 ETA는 실제 처리 시간 평균을 사용합니다.
- 기존 사용자 DB를 온라인 백업한 뒤 스키마를 추가했습니다. 논문 30편, 분석 3건, 무결성 `ok`를 확인했습니다. 실모델 작업 실행과 실제 외부 API health probe는 이번 환경에서 수행하지 않았습니다.
- 세부 검증 및 미해결 항목은 `PHASE_2_4_3_REPORT.md`를 참조하세요. `VERIFIED`는 부여하지 않았습니다.

## Phase 2.4.4 모델 벤치마크·골드셋 평가 UI (2026-12-07)

- 모델 평가 메뉴에 설치 모델 조회, 논문과 초록/파싱 원문 선택, 모델별 영속 벤치마크 작업 등록, 실행별 JSONL 결과·시간·토큰·속도·메모리·요약·근거 조회와 다운로드를 연결했습니다. 기존 순차 벤치마크 서비스와 Phase 2.4.3 작업 큐를 사용합니다.
- 분야별 공개 논문을 골라 필드 정답과 필드별 페이지/섹션/인용 근거를 직접 입력하고, 개발/평가 분할, 검토자, 버전 이력을 저장할 수 있습니다. AI 분석은 미검증 후보로 표시되며, 후보 복사 및 버전 복원은 매 새 버전의 사람 확인 체크를 초기화합니다.
- 공식 정확도 평가는 evaluation 분할의 사람 검증과 실질 정답이 있는 골드셋만 사용합니다. 빈 골드셋으로는 실행 기록이나 점수를 만들지 않습니다. 대응 모델별 P/R/F1, 수치 proxy, lexical 환각률, JSON/인용 확인, 시간·토큰 처리량·메모리, 사람 판정 및 오류 유형을 조회하고 CSV/Markdown을 내려받습니다.
- 기존 SQLite에 열을 추가하기 전 온라인 백업 절차를 넣었습니다. 구 스키마 데이터 보존 마이그레이션 테스트를 추가했고, 수동 백업 `data/backups/papers_before_phase_2_4_4_20261207.db`는 30편 및 `integrity_check=ok`로 확인했습니다.
- Phase 2.4.4 당시 자동 검증 87개 통과. Phase 2.4.5에서 설치 모델 조회·실제 벤치마크 큐·JSONL 다운로드를 Qwen3.5:9B/Qwen3:8B로 추가 검증했습니다. 검증 골드셋이 없어 공식 점수는 생성하지 않았습니다.
- 상태는 `UI_CONNECTED`, `MOCK_TESTED`, 벤치마크 실행 경로는 `INTEGRATION_TESTED`입니다. 정확도 점수는 검증 골드셋을 사용자가 작성한 뒤에만 산출할 수 있으며, 자동 lexical 점수는 사람의 의미 판정을 대체하지 않습니다.

## Phase 2.4.5 전체 시스템 통합 검증 (2026-12-08)

- 실제 공식 OpenAlex, PubMed, arXiv API 응답 및 Streamlit 작업 큐를 거친 5편 검색을 확인했습니다. DB에 세 출처 provenance가 남고, Qwen3:8B 초록 분석 3편과 캐시/즐겨찾기/읽음/검토 상태가 저장됐습니다.
- 실제 OpenAlex OA/arXiv 공개 PDF 13페이지를 대시보드에서 내려받아 파싱하고, Qwen3:8B 원문 Map-Reduce 분석 후 DB 재접속으로 결과와 `integrity_check=ok`를 확인했습니다. 실제 공개 arXiv PDF 업로드 UI로 8페이지를 파싱하고 원문 분석 작업 완료도 확인했습니다.
- 모델 평가 UI에서 Qwen3.5:9B와 Qwen3:8B를 순차 실행하고 모델별 JSONL과 다운로드 컨트롤을 확인했습니다. 정확한 원문 초록 측정에서 9B는 26.327초/35.479 token/s/7.80GB, 8B는 39.347초/23.606 token/s/5.80GB였습니다. 별도 실행의 14B는 가용 13.13GB와 4GB 예약 기준으로 안전하게 건너뛰었습니다. 측정값은 같은 실험 내 단일 입력 결과이며 일반 성능 보증이 아닙니다.
- 시나리오 판정: A 검색→초록 `PASS`, B 검색→공개 PDF 원문 `PASS`, C PDF 업로드→원문 `PASS(검증 assert 이후 harness JSON 출력 오류)`, D 분석/근거 검토 `PASS`, E 실제 벤치마크 부분 `PASS`/골드 기반 정확도 평가 `BLOCKED`, F 내보내기 `PASS`, G 라이브 장애복구 `NOT_RUN`(모의 회귀 테스트 통과), H 영속성 `PARTIAL`(새 SQLite 연결 및 분리 Python 프로세스 재조회, 전체 Streamlit OS 프로세스 재기동은 미시험).
- 전체 회귀 테스트 87개 통과(단위·모의 테스트와 Streamlit AppTest 포함). 실제 통합은 A/B/C/D/F 및 벤치마크 일부. 초기 동기 실행 가정은 Phase 2.4.3 작업 큐 완료까지 기다리도록 검증 스크립트를 수정했습니다.
- 사용자 DB는 시험에 사용하지 않았습니다. 격리 임시 DB 및 별도 `/private/tmp` 벤치마크 DB만 사용했습니다. Phase 2.4.4 백업은 30편, 무결성 `ok`이며 복원 리허설은 하지 않았습니다.
- 세부 내용과 남은 조건은 `RELEASE_READINESS.md`를 참고하세요. 전체 시스템을 `VERIFIED`로 올리지는 않았습니다.

## 실제 사용 가능성에 대한 총평

- **실제 코드 경로가 있고 화면에서도 사용할 수 있음:** 검색, 논문 목록·필터, 즐겨찾기/읽음, 관련성 평가, 초록 및 원문 PDF 확보·분석, 근거 확인, 검토 상태, 보고서 다운로드.
- **CLI/백엔드만 있거나 화면 연결이 부족함:** 일반적인 배치 요약 실행, 전체 SQLite 백업 복원 관리.
- **일부 구현:** 공식 모델 정확도 평가는 사람 검증 evaluation 골드가 없어 아직 실행하지 않았습니다. PDF 업로드는 기존 논문에 연결되며 독립 PDF에서 논문 레코드를 만들지 않습니다. AI 결과 검토는 상태 변경만 가능하고 본문 직접 수정은 없습니다. 설정 편집과 실행 중 호출 취소는 기존 경계가 있습니다.
- **미구현/부분:** 자동 주간/일간 리서치, 분석 내용 직접 수정/버전 비교. 상태 probe는 사용자가 요청할 때 실행하며 실제 live 연결 검증은 아직 하지 않았습니다. 메뉴 존재만으로 개별 기능을 완료 판정하지 않습니다.
- **검증 한계:** Phase 2.4.5에서 실제 API·Ollama·PDF 흐름을 Streamlit AppTest로 추가 확인했지만, 이는 실제 브라우저 검수/OS 재기동과 구분됩니다. 공식 골드 기반 점수는 없고, 라이브 장애 복구 및 full app process restart는 미시험입니다. 전체 end-to-end `VERIFIED` 판정 행은 0개입니다.

Phase 2.4.1에서는 `scripts/validate_phase_2_4_1_live.py`로 실제 API/Ollama를 사용하는 Streamlit AppTest E2E를 수행했습니다. 검색, 관련성, 초록/PDF 분석, 저장·캐시·검토/읽음/즐겨찾기, 보고서 UI 및 SQLite 재접속까지 연결됐습니다. Phase 2.4.2에서 AppTest 전체 회귀와 제한된 실제 브라우저 라우팅/설정 저장을 추가로 확인했습니다. 근거 범위는 `PHASE_2_4_2_REPORT.md`를 참고하세요.

## 과거 문서 불일치 기록

- Phase 2.4.1에서 `README.md`의 CLI `--role` 안내를 실제 `general_summary|deep_analysis` 옵션에 맞췄습니다. 이후 실행 설명이 바뀌면 CLI `--help`와 함께 다시 확인해야 합니다.

## 코드/문서 전수검색 메모

- Python 파일에서 `TODO`, `FIXME`, `NotImplementedError` 또는 실제 placeholder/stub 구현은 찾지 못했습니다. `placeholder` 검색 결과는 SQLite SQL 파라미터 변수명이고, 테스트의 Stub/Mock은 테스트 대역입니다.
- 세 곳의 `pass`는 본 작업 실패 뒤 실패 상태 기록이 다시 실패한 경우 원래 오류를 보존하는 예외 처리 경로입니다. 빈 기능 본문은 아닙니다. 다만 실패 상태 기록 자체의 2차 오류가 사용자에게 별도 노출되지 않는 점은 운영 로그 개선 대상입니다.
- `dashboard/service.py`에서 `perform_search`의 OpenAlex 전용 경로와 `perform_multi_search`의 현재 다중 출처 경로가 함께 남아 있어 유지보수 시 진입점을 명확히 해야 합니다.
- `AUDIT.md` 앞부분에는 Phase 1 기준의 PubMed/arXiv/PDF 미구현 기록이 남아 있고, 뒤쪽 Phase 2.1~2.3 부록에서 구현을 갱신했습니다. 과거 기준선과 최신 상태가 한 문서에 공존하므로 본 FEATURE_MATRIX의 최신 코드 대조 판정을 우선합니다.
- `AGENTS.md`는 `config/` 디렉터리를 설명하지만 실제 사용자 설정은 루트 `config.yaml`입니다. 문서의 구조 설명이 어긋나 있습니다.

## Phase 2.5.1 잔여 검증 업데이트 (2026-12-08)

이 절의 실행 근거는 [PHASE_2_5_1_REPORT.md](PHASE_2_5_1_REPORT.md)입니다. Phase 2.4.5의 이전 문구 중 C harness 오류와 H 프로세스 미검증은 당시 기록이며 현재 상태는 아래 결과로 갱신합니다.

| 기능/시나리오 | 최신 상태 | 실제 검증 및 남은 경계 |
|---|---|---|
| C. 사용자 PDF 업로드→원문 분석 | `UI_CONNECTED`, `INTEGRATION_TESTED` | 전용 검증기에서 공개 8페이지 PDF 업로드, Qwen3:8B, 큐 `completed`, 원문 분석/페이지 근거 DB 조회, 무결성 `ok`, 프로세스 종료 코드 0. 실제 수동 브라우저 업로드는 미실시 |
| G. 외부 API 오류 처리 | `MOCK_TESTED` | 429→503→성공 및 timeout 제어 주입 통과. 실제 학술 API에는 오류를 유발하지 않음 |
| G. Ollama protocol 오류 처리 | `MOCK_TESTED`, `INTEGRATION_TESTED`(격리 localhost protocol stub 한정) | 임시 포트 요청 timeout→stub 응답 복구→malformed JSON 거부. 실제 사용 Ollama daemon은 연결 확인만 하고 중단하지 않음 |
| G. SQLite worker 프로세스 복구 | `MOCK_TESTED`, `INTEGRATION_TESTED`(격리 worker subprocess) | 실행 중 별도 worker process 강제 종료 후 미완료 항목 재대기, 완료 결과 보존, 활성 중복 방지 및 재완료. 사용자 DB 불사용 |
| H. Streamlit 서버 재시작 및 데이터 보존 | `UI_CONNECTED`, `INTEGRATION_TESTED` | 실제 격리 Streamlit 서버 종료·재시작. 재시작 시 running 검색이 복구되어 OpenAlex 3편 완료. 초록 분석, favorite/read/reviewed 유지, `integrity_check=ok` |
| 백업·복원 | `INTEGRATION_TESTED` | 기존 30논문/3분석 백업 복사본을 별도 경로에서 복원하고 Streamlit 통계 30을 확인. 원본/기본 DB 미변경 |
| 브라우저 보고서/JSONL 다운로드 | `UI_CONNECTED`, 일부 `INTEGRATION_TESTED` | 실제 브라우저에서 Markdown·CSV·JSONL 버튼을 조작. JSONL 파일 1행을 파싱해 완료 상태와 지표를 확인. Markdown/CSV 저장 파일 내용은 직접 재열기 미검증 |
| 골드셋 공식 평가 | `PARTIAL`, 정확도 산출 `BLOCKED` | UI 필드 입력·분야·분할·사람 검증 체크와 미검증 gold 평가 차단을 확인. 검증된 evaluation gold 없음 |

- Phase 2.5.1 종료 검증: 전체 테스트 90개 통과, `compileall` 통과, 신규 변경분 `git diff --check` 통과. 사전 staged였던 파일의 `git diff --cached --check` whitespace 경고는 사용자 기존 변경을 보존하기 위해 수정하지 않았습니다.

- CUA 브라우저 실검증 및 작업 로그의 실패 1건은 첫 H harness payload에서 `keywords`를 list로 전달한 오류입니다. 화면과 같은 문자열 payload로 재실행해 정상 완료했습니다. 앱 구현 실패가 아니라 harness 입력 구성 오류로 분리했습니다.
- Phase 2.5.1에도 전체 사용자 시스템을 `VERIFIED`로 확대하지 않습니다. 실제 Ollama daemon outage, Markdown/CSV 다운로드 파일을 브라우저 저장 위치에서 재열기, 사람 검증 골드 기반 점수는 남아 있습니다.
