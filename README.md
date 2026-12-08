# StatResearch AI

통계학 연구와 학습을 위한 개인용 AI 논문 리서치 프로그램입니다. 현재 구현 현황과 실행 방법은 아래 안내를 참고하세요.

## 현재 상태

OpenAlex·PubMed·arXiv 다중 출처 검색, SQLite 출처별 메타데이터 보존, Ollama 기반 주제 관련성 평가, 초록 및 공개 PDF 원문 분석, Streamlit 대시보드가 구현되어 있습니다. 논문 검색·관련성 평가·AI 분석·모델 벤치마크는 SQLite 영속 작업 큐의 단일 worker가 순차 처리하며, 진행률·취소 요청·실패 항목 재시도와 재시작 복구를 지원합니다. 시스템 상태와 실행 로그는 작업 관리 메뉴에서 확인할 수 있습니다. 정기 자동화는 아직 구현되지 않았습니다. 기존 `test_local_ai.py`는 Ollama 연결 실험용 예제입니다. Phase 2.5.1의 검증 결과는 [PHASE_2_5_1_REPORT.md](PHASE_2_5_1_REPORT.md), Phase 2.5.2의 실제 분석 속도·제한은 [PHASE_2_5_2_REPORT.md](PHASE_2_5_2_REPORT.md)와 [PERFORMANCE_PROFILE.md](PERFORMANCE_PROFILE.md)에 있습니다. 릴리스 한계는 [RELEASE_READINESS.md](RELEASE_READINESS.md)를 참고하세요.

모델 평가 메뉴에서 설치 Ollama 모델의 벤치마크, 필드별 원문 근거를 포함한 골드셋 버전 작성, 모델별 대응 비교와 CSV/Markdown 결과를 사용할 수 있습니다. AI 답안은 검토 전 후보로 분리됩니다. 공식 점수를 만들려면 사람이 원문과 대조해 `evaluation` 골드를 확인해야 합니다. 검증된 골드셋이 없으면 점수는 생성되지 않습니다.

## 환경

- macOS
- Python 프로젝트 가상환경: `.venv` (현재 Python 3.13.9)
- Ollama 로컬 설치 및 `qwen3:8b`, `qwen3:14b` 모델

기존 `.venv`를 유지합니다. 프로젝트 명령은 다음처럼 가상환경 Python을 사용합니다.

```bash
.venv/bin/python --version
```

새 환경에는 고정한 런타임 패키지를 설치할 수 있습니다. 현재 `.venv`를 재생성하지 말고 유지한 채 설치합니다.

```bash
.venv/bin/python -m pip install -r requirements.txt
```

## 폴더 구조

```text
.
├── AGENTS.md
├── PLANS.md
├── README.md
├── config.yaml                # 검색·모델·PDF 설정
├── data/                      # 로컬 DB 및 논문 파일
│   └── pdf/
├── reports/                   # 생성 보고서
├── run_openalex_search.py     # OpenAlex 단일 출처 검색
├── run_multi_search.py        # 설정된 다중 출처 검색
├── run_summarizer.py          # Ollama 초록 분석 실행
├── src/stat_research_ai/      # 애플리케이션 패키지
│   ├── analysis/              # 로컬 AI 분석
│   ├── pdf/                   # 공개 PDF 처리
│   ├── dashboard/             # Streamlit 화면과 보고서 내보내기
│   ├── sources/               # 논문 검색 출처 어댑터
│   └── storage/               # SQLite 논문·검색·상태 저장소
└── tests/                     # 테스트 코드
```

## 개발 원칙

- 분석은 로컬 Ollama를 사용하며, Ollama API는 로컬에서만 접근합니다.
- 모델, 관심 분야, 검색 키워드와 기간은 설정으로 조정할 수 있도록 설계합니다.
- 초록 기반 분석과 원문 기반 분석을 구분합니다.
- 논문에 없는 내용은 만들지 않고 확인할 수 없는 정보는 `확인 불가`로 표시합니다.
- 공개 접근이 가능한 PDF만 수집하며 접근 제한을 우회하지 않습니다.
- API 키와 인증 정보는 환경변수로 관리합니다.

