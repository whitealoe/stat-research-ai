# Phase 2.5.2 성능 프로파일

측정일: 2026-12-08
환경: MacBook Air M5, 통합 메모리 24GB, macOS, 기존 `.venv`, Ollama localhost
설정: context 8,192, temperature 0.1, 최대 출력 1,400, chunk 추정 크기 3,500, overlap 160, timeout 300초, 시작 전 메모리 여유 기준 2GB

## 측정 방법

실제 공개 arXiv 논문 3편을 같은 PDF·같은 Standard 분석·같은 생성 설정으로 비교했습니다.

| 논문 | arXiv ID | PDF 페이지 |
|---|---:|---:|
| Deep Survival Analysis | 1608.02158 | 13 |
| OPSurv: Orthogonal Polynomials Quadrature Algorithm for Survival Analysis | 2402.01955 | 13 |
| Deep Recurrent Survival Analysis | 1809.02403 | 8 |

비교 모델은 설치된 `qwen3.5:9b`, `qwen3:8b`, `qwen3:14b`입니다. 모델 카탈로그에서 실제 확인된 다른 설치 모델은 `gemma4:12b`, `gpt-oss:20b`이며 `qwen3.8:27b`는 설치되어 있지 않았습니다. 한 번에 하나의 모델만 실행하고 모델별 측정 후 언로드했습니다. 비교용 DB는 실행별 임시 SQLite로 분리했습니다.

모델 간 초기 비교는 당시의 기존 분석 프롬프트 v3로 수행했습니다. `analysis_profiles.jsonl`의 호출별 원자료를 보존했습니다. 이후 Qwen3:8B Standard를 같은 세 논문으로 v3와 최종 v6 파이프라인에서 각각 한 번 비교했습니다. 모델 응답은 temperature 0.1에서도 비결정적일 수 있으므로 논문별 1회 수치는 일반적인 처리 시간으로 단정하지 않습니다.

## 주요 병목

기존 Deep 모드 Qwen3:8B 한 편 측정은 `Deep Survival Analysis` 13페이지 PDF였습니다.

| 측정 구간 | 실제 값 |
|---|---:|
| 공개 PDF 다운로드 | 0.117초 |
| PDF 파싱 | 0.134초 |
| 전체/선택 chunk | 11 |
| Map / Reduce | 11회 / 5회 |
| Ollama 전체 호출 | 16회 |
| 총 분석 시간 | 864.55초 (14.41분) |
| 입력 / 출력 토큰 | 31,364 / 16,164 |
| prompt evaluation | 61.60초 |
| generation (Ollama 보고값) | 801.07초 |
| 모델 로딩 | 0.82초 |
| JSON 검증 | 0.0026초, 재시도 0회 |
| Python 최대 RSS | 102.9MB |

이 실행에서 토큰 생성은 전체 분석의 약 92.7%를 차지했습니다. PDF 다운로드와 파싱은 주 병목이 아니었습니다. Reduce 입력과 토큰 생성량이 분석 시간을 좌우했습니다.

별도 Quick 실행에서 공개 PDF 다운로드 0.573초, 파싱 0.154초, Abstract 추출 0.001초 미만, DB 완료 저장 0.00156초를 측정했습니다. 같은 분석 요청의 실제 SQLite 캐시 재사용은 Ollama 호출 1회·분석 32.44초에서 호출 0회·분석 0.0375초로 바뀌었습니다. 재요청 시 PDF 파싱 0.114초는 여전히 수행됐습니다.

## 모델별 실제 비교

| 모델 | 3편 분석 시간 합계 / 편당 평균 | Ollama 호출 | 입력 / 출력 토큰 | end-to-end 출력 tokens/s | Ollama generation tokens/s | 최대 Ollama 모델 메모리 | 시스템 최대 사용량 |
|---|---:|---:|---:|---:|---:|---:|---:|
| Qwen3.5:9B | 592.27초 / 197.42초 | 21 | 39,775 / 15,510 | 26.19 | 29.39 | 11.81GB | 21.29GiB |
| Qwen3:8B | 1,173.97초 / 391.32초 | 21 | 45,019 / 17,878 | 15.23 | 16.86 | 5.80GB | 20.88GiB |
| Qwen3:14B | 1,843.49초 / 614.50초 | 21 | 43,928 / 17,033 | 9.24 | 유효하지 않음¹ | 9.85GB | 21.77GiB |

¹ Qwen3:14B Deep Survival 분석의 첫 Map 응답에서 Ollama가 generation 509.63초를 보고했지만 실제 요청 경과 시간은 97.21초였습니다. 응답은 JSON으로 정상 처리되었고 전체 분석 벽시계 시간은 쓸 수 있지만, 해당 실행의 Ollama generation 토큰 속도는 신뢰하지 않습니다. 이후 코드에서는 Ollama generation 시간이 요청 벽시계 시간을 초과하면 속도를 숨기고 duration 이상 건수를 기록합니다.

비교의 63개 Ollama 응답은 모두 JSON 스키마 파싱에 성공했고 JSON 재시도는 없었습니다. 입력 토큰은 Ollama `prompt_eval_count`를 사용했습니다. Qwen3:14B는 시작 시 가용 메모리가 14.58GiB였고 모델 크기와 설정된 2GB 여유분 기준을 통과했습니다. 실행 중 최대 시스템 메모리 사용량은 21.77GiB로 여유가 좁았습니다. Qwen3.5:9B도 21.29GiB까지 사용했습니다. 앱을 동시에 많이 실행하거나 다른 대형 모델을 병렬로 올리는 방식은 피해야 합니다.

