# CART_SIGNAL 테스트 구조

기본 pytest: `python -m pytest -q -m "not db"` (unit, integration, regression만 자동 수집).

평가 코드 자체 검증: `python -m pytest -q tests/evaluation/test_core.py tests/evaluation/test_areas.py tests/evaluation/test_service_rules.py tests/evaluation/test_agent_performance.py`

기억 용량 실험: `python tests/evaluation/test_memory_quota_experiment.py`

추가 평가 코드: `python -m pytest -q tests/evaluation/test_evaluation.py tests/evaluation/test_full_benchmark.py`

로컬 추가 점검: `python tests/local_checks/run_all_checks.py -v` (기존 임시 제외 및 파일 요구 조건 유지; 실제 환경·데이터 필요, 실행 전 점검).

`local_checks`에는 기존 로컬 테스트의 상대 import/fixture 연결을 보존하기 위해 하위 구조를 유지했습니다. 기존 local_tests의 과거 패치 설치기/코드 사본/PR 리뷰 도구는 원본 위치에 보존하며 Git 및 기본 pytest에서 제외됩니다. 평가 데이터와 실제 평가 실행 스크립트는 evaluation_metrics에 유지됩니다. DB 테스트는 db 마커로 구분합니다.

공개 저장소에 추가하기 전 테스트 소스 및 평가 문항 내 인증정보, 개인정보, 팀 자료 공개 권한을 검토하세요. 과거 백업·실행 결과·모델·로그는 추적하지 않습니다.

고객군 분류 회귀 테스트의 독립 참조 계산(두 함수 및 상수)은 기존 진단 백업에서 `tests/fixtures/target_reference.py`로 추출했습니다. 백업 없이도 검사할 수 있습니다. 기존 비교식과 기대값은 변경하지 않았습니다.