## OpenAlex 검색 실행

검색어, 출판일 범위, 최대 결과 수와 CSV 경로는 프로젝트 루트의 [`config.yaml`](config.yaml)에서 수정합니다. 기본 설정은 관심 분야별 키워드 10개, 2025-12-06부터 2026-12-06까지, 최대 30편입니다. 결과는 `reports/openalex_results.csv`에 저장됩니다. 검색은 OpenAlex Works의 제목·초록·키워드 검색과 출판일·문헌 유형 필터를 사용하며, `article` 및 `preprint` 형식만 포함합니다. 여러 키워드 결과는 순서대로 교차 병합한 뒤 DOI와 제목 기준으로 중복 제거합니다.

```bash
.venv/bin/python run_openalex_search.py
```

다른 설정 파일이나 출력 경로를 지정할 수도 있습니다.

```bash
.venv/bin/python run_openalex_search.py --config config.yaml --output reports/my_search.csv
```

기본적인 소량 검색에는 API 키가 필요하지 않습니다. 선택적으로 무료 API 키를 사용할 경우 `OPENALEX_API_KEY` 환경변수에 설정합니다. 키는 설정 파일이나 코드에 기록하지 않습니다.

검색 결과는 `database.path`(기본 `data/papers.db`)에 먼저 저장하며 SQLite가 기준 저장소입니다. 검색 상태와 CSV 내보내기 상태는 따로 기록하며 각 검색 결과 행에 당시 메타데이터 스냅샷을 보관합니다. CSV 생성에 실패하면 검색 결과를 보존하고, 다음 명령으로 DB에서 다시 내보낼 수 있습니다.

```bash
.venv/bin/python run_openalex_search.py --export-search-run SEARCH_RUN_ID --output reports/openalex_results.csv
```

`ResearchDatabase`는 DOI, PMID, arXiv ID, 정규화 제목을 사용해 논문을 식별합니다. arXiv preprint와 출판판은 제목만으로 병합하지 않고, arXiv가 제공한 출판 DOI를 근거로 관계 후보를 연결합니다. 출처별 메타데이터는 `paper_sources`에 따로 남깁니다. 기존 논문은 보유한 기본 출처 정보를 마이그레이션으로 채웁니다.

SQLite에는 논문 메타데이터, 검색 이력, 검색별 논문 결과, 모델별 관련성 점수와 설명, 요약 분석 결과, 즐겨찾기 및 읽음 상태가 저장됩니다. 관련성 점수는 `0.0`부터 `1.0`까지입니다. 논문 상태를 코드에서 관리하려면 다음 API를 사용할 수 있습니다.

```python
from stat_research_ai.storage import ResearchDatabase

with ResearchDatabase("data/papers.db") as db:
    paper_id = db.upsert_paper({"doi": "10.1234/example", "title": "Example paper"})
    db.set_favorite(paper_id, True)
    db.set_read(paper_id, True)
    db.set_relevance({"doi": "10.1234/example", "title": "Example paper"}, 0.82, "qwen3:8b")
```

기존 `paper_analyses` 캐시는 그대로 유지하며, 예전 DB를 열면 기존 논문 JSON을 새 논문 테이블로 이관합니다. 같은 논문·입력·모델·분석 설정의 결과는 기존 캐시 키로 중복 저장을 방지합니다.

대시보드에는 분석을 **AI 생성 초안**으로 표시합니다. 검토 상태는 `미검토`, `검토 완료`, `수정 필요`로 저장합니다. 각 필드에서 원문 인용과 페이지·섹션을 확인할 수 있습니다. 인용 문자열이 입력 텍스트와 일치하는지 확인하는 절차와 인용이 주장 의미를 뒷받침하는지 판단하는 절차는 다릅니다. 의미상 정확성은 원문과 대조해 직접 확인해야 합니다. 기존 분석은 추가된 검토 상태 열에서 `미검토`로 표시됩니다.