모델 출력의 필드별 정확도는 검증 골드셋이 없어 계산하지 않았습니다. 출력 JSON에 대해 수행한 원문 근거 인용 문자열 검사는 Qwen3.5:9B 결과 15/15, Qwen3:8B 초기 결과 30/30, Qwen3:14B 보존된 한 편의 결과 9/9, 최종 Qwen3:8B 결과 35/35가 일치했습니다. 이는 인용 문자열이 제공 원문에 있다는 검사이며, 인용이 주장의 의미를 올바르게 뒷받침하는지 검증한 결과가 아닙니다. Qwen3:14B의 나머지 두 논문은 분석 완료됐지만 별도 요약 snapshot을 수집하지 못해 문자열 일치율을 보고하지 않습니다.

## 동일 Qwen3:8B 전후 비교

| 논문 | v3 기존 처리 | 최종 v6 처리 | 시간 변화 | 호출 수 | 입력 토큰 변화 | 출력 토큰 변화 |
|---|---:|---:|---:|---:|---:|---:|
| Deep Survival Analysis | 187.11초 | 170.78초 | -8.7% | 4 → 4 | 6,128 → 6,244 | 2,939 → 3,691 |
| OPSurv | 748.68초 | 648.88초 | -13.3% | 13 → 13 | 30,809 → 28,190 | 11,162 → 10,272 |
| Deep Recurrent Survival Analysis | 238.18초 | 290.11초 | +21.8% | 4 → 4 | 8,082 → 7,809 | 3,777 → 3,930 |
| 합계 | 1,173.97초 | 1,109.78초 | **-5.5%** | 21 → 21 | 45,019 → 42,243 | 17,878 → 17,893 |

최종 실행에서 세 논문 모두 JSON이 유효했고, 비어 있지 않은 필드와 연결된 원문 인용 35개가 모두 원문 문자열과 일치했습니다. 비교 대상의 기존 실행에서는 30/30이 일치했습니다. 실제 모델 결과가 확률적으로 달라지므로 이 작은 표본만으로 정보 손실이나 의미 정확도가 없다고 확정할 수는 없습니다. Deep Recurrent에서는 실행 시간이 21.8% 증가했습니다.

초기 실험에서 Reduce를 한 번만 호출하도록 압축했을 때 표본 일부의 최종 요약이 `확인 불가`로 비거나 근거가 사라졌습니다. 이후 Reduce 묶음 상한과 근거가 일치하는 Map 주장 복구를 추가했습니다. 서로 충돌하는 Map 주장은 복구하지 않고 `확인 불가`로 남깁니다. 품질이 떨어진 초기 실험 결과는 `optimized_qwen8/`와 `optimized_qwen8_hierarchical/`에 지우지 않고 보존했습니다.

## 캐시 및 추가 시간 항목

모델 비교의 각 실행은 새 임시 DB에서 시작했으므로 차가운 chunk 캐시의 적중은 0%였습니다. Quick의 동일 요청 2회 측정에서는 전체 분석 DB 캐시가 실제로 적중해 재요청의 Ollama 호출이 0회였습니다. 실패한 Map chunk 이후 성공한 chunk만 재사용하고 실패 chunk만 다시 처리하는 경우는 단위 회귀 테스트로 검증했습니다. 장시간 본문마다 최초 실행에서 캐시가 줄여 주는 시간은 별도로 측정하지 않았습니다.

DB 저장 시간 0.00156초는 Quick 논문 한 편의 `start`·attempt·완료 기록을 계측한 실제 표본입니다. 이를 다른 논문에 일반화하지 않습니다. chunk별 시간·토큰·Map/Reduce 호출, 다운로드·파싱·섹션 분리, 메모리 및 캐시 값은 원자료 파일에서 확인할 수 있습니다.

## 실제 결과 파일

- [전체 측정값 CSV](reports/phase_2_5_2/performance_results.csv)
- [전체 측정값 JSONL](reports/phase_2_5_2/performance_results.jsonl): 각 Ollama 호출의 JSON 유효 여부, 입력/출력 토큰, prompt/generation/wall 시간 포함
- [Qwen3.5:9B·Qwen3:8B·Qwen3:14B 표준 비교 CSV](reports/phase_2_5_2/model_comparison/analysis_profiles.csv)
- [표준 비교 호출별 JSONL](reports/phase_2_5_2/model_comparison/analysis_profiles.jsonl)
- [보존된 초기 모델 요약 및 근거 7건](reports/phase_2_5_2/model_comparison/analysis_summaries.jsonl)
- [최종 Qwen3:8B 전후 비교 프로파일](reports/phase_2_5_2/optimized_qwen8_verified/analysis_profiles.jsonl)
- [Quick 캐시 재사용 실제 프로파일](reports/phase_2_5_2/quick_cache_check/analysis_profiles.jsonl)
- [Deep 기준 실행 프로파일](reports/phase_2_5_2/deep_baseline.jsonl)

## 다시 실행하기

Ollama가 localhost에서 동작하고 모델과 공개 arXiv PDF가 준비된 상태에서 다음 명령으로 설치 모델의 Standard 비교를 다시 측정합니다. 임시 SQLite를 사용하고 실행 뒤 제거합니다.

```bash
PYTHONPATH=src .venv/bin/python scripts/profile_pdf_analysis.py \
  --models qwen3.5:9b,qwen3:8b,qwen3:14b \
  --mode standard --include-download \
  --output-dir reports/phase_2_5_2/repeat_standard
```

Quick 모드의 실제 분석 캐시 적중을 확인하려면 `--mode quick --paper-index 1 --verify-cache`를 추가합니다. 실행 중 모델의 순서는 하나씩 처리되며 사용 중인 Ollama 서버를 중단하지 않습니다.
