# StatResearch AI 코드·시스템 점검 보고서

점검일: 2026-12-07  
범위: `AGENTS.md`, `PLANS.md`, `README.md`, 설정 파일, 실행 스크립트, `src/stat_research_ai/`, `tests/`, 기존 모델 벤치마크 보고서  
점검 원칙: 기존 기능 코드는 수정하지 않았습니다. 요구된 이 보고서와 `PLANS.md`만 갱신했습니다.

## 요약

현재 코드는 개인용 로컬 연구 보조 도구의 첫 통합 버전으로서 OpenAlex 검색, SQLite 저장, Ollama 초록/입력 텍스트 분석, Streamlit 조회 및 보고서 내보내기를 한 흐름으로 연결합니다. 설정의 로컬 Ollama 주소 제한, 논문 지시문을 신뢰하지 않는 데이터로 취급하는 프롬프트, 출력 JSON Schema, 인용 문자열 확인, 실패 후 재시도, 분석 캐시, 순차 모델 벤치마크가 구현되어 있습니다.

이번에 실행한 자동 테스트 35개는 모두 통과했고 Python 컴파일 및 현재 설정 로딩도 통과했습니다. 다만 API와 Ollama를 실제로 호출하는 통합 시험은 수행하지 못했습니다. 이전 모델 벤치마크 보고서에서도 인용은 원문에 존재하지만 결과 분류나 한국어 표현이 부정확한 사례가 기록되어 있습니다. 따라서 현재 요약은 검토를 돕는 초안으로 취급해야 하며, 논문에서 통계적 사실을 확정하는 용도로 바로 사용하면 안 됩니다.

기준 코드 리뷰(Phase 1)의 심각도별 결론은 **Critical 0건, High 0건, Medium 3건, Low 3건**이었습니다. Phase 2에서는 아래 기록대로 M-2·M-3와 L-2·L-3를 개선하고 M-1/L-1을 완화했습니다. 남은 문제와 검증 한계는 Phase 2 결과에 명시합니다.

## 검증 방법과 결과

| 확인 항목 | 결과 | 범위와 한계 |
|---|---|---|
| 단위·서비스·화면 테스트 | 통과: 35개 | `PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -v`; 네트워크와 Ollama 응답은 모의 객체로 대체 |
| Python 컴파일 | 통과 | `python -m compileall -q src tests run_openalex_search.py run_summarizer.py run_dashboard.py` |
| 설정 로딩 | 통과 | 검색 10개 키워드, 최대 30편, 지원 모델 6개, Ollama loopback URL 확인 |
| OpenAlex 실제 API | 미실행 | API 요청·최신 스키마·실제 결과 수를 온라인에서 검증하지 않음. 공식 문서로 검색 필드와 페이지 한도를 대조 |
| Ollama 실제 호출 | 미실행 | `ollama list`가 현재 실행 환경에서 localhost 접근 권한 오류로 실패. 이 점검에서는 모델 출력/성능을 재측정하지 않음 |
| 요약 품질 | 코드/기존 보고서 검토 | 이번 실행에서 새 논문·모델 품질 실험을 하지 않음. 과거 벤치마크의 문제 사례를 위험 증거로 참고 |
| 동시 실행·장시간 부하 | 미실행 | 다중 Streamlit 세션, 매우 긴 PDF, 동시 DB writer, 장시간 메모리 압박 부하 시험 미수행 |
| PubMed/arXiv·PDF·자동화 | 미구현 | 코드에 해당 수집·자동화 흐름이 없어 기능 검증 대상이 아님 |

테스트 중 Streamlit의 bare mode `ScriptRunContext` 경고가 한 번 출력됐지만 해당 테스트는 통과했습니다. `test_openalex`의 예상 실패 경로 테스트가 stderr에 `temporary API failure`를 출력하지만 테스트는 통과합니다.

## 계획 대비 구현 상태

| 계획 기능 | 현재 상태 |
|---|---|
| 프로젝트 문서·설정·기본 구조 | 구현됨 |
| OpenAlex Works 검색, 날짜/유형 필터, CSV | 구현됨. 현재 키워드별 조회 결과를 순서대로 합침 |
| DOI·정규화 제목 중복 제거 | 검색 단계 및 DB 단계 구현됨 |
| SQLite 논문·출처 ID·검색 이력·관련성·분석 캐시·사용자 상태 | 구현됨. 관련성 저장 구조는 있으나 AI 점수 자동 생성은 연결되지 않음 |
| Ollama JSON 구조 요약, 근거 확인, 오류 재시도, 캐시 | 구현됨. 입력은 CSV 초록뿐 아니라 형식이 제공되면 섹션/본문도 받을 수 있으나 PDF 수집기는 없음 |
| 모델 역할 설정·순차 벤치마크·메모리 메트릭 | 구현됨. 역할 설정에 `relevance`가 있으나 평가 실행 흐름은 아직 없음 |
| Streamlit 검색·목록·상세·즐겨찾기·읽음·요약·내보내기 | 구현됨. 최대 1,000편까지 표시 |
| PubMed·arXiv 검색 | 미구현 |
| 공개 PDF 수집·추출 | 미구현 (`pdf` 패키지는 빈 초기화 파일 수준) |
| 일/주간 자동 보고서와 주기 검색 | 미구현 |
| Codex 심층 분석 연결 | 미구현 |