## 다중 출처 검색 및 관련성 평가

`config.yaml`의 `search.enabled_sources`, `source_weights`, `keyword_weights`, `keyword_limits`, `per_keyword_limit`, `cache_ttl_hours`를 조정하고 다음 명령으로 검색합니다. 오류가 난 출처·검색어 조합은 이력에 남기며 나머지 조합은 계속 수행합니다. 출처·키워드 가중치를 사용해 결과를 교차 배치하므로 설정의 키워드 나열 순서만으로 결과가 편향되지 않습니다.

```bash
.venv/bin/python run_multi_search.py
```

PubMed는 NCBI E-utilities를 사용하며 선택적으로 `NCBI_API_KEY`, `NCBI_EMAIL` 환경변수를 읽습니다. arXiv는 공식 Atom API를 사용하고 반복 요청 사이에 기본 3초 간격을 둡니다. 출처별 API 호출 수·재시도 수·검색 시간·캐시 적중 여부를 검색 이력에 저장합니다. 검색 캐시는 기본 24시간 유효하며 설정에서 바꿀 수 있습니다.

검색 후 대시보드의 **검색 결과 관련성 평가**에서 로컬 모델로 2차 평가를 실행할 수 있습니다. 키워드 선별 이후 설정된 후보 수만큼 순차 평가하며, embedding 모델은 선택 사항이고 기본 비활성화입니다. `search.relevance.auto_evaluate_after_search: true`로 설정하면 대시보드와 CLI가 검색 직후 자동 평가를 수행합니다. 기본값은 `false`이며 수동 대시보드 실행을 사용할 수 있습니다. 평가 기준은 주제 관련성, 통계 방법론 관련성, 이론적 기여, 최신성, 재현 가능성입니다. 최신성은 출판일과 `recency_half_life_days`로 계산하고, AI 기준은 제공된 초록에서 일치하는 인용 근거를 찾지 못하면 확인 불가로 남깁니다. 점수는 선택한 주제와의 관련성이며 논문의 절대적 학술 품질을 뜻하지 않습니다. 가중치 변경은 저장된 항목별 점수로 재계산하므로 Ollama를 다시 호출하지 않습니다.

논문 상세에서 사용자의 주제별 관련/비관련 판단을 저장할 수 있습니다. 이 라벨을 기준으로 P@K, Recall@K, nDCG@K를 대시보드에서 확인합니다. 라벨 수가 적으면 지표 해석은 제한됩니다.

