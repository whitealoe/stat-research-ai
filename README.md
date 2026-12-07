# StatResearch AI

통계학 연구와 학습을 위한 개인용 AI 논문 리서치 프로그램입니다. 논문 검색, 관련성 평가, 공개 원문 처리, 로컬 Ollama 분석, 웹 대시보드와 보고서 기능을 단계적으로 개발할 예정입니다.

## 현재 상태

OpenAlex 논문 검색·CSV/SQLite 저장, Ollama 초록 분석, Streamlit 리서치 대시보드가 구현되어 있습니다. PubMed·arXiv 연동, AI 기반 관련성 점수 산출, PDF 원문 수집·분석 기능은 아직 구현되지 않았습니다. 기존 `test_local_ai.py`는 Ollama 연결 실험용 예제입니다.

## 환경

- macOS
- Python 프로젝트 가상환경: `.venv` (현재 Python 3.13.9)
- Ollama 로컬 설치 및 `qwen3:8b`, `qwen3:14b` 모델

기존 `.venv`를 유지합니다. 프로젝트 명령은 다음처럼 가상환경 Python을 사용합니다.

```bash
.venv/bin/python --version
```

## 폴더 구조

```text
.
├── AGENTS.md
├── PLANS.md
├── README.md
├── config/                    # 사용자 설정
├── data/                      # 로컬 DB 및 논문 파일
│   └── pdf/
├── reports/                   # 생성 보고서
├── run_openalex_search.py     # OpenAlex 검색 실행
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

검색 실행은 CSV 저장과 함께 `database.path`(기본 `data/papers.db`)에도 검색 조건·성공/실패·결과 순위·검색어 연결을 기록합니다. `ResearchDatabase`는 DOI를 우선으로 논문을 식별하고, DOI가 없으면 정규화 제목과 OpenAlex·PubMed·arXiv 외부 ID를 사용해 중복을 병합합니다. 같은 제목이라도 서로 다른 DOI를 가진 논문은 별도 레코드로 유지합니다.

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

## Ollama 초록 분석

`config.yaml`에서 지원 모델 6종, 관련성·일반 요약·심층 분석 역할별 모델, Ollama 생성 옵션, chunk 크기와 겹침, 타임아웃을 관리합니다. 역할별 설정은 준비되어 있으며 관련성 점수 산출 흐름은 아직 연결되지 않았습니다. 분석 결과는 연구 목적, 통계 모형, 가정, 추정 방법, 원문에 기재된 주요 수식, 평가 지표, 결과, 한계 및 후속 연구 가능성을 JSON으로 구조화합니다. 각 비어 있지 않은 필드에 직접 연결되는 근거를 요구하고, 원문에서 인용을 검증할 수 없으면 해당 필드를 `확인 불가`로 낮춥니다. 근거에는 페이지·섹션 정보를 기록합니다. 이 절차는 모델의 의미상 오류를 완전히 막는 보증은 아니며, 인용과 주장을 연구자가 확인해야 합니다.

```bash
.venv/bin/python run_summarizer.py
```

기본 입력은 `reports/openalex_results.csv`, 분석 상태 DB는 `data/papers.db`, 누적 JSONL 결과는 `reports/analysis_results.jsonl`입니다. `--role relevance|general_summary|deep_analysis`로 역할별 모델을 선택할 수 있습니다. 원문 텍스트·섹션·페이지가 입력에 있으면 섹션 경계를 활용하고, 긴 섹션은 설정된 토큰 추정 크기로 겹치게 나눈 뒤 Map-Reduce 방식으로 요약합니다. 각 모델 호출의 실제 입력·출력 토큰 수와 생성 속도는 Ollama 응답값으로 집계합니다. 분할 크기는 토크나이저가 없는 환경의 보수적 추정치이므로 모델별 실제 토큰 수와 다를 수 있습니다.

동일 논문을 설치된 모델별로 순서대로 비교하려면 다음과 같이 실행합니다. `--paper-index`는 입력 CSV의 1부터 시작하는 행 번호입니다. `--models`는 선택 사항이며, 생략하면 `benchmark_models` 전체를 사용합니다.

```bash
.venv/bin/python run_summarizer.py --benchmark --paper-index 1 --models qwen3:8b,qwen3:14b
```

벤치마크는 모델을 자동 다운로드하지 않습니다. 설치되지 않은 모델은 `not_installed`, 메모리 여유분을 고려해 실행하기 어려운 모델은 `insufficient_memory`로 기록하고 다음 모델을 검토합니다. 실행 결과는 `reports/model_benchmark.jsonl`에 저장되며 처리 시간, 입력·출력 토큰, 초당 생성 토큰, Ollama가 보고한 모델 메모리, 요약 JSON 및 검증된 근거를 포함합니다. 메모리 필드는 Ollama가 제공하는 모델 전체 크기와 가속기 메모리 값이며 macOS 전체 프로세스 메모리 측정값은 아닙니다. 한 번에 한 모델만 로드하고 다음 모델 전에 언로드를 확인합니다.

실제 모델 비교 결과와 품질 검토 기록은 [reports/model_benchmark_summary.md](reports/model_benchmark_summary.md)에 있습니다.

같은 DOI(없으면 정규화 제목)·입력 텍스트·모델·프롬프트·생성 설정으로 완료된 분석은 SQLite 캐시에서 건너뜁니다. 실패 및 중단된 분석은 다음 실행 때 다시 시도하고, 한 논문 오류가 나도 나머지 행은 계속 처리합니다. 초록이 없는 논문은 Ollama에 보내지 않고 모든 분석 필드를 `확인 불가`로 저장합니다.

Ollama 주소는 로컬 `localhost`/loopback만 허용합니다. 원문 PDF는 현재 입력에 포함하지 않으므로 모든 결과의 범위는 초록 분석입니다.

## Streamlit 리서치 대시보드

기존 `.venv`에서 다음 명령으로 대시보드를 실행합니다.

```bash
.venv/bin/python -m streamlit run run_dashboard.py
```

화면 왼쪽에서 관심 분야·검색 키워드, 검색 기간, 최대 논문 수와 요약 모델을 선택할 수 있습니다. 검색은 OpenAlex 모듈을 재사용해 CSV와 SQLite에 저장하고, 중앙 목록에서는 전체·즐겨찾기·읽지 않음 필터, 논문 상세 초록·AI 요약·원문 근거, 즐겨찾기 및 읽음 상태를 확인합니다. 선택한 모델로 요약을 실행하면 기존 중복 분석 방지 캐시에 저장합니다. 현재 목록은 Markdown 보고서 또는 CSV로 내려받을 수 있습니다.

검색 및 요약 데이터는 `database.path`에 지정된 동일한 SQLite DB를 사용합니다. 모델 선택은 설정된 모델 목록을 표시하며, 요약을 시작할 때 로컬 설치 여부를 확인합니다. 대시보드에서 모델을 자동 다운로드하지 않습니다.

## 테스트

네트워크를 사용하지 않는 모의 응답 기반 테스트는 다음 명령으로 실행합니다.

```bash
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -v
```

설치된 모델의 실제 비교는 위 벤치마크 명령으로 수행합니다. 실행 전에 Ollama 앱/서버가 동작하고 모델이 설치되어 있어야 합니다.

## 개발 계획

단계별 구현 범위와 기술적 대응 방안은 [PLANS.md](PLANS.md)를 참고하세요. 작업 지침은 [AGENTS.md](AGENTS.md)에 정리되어 있습니다.