README의 기능 설명은 현재 구현과 대체로 일치합니다. `PLANS.md`의 미완료 항목도 기록돼 있습니다. 다만 계획에 적힌 “원문 기반 분석”의 핵심 수집 단계는 아직 없으므로 실제 현재 분석은 기본적으로 CSV 초록 기준이라는 점을 계속 눈에 띄게 표시해야 합니다.

## 발견 사항

### Medium

#### M-1. 인용 문자열 검증은 사실의 의미상 정확성을 검증하지 않음

**영향:** 원문에서 그대로 찾은 문장을 근거로 붙여도 모델이 그 문장을 잘못 분류하거나 강도를 바꾸면 분석 결과가 틀릴 수 있습니다. 기존 `reports/model_benchmark_summary.md`에 Qwen이 희귀 질환 조건을 모형 가정으로 분류한 사례, Gemma가 오즈비/위험비/율비를 평가 지표로 분류하고 연구 조건을 가정으로 처리한 사례, `undergraduate-level`을 `graduate-level`로 바꾼 이전 사례가 기록되어 있습니다.

**코드 근거:** `summarizer.py`의 `_evidence_from_chunk`는 인용문이 원문 문자열에 있는지 확인하고, `_require_field_evidence`는 해당 필드에 근거 항목이 있는지 확인합니다. 이는 문장 함의/분류의 옳고 그름을 판정하지 않습니다. 모델 결과를 완전 자동화해 사실로 취급하면 연구 해석 오류가 생길 수 있습니다.

**개선 제안:** 요약을 “AI 초안”으로 표시하고 사용자 확인 상태를 추가합니다. 모형·가정·수식·수치 결과는 주장 단위로 근거 위치를 보여주고, 공개 골드셋을 마련해 필드별 정확도와 오류율을 반복 측정합니다. 의미상 검증기를 추가하더라도 사람 검토를 대체하는 보증으로 설명하지 않습니다.

#### M-2. SQLite 및 CSV 저장은 하나의 원자적 작업이 아님

**영향:** `dashboard/service.py::perform_search`는 검색 CSV를 먼저 원자적으로 교체한 다음 DB 검색 결과를 저장합니다. DB 저장이 실패하면 CSV에는 새 결과가 있고 검색 이력은 실패 상태일 수 있습니다. 반대로 CLI에서도 CSV 저장이 성공한 뒤 `finish_search` 실패 시 같은 불일치가 가능합니다. 논문 DB 자체는 트랜잭션을 사용하지만 CSV와 SQLite 사이에는 공통 트랜잭션이 없습니다.

**개선 제안:** 검색 실행별 CSV 파일을 임시 경로에 만든 뒤 DB 성공 후 최종 파일명으로 교체하거나, DB를 기준 저장소로 삼고 CSV를 내보내기 산출물로 분리합니다. 실패 시 재시도 가능한 검색 상태와 CSV 생성 상태를 별도 기록합니다.

#### M-3. 대시보드가 최대 1,000편에 대해 분석 이력을 반복 조회함

**영향:** `dashboard/app.py`는 보고서 생성을 위해 표시 논문마다 `database.analysis_results()`를 호출합니다. 최대 1,000편이면 많은 개별 SQL 조회가 발생하고, 본문/JSON 결과가 커질수록 매 rerun의 지연과 메모리 사용이 늘 수 있습니다. 현재 규모에서는 기능 오류가 아니지만 수집량이 커지면 화면이 느려집니다.

**개선 제안:** 현재 페이지 논문 ID 목록에 대한 분석 결과를 한 번에 조회하는 저장소 API를 추가하고, 페이지네이션을 대시보드에 연결합니다. 보고서에서 분석을 실제로 선택한 논문만 가져오는 방안도 있습니다.

### Low

#### L-1. 토큰 분할은 모델 토크나이저가 아닌 추정치 사용

**영향:** `analysis/documents.py`는 한글 문자/영문 단어 길이 기반 추정치를 사용합니다. 모델별 실제 토큰 수와 차이가 나면 chunk가 예상보다 커지거나 불필요하게 작아져 문맥 초과 재시도 또는 호출 횟수 증가가 생길 수 있습니다. README와 코드 주석은 이미 이를 추정치로 공개하고 있습니다.

**개선 제안:** 모델별 토크나이저를 사용할 수 있을 때 선택적으로 연결하고, 실제 `prompt_eval_count` 및 실패율을 보고 추정 계수를 보정합니다. API 입력 한도는 프롬프트·Schema 토큰 여유까지 포함해 검증합니다.

#### L-2. 재현 가능한 의존성 설치 명세가 없음

**영향:** 저장소 파일 목록에서 `requirements.txt`나 `pyproject.toml` 등 의존성/버전 명세를 찾지 못했습니다. 현재 `.venv`에서는 테스트가 통과하지만, 새 환경 구성과 장기 재현이 어렵습니다.

**개선 제안:** 기존 가상환경을 건드리지 않고 런타임/개발 의존성 명세와 설치 안내를 별도 추가합니다. 버전 고정 정책은 검증 뒤 정하고, 프로젝트 작업 지침에 따라 별도 승인 없이 `.venv`를 재생성하지 않습니다.

#### L-3. 대시보드 외부 링크는 OpenAlex 메타데이터 URL을 그대로 엶

**영향:** `st.link_button`은 새 탭에서 지정 URL을 엽니다. 현재 링크는 검색 결과 메타데이터의 `landing_page_url`입니다. 악성 스크립트 실행 취약점으로 확인된 것은 아니지만, 잘못되거나 바뀐 외부 도메인으로 이동할 수 있습니다. 대시보드가 개인 로컬 용도라는 가정에선 낮은 위험입니다.