공식 API 문서: [NCBI E-utilities 안내](https://www.ncbi.nlm.nih.gov/books/NBK25497/), [arXiv API 사용자 안내](https://info.arxiv.org/help/api/user-manual.html).

## Ollama 초록 분석

`config.yaml`에서 지원 모델 6종, 관련성·일반 요약·심층 분석 역할별 모델, Ollama 생성 옵션, chunk 크기와 겹침, 타임아웃을 관리합니다. 검색 주제 관련성 평가는 위의 별도 흐름에서 실행합니다. 분석 결과는 연구 목적, 통계 모형, 가정, 추정 방법, 원문에 기재된 주요 수식, 평가 지표, 결과, 한계 및 후속 연구 가능성을 JSON으로 구조화합니다. 각 비어 있지 않은 필드에 직접 연결되는 근거를 요구하고, 원문에서 인용을 검증할 수 없으면 해당 필드를 `확인 불가`로 낮춥니다. 근거에는 페이지·섹션 정보를 기록합니다. 이 절차는 모델의 의미상 오류를 완전히 막는 보증은 아니며, 인용과 주장을 연구자가 확인해야 합니다.

```bash
.venv/bin/python run_summarizer.py
```

기본 입력은 SQLite(`data/papers.db`)이며 완료 분석은 같은 DB에 저장하고 JSONL은 내보내기 파일로 생성합니다. `--input reports/openalex_results.csv`를 지정할 때만 CSV를 직접 입력으로 사용합니다. `--role general_summary|deep_analysis`로 요약 역할을 선택할 수 있습니다. `relevance`는 이 CLI 역할이 아니며 다중 출처 검색 뒤 대시보드의 관련성 평가 흐름에서 실행됩니다. 원문 텍스트·섹션·페이지가 입력에 있으면 섹션 경계를 활용하고, 긴 섹션은 설정된 토큰 추정 크기로 겹치게 나눈 뒤 Map-Reduce 방식으로 요약합니다. Ollama의 실제 `prompt_eval_count`와 추정 요청 크기를 비교해 같은 문서의 이후 chunk 분할과 Reduce 묶음 크기를 보수적으로 보정합니다. 실제 입력·출력 토큰 수와 생성 속도는 Ollama 응답값으로 집계합니다.

`config.yaml`의 `summarizer.analysis_mode`와 대시보드의 분석 모드 메뉴에서 `quick`, `standard`, `deep`을 선택할 수 있습니다. Quick은 초록만 분석합니다. Standard는 초록·방법·결과·결론과 식별 가능한 이론·시뮬레이션·실증 구간을 우선 분석하고 생략 또는 PDF에서 구분하지 못한 섹션을 결과에 표시합니다. Deep은 전체 본문 Map-Reduce를 사용합니다. 모드는 캐시 키에 포함되어 서로 다른 분석 결과를 혼동하지 않습니다. 작업 관리에서는 현재 섹션, chunk 단계, 경과 시간 및 처리 속도에서 계산한 예상 잔여 시간을 볼 수 있고, 취소 요청은 다음 Ollama 호출 전 안전 경계에서 반영합니다.

같은 모델·프롬프트·파서 버전·모드·본문 chunk의 정상 결과는 SQLite chunk cache에서 재사용하며, 실패한 chunk만 다시 처리합니다. 캐시가 켜져 있어도 처음 실행한 결과를 Gold 평가나 정확도 보증으로 취급하지 않습니다. 분석 중 Ollama의 생성 시간 보고가 실제 요청 경과 시간과 맞지 않으면 토큰/초를 표시하지 않습니다. 속도·메모리 실측과 재현 명령은 [PERFORMANCE_PROFILE.md](PERFORMANCE_PROFILE.md)에 있습니다. Quick/Standard/Deep은 분석 범위와 처리량을 다르게 선택하는 모드이며, 의미상 정확도는 별도의 검증 골드가 있어야 평가할 수 있습니다.

동일 논문을 설치된 모델별로 순서대로 비교하려면 다음과 같이 실행합니다. `--paper-index`는 SQLite 기본 목록(또는 `--input`으로 지정한 CSV)의 1부터 시작하는 행 번호입니다. `--models`는 선택 사항이며, 생략하면 `benchmark_models` 전체를 사용합니다.

```bash
.venv/bin/python run_summarizer.py --benchmark --paper-index 1 --models qwen3:8b,qwen3:14b
```

벤치마크는 모델을 자동 다운로드하지 않습니다. 설치되지 않은 모델은 `not_installed`, 메모리 여유분을 고려해 실행하기 어려운 모델은 `insufficient_memory`로 기록하고 다음 모델을 검토합니다. 실행 결과는 `reports/model_benchmark.jsonl`에 저장되며 처리 시간, 입력·출력 토큰, 초당 생성 토큰, Ollama가 보고한 모델 메모리, 요약 JSON 및 검증된 근거를 포함합니다. 메모리 필드는 Ollama가 제공하는 모델 전체 크기와 가속기 메모리 값이며 macOS 전체 프로세스 메모리 측정값은 아닙니다. 한 번에 한 모델만 로드하고 다음 모델 전에 언로드를 확인합니다.

실제 모델 비교 결과와 품질 검토 기록은 [reports/model_benchmark_summary.md](reports/model_benchmark_summary.md)에 있습니다.

같은 DOI(없으면 정규화 제목)·입력 텍스트·모델·프롬프트·생성 설정으로 완료된 분석은 SQLite 캐시에서 건너뜁니다. 실패 및 중단된 분석은 다음 실행 때 다시 시도하고, 한 논문 오류가 나도 나머지 행은 계속 처리합니다. 초록이 없는 논문은 Ollama에 보내지 않고 모든 분석 필드를 `확인 불가`로 저장합니다.

Ollama 주소는 로컬 `localhost`/loopback만 허용합니다. 초록 분석과 PDF 원문 분석은 입력 해시·분석 범위·모델·프롬프트 버전을 포함한 캐시 키로 분리합니다.

## 공개 PDF 원문 수집 및 분석

`config.yaml`의 `pdf`에서 저장 경로, 최대 파일 크기, timeout, 리다이렉션 수, 페이지 제한, 파서를 정합니다. 논문 상세의 **공개 PDF 확보·파싱**은 arXiv 공식 PDF 또는 OpenAlex가 공개 원문으로 표시한 PDF만 사용합니다. 직접 받은 공개 PDF도 업로드할 수 있습니다. 유료 접근 제한은 우회하지 않습니다. HTTP(S) 스킴, 외부 DNS/IP 주소, 각 리다이렉션, 크기, 응답 형식과 `%PDF-` 시그니처를 확인하고 SHA-256으로 동일 파일을 재사용합니다.

기본 파서는 PyMuPDF이며 페이지별 텍스트, 텍스트 블록 위치, 감지된 섹션 및 표·그림·수식 후보를 SQLite에 저장합니다. 반복되는 머리글/바닥글 후보와 페이지 번호를 제거합니다. 원문 분석 chunk는 페이지 경계를 넘겨 합치지 않아 인용 위치를 해당 페이지로 좁힙니다. 수식, 표, 그림 추출은 텍스트·배치 휴리스틱으로만 식별하며 원래 수학 표기나 표 구조를 완벽히 복원한다고 보장하지 않습니다. 스캔 이미지 등 추출이 안 된 페이지와 수식 문자 손실 가능성은 경고로 표시합니다. Docling은 `pdf.parser: docling`으로 선택할 수 있지만 기본 설치에는 포함되지 않으며, Docling 결과에서 페이지별 위치 정보가 제한될 수 있습니다.

논문 상세에서 **초록** 또는 **원문** 분석을 고릅니다. 파싱된 원문이 없거나 파싱이 실패하면 초록 분석으로 선택을 바꾸면 됩니다. 원문 분석은 연구 배경·목적, 통계 모형과 가정, 추정법, 수식, 이론적 성질, 시뮬레이션, 실제 자료, 결과와 결론, 한계·후속 연구를 구조화합니다. AI 해석과 원문 인용을 별도 영역에 나란히 보여 주며 인용된 페이지를 골라 원문을 표시할 수 있습니다. 인용 문자열의 일치는 의미상 정확성을 보증하지 않으므로 원문을 직접 대조해야 합니다.

설치된 기존 가상환경에 추가 의존성을 적용할 때는 다음을 사용합니다.

```bash
.venv/bin/python -m pip install -r requirements.txt
```

Europe PMC 공식 서비스는 OA subset에 XML/PDF 파일을 제공하지만, 전체 레코드에 대한 PDF 제공 API는 아닙니다. 이번 단계는 PDF 파서만 연결했으므로 유료 콘텐츠를 탐색하지 않으며 Europe PMC XML 전용 어댑터는 별도 범위입니다. [REST 서비스 문서](https://dev.europepmc.org/RestfulWebService), [OA 다운로드 안내](https://dev.europepmc.org/downloads/openaccess).

실제 공개 논문 5편 검증은 인터넷 연결과 `config.yaml`의 로컬 Ollama 모델이 실행 중인 상태에서 다음 명령으로 다시 실행할 수 있습니다. 기존 프로젝트 DB는 건드리지 않고 임시 SQLite를 사용하며 실제 PDF는 설정된 `data/pdf` 콘텐츠 해시 저장소에 남깁니다. 결과는 `reports/phase2_2_pdf_validation.json`과 Markdown 요약에 기록됩니다. 이 시험은 원문 근거 문자열·페이지 일치와 수식·수치의 존재 여부를 검사하지만 AI 주장의 의미상 정확성을 전문가가 검증하는 품질 실험은 아닙니다.

```bash
PYTHONPATH=src .venv/bin/python scripts/validate_phase_2_2.py
```

## 통계학 논문 분석 품질 평가

왼쪽 **모델 평가** 메뉴에서 설치된 Ollama 모델을 조회한 뒤 동일 논문과 초록 또는 파싱된 원문을 선택해 순차 벤치마크할 수 있습니다. 실행 상태와 결과 JSONL은 작업 큐에 보존되고 모델별 처리 시간, 토큰, 속도, 메모리, 요약 및 근거를 확인·다운로드할 수 있습니다.

같은 메뉴의 **골드셋 관리**에서 분야별 논문 정답과 필드마다 페이지/섹션/인용 근거를 입력하고 버전 및 `development`/`evaluation` 분할을 저장합니다. AI 분석은 미검증 후보입니다. 복사한 내용도 사람이 원문을 대조하고 해당 버전에 검증 표시를 해야 공식 평가에 포함됩니다. 빈 값과 `확인 불가`는 평가 분모에서 제외되며, 사람 확인 골드가 없다면 평가는 `평가 불가`로 남습니다.

기본 `reports/model_benchmark.jsonl` 또는 입력한 JSONL을 사용하면 DOI/제목으로 SQLite 논문과 연결해 동일 논문별 모델 비교를 수행합니다. 모델 평균은 모델 간 공통 논문·분석 범위에 맞춰 계산합니다. 결과는 `reports/quality_evaluation_<run-id>.csv`와 Markdown으로 저장합니다.

자동 지표에는 필드별·전체 Precision/Recall/F1, 수치 추출 지표, JSON 필수 키 유효율, 처리 시간, 토큰/초, Ollama 모델 메모리, 원문 텍스트가 있을 때의 인용 문자열 일치율이 포함됩니다. 문자열 정규화·설정 동의어 기반 점수와 환각률은 **의미 정확도를 보증하지 않는 자동 비교 proxy**입니다. 인용 문자열이 맞아도 인용이 주장 의미를 뒷받침하지 않을 수 있습니다. 사람의 의미 평가는 별도로 저장하고 오류 유형 빈도를 집계합니다. 연구자가 확인한 동의어는 `config.yaml`의 `quality_evaluation.aliases`에 추가할 수 있습니다.

과거 벤치마크의 희귀 질환 조건 오분류, OR/HR/율비를 평가 지표로 분류, 연구 설계 조건을 모형 가정으로 분류, `undergraduate-level`을 `graduate-level`로 바꾼 번역 오류를 회귀 테스트에 포함했습니다. 이 회귀 예시는 골드셋이나 정확도 측정값이 아닙니다.

## Streamlit 리서치 대시보드

기존 `.venv`에서 다음 명령으로 대시보드를 실행합니다.

```bash
.venv/bin/python -m streamlit run run_dashboard.py
```

화면 왼쪽에서 관심 키워드, 검색 기간, 최대 논문 수, 검색 출처와 요약 모델을 선택할 수 있습니다. 검색 결과는 SQLite에 저장한 뒤 CSV로 내보냅니다. 검색 이력에서 실패한 CSV 내보내기를 다시 시도할 수 있습니다. 논문 목록은 제목·초록 검색, 출처·논문 유형·최소 관련성 점수·즐겨찾기·읽음 필터, 출판일·관련성·제목 정렬 및 25편 단위 페이지 이동을 제공합니다. 논문별 출처 메타데이터와 관련성 항목별 점수·원문 근거도 확인할 수 있습니다. 사용자의 관련/비관련 라벨로 검색 순위 지표를 계산합니다. 보고서에 포함할 현재 페이지 논문을 선택해 Markdown 또는 CSV로 내려받습니다.

검색 및 요약 데이터는 `database.path`에 지정된 동일한 SQLite DB를 사용합니다. 모델 선택은 설정된 모델 목록을 표시하며, 요약을 시작할 때 로컬 설치 여부를 확인합니다. 대시보드에서 모델을 자동 다운로드하지 않습니다.

검색·관련성 평가·AI 분석은 버튼을 누르면 SQLite 작업 대기열에 등록됩니다. 작업 관리에서 논문별 진행률과 실제 처리 시간 기반 예상 시간을 확인하고 취소를 요청하거나 실패 항목만 재시도할 수 있습니다. 현재 실행 중인 검색 요청이나 모델 호출은 강제로 종료하지 않습니다. 취소 요청은 현재 검색 요청 전체가 반환된 뒤, 또는 현재 논문 분석이 완료된 뒤 반영됩니다. 작업 큐와 Ollama 호출은 프로세스 간 잠금으로 한 번에 하나씩 처리합니다. 프로그램 재시작 시 완료된 항목과 분석 캐시는 보존하고, 중단 당시 실행 중이던 항목을 다시 대기열에 올립니다.

시스템 상태 메뉴의 점검은 사용자가 눌렀을 때 실행됩니다. Ollama는 localhost만 확인하며 OpenAlex·PubMed·arXiv에는 상태 확인용 소량 읽기 요청을 보냅니다. 네트워크가 차단된 경우 해당 출처를 오류로 표시합니다.

## 테스트

네트워크를 사용하지 않는 모의 응답 기반 테스트는 다음 명령으로 실행합니다.

```bash
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -v
```

설치된 모델의 실제 비교는 위 벤치마크 명령으로 수행합니다. 실행 전에 Ollama 앱/서버가 동작하고 모델이 설치되어 있어야 합니다.

실제 다중 출처·Ollama·PDF 통합 검증은 다음 명령으로 실행할 수 있습니다. Phase 2.4.3 작업 큐의 완료 상태까지 기다리며 임시 설정, SQLite 및 PDF 폴더를 사용합니다. 실제 API 접근과 로컬 `qwen3:8b` 실행이 필요하며 수분에서 20분 이상 걸릴 수 있습니다.

```bash
PYTHONPATH=src .venv/bin/python scripts/validate_phase_2_4_1_live.py
```

Phase 2.5.1에서 AppTest C, 실제 localhost 브라우저 UI, 격리 Streamlit 프로세스 종료·재시작과 OpenAlex 작업 복구를 검증했습니다. Markdown/CSV 다운로드 버튼은 실제 브라우저에서 눌렀지만 저장 파일을 자동화 인터페이스로 다시 열어 확인하지 못했습니다. 실제 Ollama daemon 중단은 하지 않았으며, 격리 Ollama protocol stub과 기존 오류 회귀 테스트로 연결 실패·복구를 구분 확인했습니다. 사람 검증 골드 기반 공식 정확도는 계속 차단 상태입니다. 최신 결과는 [PHASE_2_5_1_REPORT.md](PHASE_2_5_1_REPORT.md), 전체 제한은 [RELEASE_READINESS.md](RELEASE_READINESS.md)에 있습니다.

SQLite 스키마는 기존 행을 삭제하지 않고 추가 열을 더해 이관합니다. 중요한 DB 스키마 변경 전에는 SQLite 백업 API로 백업을 만든 다음 작업합니다.

## 개발 계획

단계별 구현 범위와 기술적 대응 방안은 [PLANS.md](PLANS.md)를 참고하세요. 작업 지침은 [AGENTS.md](AGENTS.md)에 정리되어 있습니다.

