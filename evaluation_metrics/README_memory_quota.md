# CART_SIGNAL 기억 저장량 진단 및 정리 실험

Slack/LLM/구매 DB 실행 없이 현재 기억 저장소를 읽기 전용으로 복사하여 테스트한다. 운영 코드와 원본 DB에는 변경을 가하지 않는다. Slack, 대시보드, 로컬 CLI 등 원본 SQLite를 쓰는 프로그램은 종료하고 실행한다. 원본이 동시 변경되면 두 DB의 스냅샷 시점이 다를 수 있다.

## 실행

프로젝트 루트와 기존 CART_SIGNAL 가상환경에서:

```bash
python tests/evaluation/test_memory_quota_experiment.py
python -u evaluation_metrics/diagnose_memory_quota.py --reference-thread-suffix e1fedb --simulate --compact-history --drop-completed-sessions
```

`--simulate` 없이는 집계만 한다. `--quota-mb 50`처럼 명시적으로 한도를 설정할 수 있다(50MB는 예시이며 권장 확정값이 아니다). 미지정 시 사용자에 귀속된 관찰 세션들의 P95 논리 저장량 × 보관 세션 3개 × 여유 1.25를 5MB 단위 올림(최소 5MB)하여 공통 사용자 한도 후보로 사용한다. 이 정책은 업무 완주와 메일 전송까지 검증한 근거가 아닌 관찰 이력 기반 가설이다. `--keep-scenarios`, `--headroom-percent` 변경 가능. `--reference-thread-suffix e1fedb`는 이전 멀티턴 부록의 시연 스레드 식별용이며 해당 스레드 전체 이력(후속 날짜 포함 가능)을 측정한다. 일치하지 않아도 다른 결과는 집계된다.

## 보호 정책

- `analysis_sessions.sqlite`의 활성 매핑이 확인된 경우에만 이전 세션을 비활성으로 인정한다. 활성/불명/공유 대화, 진행 중 또는 승인 대기 상태, 해석 실패, 최신 checkpoint에 쓰기가 남은 세션, 고아 writes는 전체 보존한다. 세션 매핑 파일을 찾지 못하면 삭제 실험을 중단한다.
- `--compact-history`: 사용자 한도와 별개로 안전하게 분류한 비활성 세션의 오래된 체크포인트 정리. 각 namespace의 최신 및 그 부모는 보존. 옵션이 없으면 한도 초과 사용자만 오래된 순으로 정리한다.
- `--drop-completed-sessions`: 위 정리 후에도 한도 초과인 경우 명시적으로 done/cancelled인 비활성 세션에 한해 전체 삭제를 오래된 완료 세션 순서로 시뮬레이션한다. 실제 운영 DB 삭제가 아니다. 외부 파일은 건드리지 않는다. 보호 대상만으로 한도를 초과하면 초과를 그대로 보고한다.
- 과거 체크포인트 재생/시간 여행은 보장하지 않는다. 정리 전후 남은 모든 checkpoints/writes의 행 해시, SQLite 무결성 및 SqliteSaver 최신 tuple을 대조한다. 실제 그래프 재개를 실행한 검증은 아니다.

## 결과

`runtime/memory_quota_experiments/memory_quota_*_results.zip`에는 summary.json, users.csv, threads_before.csv, threads_after.csv, deletions.csv만 포함한다. 공유 전 확인한다. 원본 ID는 실행마다 무작위 키로 HMAC 가명 처리한다. CSV의 날짜/워크플로명은 포함된다. CLI 이름은 Slack 계정과 자동 합산하지 않는다. DB 및 원문 메시지와 고객 식별값은 결과 ZIP에 포함하지 않는다. 실험용 SQLite 파일은 성공 시 기본 삭제하며 `--keep-copy` 지정 시 보관한다. 실패 시 복사본이 남을 수 있으므로 runtime 하위 실험 폴더는 외부 공유하지 않는다.

사용자별 논리 용량은 checkpoints.checkpoint + checkpoints.metadata + writes.value의 직렬화된 바이트 합계이다. 전체 DB 물리 크기(인덱스, 빈 페이지, 키 등 포함)와 다르다. 1MB=1,000,000 bytes. 파일 회수량은 복사본의 삭제 전/후/VACUUM 후를 비교한다. 관찰 graph_turn_id는 실제 Slack 입력 수와 다를 수 있다. 외부 PDF, 보고서, 로그, 메일 상태 및 파일은 측정 범위 밖이다. 28회 입력 시연 전체의 파일 크기나 메일 발송까지의 비용을 이 집계만으로 확정하지 않는다.

## 검증 범위

합성 DB 테스트 9개: 복사 원본 보존, 사용자 통합/공유 구분, 활성·대기 보호, 최신 및 부모 보호, 정리/VACUUM, 완료 세션 정리, 활성 매핑 부재 보호, 후보 한도 가정, 고아 writes 보호. 실제 프로젝트의 langgraph-checkpoint-sqlite 및 실제 기억 파일을 사용한 실행은 로컬에서 확인해야 한다.
