# CART_SIGNAL B안 전체 구매 예측 평가
기존 evaluate_baselines.py 및 model_cache를 유지한다. 기존 4개 기준일(1/30, 2/29, 3/30, 4/29)과 8/1을 별도 집계한다. 기준일별 모델 지원 전체 조합(평가 양성 0 포함)을 사용한다. 원본 8,445건 선정 규칙 미확보로 정확한 재현이 아니다. 8월의 이전 모델 선정 사용 여부는 미확인이다.

## 실행 (프로젝트 루트, 기존 가상환경)
```sh
python -m unittest discover -s tests/evaluation -p test_full_benchmark.py -v
python -u evaluation_metrics/evaluate_full_benchmark.py --dates 2020-01-30 --smoke
python -u evaluation_metrics/evaluate_full_benchmark.py
```
smoke는 기존 16개 조합의 모집단, 실제 구매자, 6개 방식 적중 수와 무작위 기대값을 비교한다. 이전 결과 경로를 유지해야 한다. [REFERENCE_PARITY] 16/16 확인 후 전체 평가. 모델 캐시는 기존 함수가 데이터 집계 지문·모델 코드·라이브러리 버전 및 파일 해시로 검증한다. 캐시 미스 시 학습. 기준일별 품목의 첫 조합은 기존 score_model의 상위 K 고객 순위와 대조한다. smoke는 모든 16개 순위를 대조한다. 최적화는 원래 점수 공식과 ID 동점 처리를 유지한다.

중단 시 (smoke가 아닌 전체 실행 폴더 지정):
```sh
python -u evaluation_metrics/evaluate_full_benchmark.py --resume evaluation_metrics/runs/full_benchmark_실행ID
```
동일 실행 조건 필요. 결과 ZIP은 evaluation_metrics에 생성. summary.json, by_scope.json, by_date.json, by_product.json, cases.csv, evaluation_plan.csv, training_metadata.json, config.json, checkpoint.json, terminal.log, SQL, 실행 코드 포함. partial_or_failed는 완료 결과가 아니다. 원시 고객 ID/모델 가중치는 ZIP 제외. 로그의 로컬 경로 등 공유 전 확인. 기존 .gitignore는 수정하지 않으므로 git add 시 캐시·결과 ZIP 및 runs 제외 권장.

비교 기준: 같은 품목 90일 구매 최근일/거래 행 수, 품목+색상 동일 기준, 무작위 기대값 및 10회 반복 평균. 고객 모집단 직전 90일 전체 구매 고객. 이력이 없는 고객은 ID 오름차순 충원(무작위 아님). 합산 Lift는 합산 적중수 비율이며 개별 비율 중앙값/범위와 0 분모 개수는 별도 기록. 실제 캠페인 효과나 독립 표본 검정이 아니다. 실행 시간은 실제 측정으로 확인.
