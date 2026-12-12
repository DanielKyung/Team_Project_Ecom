# LLM 사용량 관리

- 신규 설정 파일이 없으면 GPT-6 Luna가 기본 모델이다. 기존 `admin_dashboard/runtime/llm_settings.json`은 유지하므로 관리자 모델 관리에서 Luna를 적용한다.
- 기존 DuckDB 접근 및 `database/operations/connection.py`의 `get_engine()`/`session_scope()`는 유지한다. 모니터링 전용 `get_monitoring_engine()`은 `OPS_DATABASE_URL`을 사용하지 않으며 `MONITORING_DB_HOST`/`MONITORING_DB_PORT`(기본 localhost:5434) 및 기존 DB 인증 설정으로 연결한다.
- 초기화: `docker exec -i cartsignal_infra_postgres psql -U cart_signal -d cartsignal_db -v ON_ERROR_STOP=1 < infrastructure/postgres/migrations/001_llm_monitoring.sql`
- `.env`에 `CART_SIGNAL_LLM_USAGE=1`을 추가하고 봇과 관리자 서버를 재시작한다. 단위/회귀 테스트에서는 `CART_SIGNAL_LLM_USAGE=0`을 명시한다.
- 비용은 OpenAI 표준 텍스트 단가 기준 추정치(2026-12-12)이며 캐시 정보 누락, 다른 모델 및 제공사는 미산정한다. 실제 청구액과 다를 수 있다. 추론 토큰은 출력의 일부다.
- 기존 로그의 요청 ID 및 LangGraph 노드 metadata를 사용한다. 알 수 없는 노드는 unknown, 요청 ID는 NULL로 기록한다. 요청 테이블은 LLM 호출이 관측된 요청만 포함한다.
- 메일 SDK 호출도 수집하되 기존 CART_MAIL_MODEL 기본값 및 fallback 정책을 유지한다. 평가/운영의 별도 구분, 임베딩 호출, SDK 내부 재시도 및 중단된 스트림의 완전한 계측은 후속 작업이다. 사용량 저장 실패는 로그에 남기고 응답은 유지한다. 실패 기록은 자동 복구되지 않는다.
- 기존 관리자 인증/로컬 접속 제한을 사용한다. 일반 사용자 화면은 변경하지 않는다.
- 실제 모델 API, 운영 DB 저장, 관리자 브라우저와 전체 회귀 테스트는 로컬 환경에서 검증해야 한다.