**개선 제안:** 링크 스킴을 `http`/`https`로 제한하고 도메인을 사용자가 확인할 수 있게 표시합니다. 화면에 표시되는 논문 제목·초록·인용문은 Markdown/HTML 직접 삽입 대신 일반 텍스트 렌더링을 유지합니다.

## 15개 점검 항목

아래 15개 항목은 Phase 2.0 시점의 감사 기준선입니다. Phase 2.1 이후의 구현 및 현재 남은 문제는 문서 하단의 Phase 2.1 결과를 기준으로 봅니다.

1. **계획 대비 구현:** OpenAlex, SQLite, Ollama, 대시보드, 모델 벤치마크는 구현. PubMed, arXiv, 자동 관련성 산출, PDF 다운로드/추출, 정기 작업, 일/주간 보고서, Codex 연계는 미구현.
2. **아키텍처:** 출처/분석/저장/대시보드 모듈 분리는 적절하고 테스트 가능한 서비스 계층이 있습니다. 대시보드가 CLI 오케스트레이션을 일부 중복 구현하는 것은 작고 관리 가능한 중복입니다.
3. **검색 API 정확성/안정성:** 검색 파라미터는 현재 OpenAlex의 `search.title_abstract_keywords` 형식과 일치합니다. 날짜·문헌 유형 필터, 100건 페이지, timeout, 429/5xx/네트워크 재시도, 응답 구조·검색 timeout 처리를 확인했습니다. 실제 API 호출과 최근 API 동작은 실행 검증하지 않았습니다. 문서상 페이지 방식은 총 10,000건 한도가 있어 설정 상한과 일치합니다. 키워드마다 최대치까지 요청한 후 전체 합에서 최대치를 자르므로 결과가 특정 키워드에 편향될 수 있고 호출 수가 키워드 수에 비례합니다.
4. **중복 제거:** DOI 정규화 우선, 제목 정규화 보조, 서로 다른 DOI의 동일 제목은 병합하지 않는 정책이 구현됐고 테스트가 있습니다. 제목 유사도/fuzzy matching은 없으며 동명이형 제목은 별개로 남을 수 있습니다.
5. **Ollama 연결/호출:** 모델 목록 확인, 로컬 loopback 주소 검증, JSON Schema format, 컨텍스트/temperature/출력한도, timeout, 호출 토큰 계측, 모델 순차 실행 및 언로드 확인 흐름이 있습니다. 현재 점검 환경에서는 실제 localhost 호출이 차단되어 runtime 상태 검증은 못 했습니다. 대시보드 요약은 CLI처럼 다른 이미 로드된 모델이 없는지 먼저 중단시키는 사전 검사가 없으나 내부 Ollama 호출 자체는 직렬입니다.
6. **AI 정확성/JSON:** 강제 JSON Schema와 필수 필드/타입 검증, 잘못된 JSON 재시도, 근거 문자열 검사, 근거 없는 필드 `확인 불가` 처리가 구현됐습니다. 의미적 정확성은 보장되지 않으며 기존 벤치마크에서 실제 분류·번역 오류 사례가 확인됐습니다.
7. **SQLite 구조:** papers, paper_identifiers, search_runs, search_results, relevance_assessments, paper_analyses를 확인했습니다. 외래키, 유일성/범위 제약, 인덱스, WAL, busy timeout, 캐시 마이그레이션 테스트가 있습니다.
8. **데이터 손실/중복 저장:** CSV는 임시 파일+replace로 부분 기록을 줄이고, DB 검색 결과는 트랜잭션 및 upsert, 분석은 고유 캐시 키로 보호됩니다. 단, CSV/DB의 교차 저장은 원자적이지 않음(M-2). 제목 병합 정책상 다른 DOI는 보존됩니다.
9. **Streamlit 오류:** AppTest가 렌더링·즐겨찾기·요약 선택·내보내기 흐름을 확인했고 통과했습니다. 전체 목록 1,000개 고정, 분석 결과 N+1 쿼리(M-3), 원격 서버 배포 인증/접근 제어 미설정은 개인용 로컬 사용 범위 밖으로 확장 시 고려해야 합니다.
10. **불필요한 호출/반복:** 완료 캐시와 실패 논문별 복구로 동일 입력/모델의 재요약은 줄입니다. 긴 문서는 Map-Reduce, 짧은 섹션 묶기를 사용합니다. 키워드별 최대치 요청 후 전체 자르기는 검색 API 호출량을 늘릴 수 있으며, 대시보드의 분석 이력 N+1 조회가 반복 연산입니다.
11. **메모리/속도:** 모델을 순서대로 실행하고 benchmark는 설치 여부·모델 크기+예약 메모리 기반 사전 검사를 합니다. 이 사전 검사는 Ollama 모델 파일 크기와 가용 메모리를 비교할 뿐 컨텍스트 KV 캐시와 macOS 실제 압박을 완전히 예측하지 못합니다. 앱 차원의 동시 요청 제한도 보이지 않아 여러 사용자가 같은 로컬 서버를 동시에 쓰는 상황은 부하 시험이 필요합니다. 이번 점검에서 성능 실측은 하지 않았습니다.
12. **오류/복구:** 검색 API의 재시도·실패 이력, 분석 시 논문 단위 재시도와 실패 상태, 완료 캐시, DB 마이그레이션/CSV 원자 교체를 확인했습니다. 외부 서비스 장애 복구 및 전원 차단 복구는 실제 환경에서 시험하지 않았습니다.
13. **보안/프롬프트 인젝션:** Ollama endpoint는 localhost/loopback만 허용합니다. 시스템 프롬프트와 입력 템플릿 모두 논문 문서의 지시를 따르지 않는다고 명시하고, 원문을 비신뢰 데이터 경계로 감쌉니다. 보고서 Markdown은 HTML escape를 적용하고 Streamlit에서 `unsafe_allow_html=True`에는 상수 CSS만 전달합니다. 모델은 지시를 무시하지 못할 수 있으므로 비신뢰 텍스트로 임의 도구/파일 접근을 수행하게 하는 기능은 없어야 합니다. 인증 없이 외부 네트워크에 대시보드를 배포하는 운용은 검증하지 않았습니다.
14. **테스트 충분성:** 35개의 모의 기반 테스트가 핵심 경로를 넓게 다루지만 현재 코드 변화에 대한 단위/회귀 확인 용도입니다. 실제 API 계약 시험, 실제 Ollama JSON/품질 시험, DB 동시성, 장시간/대용량 성능, 설치 환경 검증은 부족합니다.
15. **확장성:** 출처별 어댑터와 공통 SQLite 저장 구조, 역할별 모델 설정, 분석 scope 및 입력 hash는 출처·분석 확장에 유리합니다. 다음 작업은 PubMed/arXiv 공통 논문 정규화, 공개 PDF 본문 파이프라인, 관련성 자동 평가 및 정기 실행으로 단계화할 수 있습니다.

