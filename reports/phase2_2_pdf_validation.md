# Phase 2.2 PDF 원문 검증 결과

arXiv API의 실제 공개 생존분석 논문 5편을 다운로드·파싱하고 로컬 Ollama Qwen3:8B로 원문 Map-Reduce 분석했습니다.

| 논문 | 페이지 | PDF | AI 분석 | 시간(초) | 근거 | 정확한 페이지 |
|---|---:|---|---|---:|---:|---:|
| [Deep Survival Analysis](https://arxiv.org/abs/1608.02158) | 13 | parsed | completed | 414.22 | 4 | 5 |
| [OPSurv: Orthogonal Polynomials Quadrature Algorithm for Survival Analysis](https://arxiv.org/abs/2402.01955) | 13 | parsed | completed | 552.63 | 1 | 1 |
| [Deep Recurrent Survival Analysis](https://arxiv.org/abs/1809.02403) | 8 | parsed | completed | 580.26 | 7 | 8 |
| [Gaussian Processes for Survival Analysis](https://arxiv.org/abs/1611.00817) | 13 | parsed | completed | 886.78 | 9 | 11 |
| [Proper Scoring Rules for Survival Analysis](https://arxiv.org/abs/2305.00621) | 18 | parsed | completed | 1220.37 | 5 | 5 |

## 1. Deep Survival Analysis

[arXiv 원문](https://arxiv.org/abs/1608.02158)

상태: completed · 모델: qwen3:8b · 전체 원문 · 4 chunks · 414.22초 · 288,885 bytes · SHA-256 `fdfa19d72b58324bed740d3e0265e19f3502cffd125b07e591415aa7dcd9ab1c`

- **연구 배경:** Missing data is a core challenge of electronic health record data analysis and temporal analysis.
- **연구 목적:** We introduce a new method for survival analysis built to handle the inherent characteristics of EHR data.
- **통계 모형:** 확인 불가
- **모형 가정:** 확인 불가
- **추정 방법:** Deep survival analysis on the entire data from a large metropolitan hospital
- **주요 수식:** 확인 불가
- **이론적 성질:** 확인 불가
- **시뮬레이션 설계:** 확인 불가
- **실제 자료 분석:** 확인 불가
- **평가 지표:** 일치도(concordance)를 사용하여 모델 성능을 평가한다.; 예측 우도(predictive likelihood)를 사용하여 모델의 예측 능력을 평가한다.
- **주요 결과:** 확인 불가
- **결론:** 확인 불가
- **한계:** 확인 불가
- **후속 연구:** 확인 불가

### 원문 페이지 근거

- **연구 배경** (p. 9, results; 페이지 텍스트 일치 확인): “Missing data is a core challenge of electronic health record data analysis and temporal analysis.”
- **연구 목적** (p. 10, discussion; 페이지 텍스트 일치 확인): “We introduce a new method for survival analysis built to handle the inherent characteristics of EHR data.”
- **추정 방법** (p. 10, discussion; 페이지 텍스트 일치 확인): “We estimate deep survival analysis on the entire data from a large metropolitan hospital in a matter of hours.”
- **평가 지표** (p. 10, results; 페이지 텍스트 일치 확인): “Concordance (%)”
- **확인 불가 처리:** 근거 인용에 없는 수치·수식 또는 인용 구절에서 확인되지 않은 대표 통계 방법명이 있어 낮춘 필드: statistical_model
- 파싱 경고: 수식·표·그림 식별은 텍스트 및 배치 휴리스틱이며 정확한 구조 복원을 보장하지 않습니다.

## 2. OPSurv: Orthogonal Polynomials Quadrature Algorithm for Survival Analysis

[arXiv 원문](https://arxiv.org/abs/2402.01955)

상태: completed · 모델: qwen3:8b · 전체 원문 · 6 chunks · 552.63초 · 1,589,124 bytes · SHA-256 `245df373e6bf691f162b9fb701943bcc282e0a394ee2573d57c17e2560d3d976`

- **연구 배경:** 확인 불가
- **연구 목적:** 확인 불가
- **통계 모형:** 확인 불가
- **모형 가정:** Fe(0|x) = 0; fe(t|x) = d/dt Fe(t|x)
- **추정 방법:** 확인 불가
- **주요 수식:** 확인 불가
- **이론적 성질:** 확인 불가
- **시뮬레이션 설계:** 확인 불가
- **실제 자료 분석:** 확인 불가
- **평가 지표:** 확인 불가
- **주요 결과:** 확인 불가
- **결론:** 확인 불가
- **한계:** 확인 불가
- **후속 연구:** 확인 불가

### 원문 페이지 근거

- **모형 가정** (p. 3, methods; 페이지 텍스트 일치 확인): “Fe(0|x) = 0”
- **확인 불가 처리:** 근거 인용에 없는 수치·수식 또는 인용 구절에서 확인되지 않은 대표 통계 방법명이 있어 낮춘 필드: main_equations, main_results
- 파싱 경고: p. 3: 수식 문자가 손실되었을 가능성이 있어 원본 PDF 확인이 필요합니다.
- 파싱 경고: p. 4: 수식 문자가 손실되었을 가능성이 있어 원본 PDF 확인이 필요합니다.
- 파싱 경고: 수식·표·그림 식별은 텍스트 및 배치 휴리스틱이며 정확한 구조 복원을 보장하지 않습니다.

## 3. Deep Recurrent Survival Analysis

[arXiv 원문](https://arxiv.org/abs/1809.02403)

상태: completed · 모델: qwen3:8b · 전체 원문 · 6 chunks · 580.26초 · 1,879,042 bytes · SHA-256 `585be1be6b30bf68f2c9394851c308e458bc5b5190643b3237a5b56e7ac1aa32`

- **연구 배경:** 생존 분석의 목적은 특정 이벤트의 발생 시간을 추정하는 것으로, 이는 회귀 문제로 간주할 수 있으며 (Lee and Wang 2003; Wu, Yeh, and Chen 2015), 전체 시간선 내 이벤트 발생 확률을 예측하는 문제로도 볼 수 있다 (Wang et al. 2016; Lee et al. 2018).
- **연구 목적:** 이 논문은 기존의 생존 분석 방법이 데이터 분할 기반 통계를 사용하거나 시간에 따른 이벤트 확률 분포에 사전 가정을 두고 있다는 점에서 한계가 있으며, 특징 공간 내에서의 시퀀스 패턴을 고려하지 않는다는 문제를 지적하고, 이를 해결하기 위해 깊은 학습과 생존 분석을 결합한 새로운 모델을 제안한다.
- **통계 모형:** DRSA (Deep Recurrent Survival Analysis) 모델
- **모형 가정:** 확인 불가
- **추정 방법:** DRSA 모델은 ANLP 손실(Lz)과 크로스 엔트로피 손실(Lc)을 기반으로 학습
- **주요 수식:** 확인 불가
- **이론적 성질:** 확인 불가
- **시뮬레이션 설계:** 확인 불가
- **실제 자료 분석:** 확인 불가
- **평가 지표:** 확인 불가
- **주요 결과:** DRSA 모델은 모든 방법 중 가장 높은 C-index와 ANLP 점수를 달성하며, 다른 모델들에 비해 유의미한 성능 향상을 보여주었다. 또한, DRSA 모델은 사건 발생 시간 예측에서 다른 일반적인 머신러닝 모델들보다 상대적으로 더 나은 성능을 보였다.
- **결론:** DRSA 모델은 사건 분석 분야에서 기존의 강력한 기반 모델들에 비해 유의미한 성능 향상을 보이며, 시간에 따른 유연한 모델링이 가능하다는 점에서 효과적인 모델로 입증되었다.
- **한계:** 확인 불가
- **후속 연구:** 확인 불가

### 원문 페이지 근거

- **연구 배경** (p. 1, abstract; 페이지 텍스트 일치 확인): “The goal of survival analysis is to estimate the time until occurrence of the particular event of interest, which can be regarded as a regression problem (Lee and Wang 2003; Wu, Yeh, and Chen 2015).”
- **연구 배경** (p. 1, abstract; 페이지 텍스트 일치 확인): “It can also be viewed as to predict the probability of the event occurring over the whole timeline (Wang et al. 2016; Lee et al. 2018).”
- **연구 목적** (p. 1, abstract; 페이지 텍스트 일치 확인): “Moreover, few works consider sequential patterns within the feature space.”
- **통계 모형** (p. 7, conclusion; 페이지 텍스트 일치 확인): “we proposed a deep recurrent neural network with novel modeling view for conditional hazard rate prediction.”
- **추정 방법** (p. 7, results; 페이지 텍스트 일치 확인): “our model optimizes over two loss functions, i.e., the ANLP loss Lz and the cross entropy loss Lc.”
- **주요 결과** (p. 6, results; 페이지 텍스트 일치 확인): “our DRSA model achieved the best C-index scores with significant improvements on all the datasets, which proves the effectiveness of our model.”
- **결론** (p. 7, conclusion; 페이지 텍스트 일치 확인): “we proposed a deep recurrent neural network with novel modeling view for conditional hazard rate prediction.”
- **확인 불가 처리:** 근거 인용에 없는 수치·수식 또는 인용 구절에서 확인되지 않은 대표 통계 방법명이 있어 낮춘 필드: main_equations, evaluation_metrics
- 파싱 경고: 수식·표·그림 식별은 텍스트 및 배치 휴리스틱이며 정확한 구조 복원을 보장하지 않습니다.

## 4. Gaussian Processes for Survival Analysis

[arXiv 원문](https://arxiv.org/abs/1611.00817)

상태: completed · 모델: qwen3:8b · 전체 원문 · 6 chunks · 886.78초 · 1,130,103 bytes · SHA-256 `18cd48b1c5bf8f27e51298ba195b5acab592490329827e80385d3b1a3a898725`

- **연구 배경:** Survival analysis is a branch of statistics focused on the study of time-to-event data, usually called survival times. This type of data appears in a wide range of applications such as failure times in mechanical systems, death times of patients in a clinical trial or duration of unemployment in a population. One of the main objectives of survival analysis is the estimation of the so-called survival function and the hazard function.
- **연구 목적:** We introduce a semi-parametric Bayesian model for survival analysis. The model is centred on a parametric baseline hazard, and uses a Gaussian process to model variations away from it nonparametrically, as well as dependence on covariates. Our framework does not impose unnecessary constraints in the hazard rate or in the survival function. Furthermore, our model handles left, right and interval censoring mechanisms common in survival analysis.
- **통계 모형:** 확인 불가
- **모형 가정:** 확인 불가
- **추정 방법:** A MCMC algorithm to perform inference and an approximation scheme based on random Fourier features to make computations faster.
- **주요 수식:** 확인 불가
- **이론적 성질:** 확인 불가
- **시뮬레이션 설계:** Synthetic data is used to demonstrate the performance of the model.; The model is tested on real data to show its effectiveness.
- **실제 자료 분석:** 확인 불가
- **평가 지표:** Experimental results on synthetic and real data showing that the model performs better than competing models such as Cox proportional hazards, ANOVA-DDP and random survival forests.; C-index is used to evaluate the predictive accuracy of the models.; A larger C-index indicates the model is better at predicting which patient dies first by observing the covariates.
- **주요 결과:** 확인 불가
- **결론:** 확인 불가
- **한계:** 확인 불가
- **후속 연구:** 확인 불가

### 원문 페이지 근거

- **연구 배경** (p. 1, abstract; 페이지 텍스트 일치 확인): “Survival analysis is a branch of statistics focused on the study of time-to-event data, usually called survival times.”
- **연구 목적** (p. 1, abstract; 페이지 텍스트 일치 확인): “We introduce a semi-parametric Bayesian model for survival analysis. The model is centred on a parametric baseline hazard, and uses a Gaussian process to model variations away from it nonparametrically, as well as dependence on covariates.”
- **추정 방법** (p. 1, abstract; 페이지 텍스트 일치 확인): “We propose a MCMC algorithm to perform inference and an approximation scheme based on random Fourier features to make computations faster.”
- **평가 지표** (p. 1, abstract; 페이지 텍스트 일치 확인): “We report experimental results on synthetic and real data, showing that our model performs better than competing models such as Cox proportional hazards, ANOVA-DDP and random survival forests.”
- **시뮬레이션 설계** (p. 2, abstract; 페이지 텍스트 일치 확인): “We demonstrate the performance of our method experimentally by using synthetic and real data.”
- **연구 배경** (p. 8, abstract; 페이지 텍스트 일치 확인): “We call a pair admissible if it can be ordered. If both survival times are right-censored i.e. δi = δj = 0 it is impossible to order them, we have the same problem if the smallest of the survival times in a pair is censored, i.e. Ti < Tj and δi = 0.”
- **연구 목적** (p. 8, abstract; 페이지 텍스트 일치 확인): “Given just covariates Xi, Xj and the status δi, δj, the model has to predict if Ti < Tj or the other way around.”
- **주요 수식** (p. 8, abstract; 페이지 텍스트 일치 확인): “We compute the C-index by considering the number of pairs which were correctly sorted by the model, given the covariates, over the number of admissible pairs.”
- **평가 지표** (p. 8, abstract; 페이지 텍스트 일치 확인): “A larger C-index indicates the model is better at predicting which patient dies first by observing the covariates.”
- **확인 불가 처리:** 근거 인용에 없는 수치·수식 또는 인용 구절에서 확인되지 않은 대표 통계 방법명이 있어 낮춘 필드: main_results, model_assumptions, real_data_analysis, conclusions, statistical_model
- 파싱 경고: p. 4: 수식 문자가 손실되었을 가능성이 있어 원본 PDF 확인이 필요합니다.
- 파싱 경고: p. 12: 수식 문자가 손실되었을 가능성이 있어 원본 PDF 확인이 필요합니다.
- 파싱 경고: 수식·표·그림 식별은 텍스트 및 배치 휴리스틱이며 정확한 구조 복원을 보장하지 않습니다.

## 5. Proper Scoring Rules for Survival Analysis

[arXiv 원문](https://arxiv.org/abs/2305.00621)

상태: completed · 모델: qwen3:8b · 전체 원문 · 8 chunks · 1220.37초 · 558,815 bytes · SHA-256 `e1eab7f0bf83d2e621660d12d2c72e286b858e8f742614668002118b393e5b3b`

- **연구 배경:** 확인 불가
- **연구 목적:** We investigate the extensions of the scoring rules for survival analysis. In Sec. 4.1, we consider quantile regression and survival analysis based on quantile regression. In Secs. 4.2–4.4, we consider distribution regression and survival analysis based on distribution regression.
- **통계 모형:** 확인 불가
- **모형 가정:** 확인 불가
- **추정 방법:** 확인 불가
- **주요 수식:** 확인 불가
- **이론적 성질:** The expectation of the SPortnoy score is compared under different conditions of F and ˆF.
- **시뮬레이션 설계:** 확인 불가
- **실제 자료 분석:** 확인 불가
- **평가 지표:** pinball loss; logarithmic score
- **주요 결과:** The estimation model combining Portnoy’s estimator, linear regression, and the grid search algorithm can recover the true probability distribution F if there is a sufficient number of data points. The IR algorithm performs the best among the quantile regression-based survival analysis models.
- **결론:** 확인 불가
- **한계:** 확인 불가
- **후속 연구:** 확인 불가

### 원문 페이지 근거

- **연구 목적** (p. 4, introduction; 페이지 텍스트 일치 확인): “We investigate the extensions of the scoring rules for survival analysis. In Sec. 4.1, we consider quantile regression and survival analysis based on quantile regression. In Secs. 4.2–4.4, we consider distribution regression and survival analysis based on distribution regression.”
- **평가 지표** (p. 1, introduction; 페이지 텍스트 일치 확인): “pinball loss”
- **평가 지표** (p. 1, abstract; 페이지 텍스트 일치 확인): “logarithmic score”
- **주요 결과** (p. 5, introduction; 페이지 텍스트 일치 확인): “The estimation model combining Portnoy’s estimator, linear regression, and the grid search algorithm can recover the true probability distribution F if there is a sufficient number of data points.”
- **이론적 성질** (p. 13, conclusion; 페이지 텍스트 일치 확인): “Note that this equation holds with equality.”
- **확인 불가 처리:** 근거 인용에 없는 수치·수식 또는 인용 구절에서 확인되지 않은 대표 통계 방법명이 있어 낮춘 필드: main_equations, model_assumptions
- 파싱 경고: p. 4: 수식 문자가 손실되었을 가능성이 있어 원본 PDF 확인이 필요합니다.
- 파싱 경고: p. 6: 수식 문자가 손실되었을 가능성이 있어 원본 PDF 확인이 필요합니다.
- 파싱 경고: p. 13: 수식 문자가 손실되었을 가능성이 있어 원본 PDF 확인이 필요합니다.
- 파싱 경고: p. 14: 수식 문자가 손실되었을 가능성이 있어 원본 PDF 확인이 필요합니다.
- 파싱 경고: p. 16: 수식 문자가 손실되었을 가능성이 있어 원본 PDF 확인이 필요합니다.
- 파싱 경고: p. 17: 수식 문자가 손실되었을 가능성이 있어 원본 PDF 확인이 필요합니다.
- 파싱 경고: 수식·표·그림 식별은 텍스트 및 배치 휴리스틱이며 정확한 구조 복원을 보장하지 않습니다.

## 검증 한계

PDF 수식·표·그림은 텍스트와 배치 휴리스틱으로만 식별했습니다. 원문 페이지에서 수식 복원 정확성을 보장할 수 없습니다.

인용 문자열과 페이지가 일치해도 인용이 AI 주장을 의미상 뒷받침하는지는 증명하지 않습니다. 특정 논문에서 모델명 주장이 인용 구절에 없음을 발견해 확인 불가로 낮췄지만, 전체 결과에 대한 전문가 의미 검토는 수행하지 않았습니다. 결과는 AI 생성 초안입니다.

Europe PMC 공식 문서는 검토했으나 PDF 전용 흐름에는 OA XML 어댑터를 구현하지 않았습니다.