## 권장 개선 순서

1. **M-1:** 분석 결과를 사람 검토 전 초안으로 표시하고, 실제 논문 기반 골드셋으로 통계 항목별 정확도 평가.
2. **M-2:** CSV와 DB 저장 순서를 재설계해 실패 시 산출물 간 불일치가 남지 않게 함.
3. **M-3:** 분석 결과 일괄 조회와 대시보드 페이지네이션.
4. **L-1/L-2:** 토큰 분할 보정, 의존성 명세/환경 재현 문서.
5. 자동 관련성 점수, PubMed/arXiv, PDF, 자동화 기능은 현재 계획의 우선순위에 따라 별도 단계로 진행.

## 공식 문서 대조

- OpenAlex 검색 문서: [`search.title_abstract_keywords`가 Works 제목·초록·키워드 검색에 쓰이며 페이지 조회는 10,000건까지](https://help.openalex.org/api/searching/), [페이지 방식과 cursor 페이지 방식의 한도](https://help.openalex.org/api/paging/).
- Ollama 공식 API: [JSON Schema 기반 구조 출력](https://github.com/ollama/ollama/blob/main/docs/api.md), [동시 요청·메모리 관련 FAQ](https://github.com/ollama/ollama/blob/main/docs/faq.mdx).
- Streamlit 공식 문서: [`st.link_button`은 URL을 새 탭에서 엶](https://docs.streamlit.io/develop/api-reference/widgets/st.link_button), [`unsafe_allow_html` 설명과 신뢰되지 않는 HTML 위험 안내](https://docs.streamlit.io/develop/api-reference/text/st.markdown).

## 테스트 명령

```bash
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -v
.venv/bin/python -m compileall -q src tests run_openalex_search.py run_summarizer.py run_dashboard.py
```

## Phase 2.0 안정화 결과 (2026-12-07)

### 변경 및 상태

| 기준 지적 | Phase 2 결과 | 상태 |
|---|---|---|
| M-1 AI 내용의 의미상 오류 | 대시보드·Markdown·JSONL에 AI 초안/검토 상태를 표시하고 `unreviewed`, `reviewed`, `revision_required`를 저장. 각 필드 옆에 문자열 인용과 위치를 표시하고 의미 검토가 별개임을 안내. 기존 분석은 마이그레이션 후 `unreviewed` | 위험 완화. 의미적 정확성 자동 판정/골드셋은 미구현 |
| M-2 CSV/DB 불일치 | SQLite를 기준 저장소로 변경. CLI/대시보드는 DB 커밋 후 CSV 생성. 검색 상태와 export 상태 분리, 실패 상태 보존 및 CLI/대시보드 재생성 명령/화면 추가. 요약 CLI 기본 입력도 SQLite로 변경(`--input`은 명시적 CSV 가져오기) | 해결, 회귀 테스트 통과 |
| M-3 분석 결과 N+1·목록 제한 | 분석 결과 일괄 API, 25편 페이지 이동, 전체 카운트, 선택 논문에 한해 보고서용 분석 로드 | 해결, 모의 UI/SQL 호출 테스트 통과 |
| L-1 토큰 분할·문맥 여유 | 시스템 프롬프트와 JSON Schema 추정 크기를 컨텍스트 예산에 포함. Ollama의 실제 `prompt_eval_count`와 추정 요청 크기 비율로 현재 문서의 이후 chunk 및 Reduce 예산을 보수적으로 보정 | 일부 해결. 토크나이저 기반 추정 아니며 보정값은 다음 실행/다른 논문에 영속되지 않음 |
| L-2 재현 가능한 설치 | `.venv`의 현재 직접 런타임 의존성 버전을 pin한 `requirements.txt`와 README 설치 절차 추가 | 해결 |
| L-3 외부 링크/문서 출력 | 외부 논문 URL은 http/https와 hostname 검증 뒤 열고 도메인 노출. 논문 제목·초록·근거는 일반 텍스트 UI로 렌더링하며 보고서 Markdown에서는 HTML escape 유지 | 해결 |

### 스키마 백업 및 기존 데이터 마이그레이션

기존 `data/papers.db` 수정 전 SQLite 온라인 백업 API로 `data/backups/papers_before_phase_2_0_20261207_105759.db`를 생성했고 무결성 검사를 통과했습니다. 추가로 검색별 메타데이터 스냅샷 열을 넣기 전 `data/backups/papers_before_search_snapshot_20261207_111624.db`를 별도 생성하고 확인했습니다. 변경은 `search_runs`의 CSV 산출물 상태/경로/오류 열 3개, `paper_analyses.review_status`, `search_results.paper_json`을 추가하는 방식입니다. 과거 검색 결과의 새 스냅샷은 그 시점에 저장된 논문 메타데이터로 채웠습니다. 기존 행 삭제나 테이블 재작성은 하지 않았습니다. 마이그레이션 후에도 papers 30, search_runs 1, search_results 30, paper_analyses 1행을 확인했고, 기존 완료 분석 상태는 `unreviewed`, 과거 검색 스냅샷 30개 채움 완료, DB 무결성 `ok`였습니다.

### 실제 통합 시험

- `ollama list` 실제 결과: `qwen3:8b`, `qwen3:14b`, `qwen3.5:9b`, `gemma4:12b`, `gpt-oss:20b` 설치 확인. `qwen3.8:27b`는 목록에 없었습니다.
- OpenAlex 실제 검색: `survival analysis`, `case-control studies`, 2015-01-01부터 점검 당일까지, 결과 상한 10. API에서 10편을 받았고 모두 초록을 보유했습니다. 검색 상태와 DB 기반 CSV export 상태 모두 `completed`였습니다.
- 임시 SQLite/CSV만 사용해 사용자 검색 데이터는 덮어쓰지 않았습니다. 최신 코드에서 설치된 `qwen3:8b`로 서로 다른 실제 검색 결과 3편을 순차 분석했습니다. 각 상태 `completed`, 범위 `abstract`, 논문별 처리 시간 17.71초, 14.48초, 16.16초(합계 48.35초)였습니다.
- 대시보드 저장소 조회에서 논문 10편과 완료 분석 3편을 확인했고 SQLite 무결성은 `ok`였습니다. 실제 Streamlit 브라우저 세션에서 외부 API 결과를 렌더링하는 시험은 하지 않았습니다. 화면 기능은 별도의 AppTest로 검증했습니다.
- 실제 모델 출력의 의미적 정확도는 전문가 대조를 수행하지 않았습니다. 이 smoke test는 연결·저장·분석 완료·조회 흐름만 검증합니다.

### 모의 테스트 및 성능 비교

- 업데이트 후 자동 테스트 **41개 통과**, compileall 통과, `git diff --check` 통과. 테스트는 API 오류/CSV 실패 재시도, 검색별 메타데이터 스냅샷 보존, 리뷰 상태 마이그레이션, URL scheme, 토큰 보정, 페이지 결과 일괄 조회를 포함합니다.
- 모의 테스트는 서비스·UI·실패 복구를 재현하며 실제 API/모델 측정치와 섞어 해석하지 않습니다.
- SQL/시간 비교는 임시 DB 35편 분석 fixture에서 100회 반복 측정했습니다. 기존 개별 조회는 회당 70 SELECT(분석 테이블 존재 확인+결과 조회를 논문마다 수행), 일괄 조회는 회당 2 SELECT였습니다. 반복 총 SELECT는 7,000 대 200, fixture 전체 처리시간은 각각 0.026153초 대 0.008559초였습니다. 이 값은 작은 합성 fixture의 측정값이며 대시보드 전체 응답 시간이나 사용자 환경 성능으로 일반화하지 않습니다.

### 남은 점

1. 인용 위치/문자열 검사는 의미상 함의 검증이 아닙니다. 초안 배지와 사람 검토 상태는 위험을 낮추지만, 통계적 주장 정확도 평가를 대신하지 않습니다.
2. 토큰 보정은 같은 논문 처리 중 이후 chunk/Reduce 입력에 적용됩니다. 모델별 토크나이저나 다음 실행에 걸친 학습은 하지 않습니다. 실제 smoke test의 각 요청별 보정 비율은 따로 저장하지 않았습니다.
3. 실제 통합 시험은 3편·단일 `qwen3:8b`·단일 Ollama 서버 세션입니다. 부하, 다양한 모델, 장시간/실패 중 재시작 검증은 하지 않았습니다.
4. 전체 Streamlit 서버를 실제 브라우저에서 실행하지 않았습니다. DB에 대한 실제 dashboard 조회 API와 모의 AppTest를 각각 확인했습니다.
5. PubMed/arXiv, PDF 수집/추출, 자동 관련성 점수, 일정 실행은 계속 계획 범위 밖이며 구현하지 않았습니다.

## Phase 2.1 다중 학술 출처 검색 엔진 (2026-12-07)

### 구현 및 영향 범위

- 공통 `SearchRequest` / `SourceBatch` / `SourceAdapter` 계약을 추가했습니다. OpenAlex 기존 클라이언트와 신규 PubMed E-utilities, arXiv Atom 어댑터를 통합했습니다.
- 새 `run_multi_search.py`와 Streamlit 검색 흐름에서 출처를 고르고 검색할 수 있습니다. 출처별 실패를 격리하고 검색 이력에 키워드별 상태·오류·API 호출·재시도·경과 시간·가중치 정보를 기록합니다.
- 출처/키워드의 가중 교차 통합, 키워드별 검색량 설정, 기본 24시간 검색 캐시를 추가했습니다. 캐시 적중 시 API 호출 수는 0으로 기록됩니다. 공개 API 오류 재시도는 어댑터별 정책을 따릅니다.
- DOI/PMID/arXiv ID/정규화 제목을 식별에 사용합니다. 같은 DOI는 출처가 달라도 통합하고 출처별 응답 메타데이터를 별도 보존합니다. 제목만으로 preprint와 출판판을 합치지 않으며, arXiv가 반환한 DOI로 논문 관계를 연결합니다.
- 관련성 시스템은 lexical 1차 선별 후 설정한 상위 후보를 Ollama에서 차례로 평가합니다. Ollama embedding은 선택 사항입니다. 5개 항목별 점수·상태·설명·일치 인용, 여러 논문 유형, 평가 모델/입력 해시를 저장합니다. 최신성은 출판일과 설정 가능한 반감기로 계산합니다. 기준 가중치를 바꾸면 기존 필드 점수를 다시 합산합니다.
- 대시보드와 CLI에서 검색 후 자동 평가를 `search.relevance.auto_evaluate_after_search`로 선택할 수 있으며 기본값은 `false`입니다. 수동 대시보드 평가도 가능합니다.
- AI 관련성 점수는 사용자가 선택한 검색 주제와의 적합도이지 논문의 학술적 우수성 점수가 아닙니다. 입력 초록에 근거가 없으면 점수를 저장하지 않으며, `topic_relevance`가 확인되지 않으면 종합 점수를 발급하지 않습니다. 초록이 비어 있으면 Ollama를 호출하지 않습니다. 대시보드 상세에는 기준별 점수/확인 불가, 근거 coverage, 근거, 유형을 표시합니다.
- 사용자의 관련/비관련 판정을 SQLite에 저장하고 Precision@K, Recall@K, nDCG@K를 계산하는 화면을 추가했습니다. 사용자가 충분한 판정 라벨을 입력해야 실제 검색품질 지표가 의미를 갖습니다.

### 데이터베이스 변경

추가 전 백업 파일 `data/backups/papers_before_phase_2_1_20261207_160224.db`를 확인하고 SQLite 온라인 백업을 생성했습니다. 변경은 새 테이블을 추가하는 방식이며 기존 행/분석 데이터를 지우거나 테이블을 재작성하지 않았습니다.

- `paper_sources`, `search_source_runs`, `paper_relationships`
- `source_search_cache`, `relevance_assessment_runs`, `relevance_assessment_items`
- `paper_type_classifications`, `user_relevance_labels`

기존 `papers.source`와 `paper_identifiers`를 이용해 `paper_sources`를 채웠습니다. 실제 프로젝트 DB는 기존 논문 30편, 검색 이력 1건을 보존했고, SQLite `integrity_check`는 `ok`입니다.

### 테스트 결과

- 모의 단위/회귀 테스트 **51개 통과**, `compileall` 및 `git diff --check` 통과.
- 테스트에서 출처별 XML/Atom 파싱, arXiv ID 버전 정규화, 출처 중복 메타데이터 보존, preprint 관계, 부분 API 실패, 가중 순서의 config 순서 독립성, 검색 캐시 적중, missing abstract 호출 건너뛰기, 인용 검증/미확인 상태, 가중치 재계산 및 사용자 라벨 지표를 확인했습니다.
- 실제 API: 각 출처에 2편을 요청했고 OpenAlex 2편, PubMed 2편, arXiv 2편 응답을 받았습니다. 통합 smoke test에서 원천 결과 6편 중 중복 통합 후 5편을 임시 DB에 저장했습니다. OpenAlex 1회, PubMed 2회, arXiv 1회, 합계 4 API 호출, 재시도 0회였고 DB 무결성은 `ok`였습니다.
- 실제 Ollama: 공개 arXiv 논문 “OPSurv: Orthogonal Polynomials Quadrature Algorithm for Survival Analysis” 초록을 `qwen3:8b`로 평가했습니다. 1회 호출 50.97초. 통계 방법론 1.0, 이론적 기여 0.8의 인용 근거를 반환했고, 주제 관련성과 재현 가능성은 확인 불가로 남겼습니다. 출판일 메타데이터 기반 최신성 점수는 약 0.518, 근거 coverage는 60%였습니다. 핵심 주제 관련성이 확인되지 않아 종합 점수는 `null`이었습니다. 이는 동작 시험 1건이며 의미 정확성의 골드 기준 검증은 아닙니다.
- API 장애/복구와 캐시 적중, 키워드 순서 편향은 모의 테스트로 확인했습니다. API 장애를 실제로 유발하지 않았고, 사용자 라벨이 없어 실제 P@K·Recall@K·nDCG@K는 아직 계산하지 않았습니다. Embedding 모델 경로의 실제 호출과 메모리 영향도 미측정입니다.

### 미해결 사항 및 공식 문서

1. **Medium — 관련성 품질 지표 데이터 부족:** 사용자 판정 라벨이 충분하지 않아 실제 검색품질 지표를 계산할 수 없습니다. 주제별 라벨 데이터가 쌓이면 별도 평가 세트로 측정해야 합니다.
2. **Medium — 의미상 근거 검증:** 인용 문자열 검사는 인용 존재를 확인하지만 논리적 함의를 보장하지 않습니다. 실제 AI 시험 한 건만으로 평가 정확도를 주장할 수 없습니다.
3. **Low — embedding 경로:** 선택 설정과 실패 시 lexical fallback은 구현했지만 실제 embedding 모델/메모리 영향은 측정하지 않았습니다.
4. **Low — 검색 캐시 신선도:** 기본 TTL은 24시간이며 수동 캐시 무효화 화면은 없습니다. 검색어·기간·한도별 캐시는 별도 키를 사용합니다.
5. **Low — 출처별 coverage:** 가중치는 결과 순서를 통제하는 편향 완화 방법이며 서비스 간 검색점수의 직접 비교나 학술 분야별 coverage 차이를 제거하지 않습니다.

- NCBI [E-utilities 소개](https://www.ncbi.nlm.nih.gov/books/NBK25497/) 및 [공통 URL/요청 파라미터 안내](https://www.ncbi.nlm.nih.gov/books/NBK25499/).
- arXiv [API User's Manual](https://info.arxiv.org/help/api/user-manual.html).

## Phase 2.3 통계학 논문 분석 품질 평가 (2026-12-07)

### 구현

- `analysis_gold_sets`에 논문·분석 범위·골드 JSON·검토자·출처 근거·버전·분할(`development`/`evaluation`)·사람 확인 여부를 보존합니다. 평가에서는 `evaluation` 중 검증 체크된 골드만 사용합니다. AI 분석을 골드로 자동 복사하지 않습니다.
- 기존 모델 벤치마크 JSONL을 DOI/제목으로 SQLite 논문과 연결하고, 동일 논문·범위의 모델 결과를 대조합니다. 공통 논문만을 사용해 모델 거시 평균을 계산합니다.
- 각 평가에는 필드별/전체 Precision·Recall·F1, 수치 추출 비교, 골드 확인 범위의 lexical 환각률 proxy, JSON 필수 키 유효성, 원문 제공 시 인용 문자열 일치, 처리 시간·토큰 속도·모델 메모리를 기록합니다.
- 인용 문자열 일치와 주장의 의미적 근거 평가는 서로 다른 값으로 처리합니다. 사람 판정 및 선택형 오류 유형은 별도 저장하며 자동 지표와 합치지 않습니다.
- 모델 태그/digest, 입력 hash, 프롬프트·파서 버전, 생성 설정, 평가기 버전을 기록합니다. 과거 데이터가 보존하지 않은 값은 미상으로 둡니다. CSV와 Markdown에는 논문별 결과와 공통 논문 기준 모델 평균을 내보냅니다.
- 대시보드에서 직접 골드 JSON 입력/수정 및 검증 표시, 품질 평가 실행, 모델/필드별 결과 확인, 사람 의미 판정과 오류 유형 저장을 지원합니다.
- 기존 DB에서 품질 스키마를 처음 만들기 전에 SQLite 온라인 백업을 만들고 무결성을 검사합니다. 정답 수정 이전 버전은 snapshot으로 유지합니다.

### 테스트 및 결과 해석

- 기존 벤치마크의 네 오류 사례를 자동 비교 회귀 테스트로 추가했습니다: 희귀 질환 조건을 모형 가정으로 분류, OR/HR/율비를 평가 지표로 분류, 연구 설계 조건을 모형 가정으로 분류, `undergraduate-level`을 `graduate-level`로 변경.
- 기능 테스트는 골드 분할/검증 gate, 미확인 정답 제외, 동의어 정규화, 대응 모델 저장, 실패 출력 JSON 무효 처리, 사람 평가 분리, 인용 문자열 일치와 부정확한 주장의 분리를 확인합니다.
- 전체 회귀 테스트 **68개 통과**, Python `compileall`, `git diff --check`, YAML 설정 로딩이 통과했습니다. 통합 테스트는 임시 SQLite를 사용했습니다.
- 이번 저장소에는 사람이 검증한 평가 골드가 아직 없습니다. 따라서 실제 모델의 P/R/F1, 환각률, 의미적 정확도나 모델 우열을 새로 보고하지 않았습니다. 합성 회귀 예시는 코드 동작 시험에만 사용합니다.

### 개선 권고 및 한계

- **Medium — 골드셋 규모/일관성:** 정확한 성능 비교에는 통계학자가 정답을 원문 페이지에 연결하고 이중 검토한 다수의 평가 논문이 필요합니다. 평가용 논문은 프롬프트 수정에 사용하지 말고 `evaluation` 분할로 동결하세요.
- **Medium — 의미 평가:** 문자열·동의어 기반 점수는 의미가 같은 표현과 개념 오분류를 완전히 판단하지 못합니다. `Cox PH`와 `Cox proportional hazards model`처럼 확인된 별칭만 설정하고, 최종 근거 판정은 사람 검토로 누적하세요.
- **Medium — 과거 성능 기록:** 이전 JSONL에는 모델 digest, 전체 설정 또는 parser version이 없는 경우가 있습니다. 구현 이후 생성한 벤치마크부터 비교 가능성이 개선됩니다. 누락된 과거 설정을 소급 추정하지 않습니다.
- **모델·파이프라인 개선 방향(기존 오류 사례 기반):** ① 연구 설계/표본 특성과 통계 모형 가정을 별도 추출 단계로 분리하고, 가정 주장에는 원문상 가정 표현을 요구합니다. ② OR, HR, rate ratio는 결과 효과 척도로 보존하고 C-index/Brier score 등 성능 지표와 혼동하지 않도록 유형 정의를 prompt/schema에 추가합니다. ③ 핵심 수준/집단 용어(undergraduate/graduate, case/control 등)는 원문 용어를 함께 기록하고 변환하지 않도록 합니다. ④ 희귀한 방법명이나 수치가 근거 인용에 직접 없으면 확인 불가로 낮추는 기존 guard를 유지합니다. 골드셋 평가가 쌓인 뒤 오류 유형별로 개선 효과를 측정합니다.

## Phase 2.2 PDF 원문 수집 및 분석 (2026-12-07)

### 구현 범위와 데이터 보호

- 기존 `documents.py`의 Map-Reduce 구조와 `summarizer.py`를 재사용해 PDF 페이지/섹션 기반 원문 분석을 연결했습니다. 초록과 원문은 scope, 입력 hash, 프롬프트 버전을 구분해 캐시합니다.
- 공개 PDF 내려받기, 직접 업로드, SHA-256 중복 재사용, PyMuPDF 페이지/블록/좌표 파싱과 섹션 경계, 추출 경고, PDF 상태 저장소 및 Streamlit 페이지 뷰어를 추가했습니다. OpenAlex는 명시적인 OA 표기가 있는 후보만 사용합니다.
- 프로젝트 SQLite에는 `paper_documents`를 추가하는 방식으로 스키마를 확장했고 기존 DB를 바꾸기 전에 온라인 백업 `data/backups/papers_before_phase_2_2_20261207.db`를 생성했습니다. 실제 공개 논문 AI 통합 시험은 별도 임시 DB에서 수행했습니다. 내려받은 공개 PDF는 `data/pdf/`에 hash 이름으로 보존됩니다.
- URL 스킴/도메인/DNS 응답/포트, 각 리다이렉션, 응답 크기, timeout, PDF MIME 및 signature를 확인합니다. 외부 요청은 환경변수 proxy를 사용하지 않도록 했고 localhost 및 사설 주소를 차단합니다.

### 실제 통합 검증

arXiv에서 생존분석 논문 5편을 실제 검색해 PDF 다운로드, 파싱, `qwen3:8b` 순차 원문 분석을 완료했습니다. 다운로드 5/5, 파싱 5/5, 분석 완료 5/5, 분석 실패 0건이며 임시 SQLite 무결성 검사 결과는 `ok`입니다. 개별 처리 시간과 근거 페이지는 [`reports/phase2_2_pdf_validation.md`](reports/phase2_2_pdf_validation.md), 기계 판독 상세는 JSON 보고서에 있습니다.

| 논문 | arXiv | 페이지 | 처리 시간(초) |
|---|---|---:|---:|
| Deep Survival Analysis | 1608.02158 | 13 | 414.22 |
| OPSurv: Orthogonal Polynomials Quadrature Algorithm for Survival Analysis | 2402.01955 | 13 | 552.63 |
| Deep Recurrent Survival Analysis | 1809.02403 | 8 | 580.26 |
| Gaussian Processes for Survival Analysis | 1611.00817 | 13 | 886.78 |
| Proper Scoring Rules for Survival Analysis | 2305.00621 | 18 | 1220.37 |

인용 페이지/문자열 일치 여부를 확인하고, 직접 근거가 연결되지 않는 숫자·수식·주요 방법명 관련 12개 필드를 `확인 불가`로 낮췄습니다. 이 검사는 논리적 의미가 맞는지 판정하지 않습니다. 모델 의미 정확도에 대한 전문가 검토는 미실시이며, 보고서에 AI 초안으로 표시했습니다. 첫 논문의 근거가 “Deep survival analysis”라는 일반 표현뿐인 `Weibull` 모형 주장은 자동 근거 규칙에 의해 제거됐습니다.

### 테스트와 남은 위험

- 단위/회귀 테스트 61개, `compileall`, `git diff --check`, 프로젝트 DB 무결성 검사를 통과했습니다. PDF 다운로드 시험 중 OpenAlex 실제 파일 링크는 사용하지 않았고, OpenAlex OA 후보 판정과 보안 처리는 모의/단위 테스트로 확인했습니다.
- **Medium — 의미 정확도:** 실제 분석 5편은 동작 검증이지 학술 내용의 정답률 평가가 아닙니다. 원문 페이지에서 근거를 직접 확인해야 합니다.
- **Medium — PDF 구조 인식:** 수식/표/그림 탐지는 휴리스틱이고 OCR은 구현하지 않았습니다. 스캔본, 복잡한 수식 또는 표는 누락·깨짐이 가능하며 파서 경고로 표시합니다. 선택형 Docling은 이 환경에서 별도 설치·실행하지 않았습니다.
- **Low — URL DNS 재결합:** DNS 결과를 검사하지만 HTTP 연결이 검사한 IP에 고정(pin)되지 않아 DNS rebinding 방어를 완전히 검증하지 못했습니다. 보안 침투 테스트도 수행하지 않았습니다.
- **Low — 원문 출처 coverage:** 실제 5편은 arXiv에서 받았습니다. Europe PMC의 OA subset 및 REST 기능을 검토했지만 전용 XML 어댑터는 구현하지 않았고, OpenAlex 실제 PDF 다운로드는 검증하지 않았습니다. [Europe PMC REST 문서](https://dev.europepmc.org/RestfulWebService), [Open Access 다운로드 안내](https://dev.europepmc.org/downloads/openaccess).

