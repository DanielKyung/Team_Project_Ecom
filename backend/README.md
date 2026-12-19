# CART SIGNAL 백엔드 (FastAPI + PostgreSQL Docker) ↔ 에이전트 v15 연결

팀 백엔드(Docker PostgreSQL 운영 DB + FastAPI 헬스 체크)에 에이전트(Orchestrator 멀티턴)를 연결했습니다.
Slack 봇과 **같은 Orchestrator 그래프·대화 기억(LangGraph Checkpointer)**을 사용합니다.

```
클라이언트 ──HTTP──▶ FastAPI backend/main.py
                       ├ /health, /health/db        팀 기존 (PostgreSQL 연결 확인)
                       ├ /health/agent              분석 DB(DuckDB)·켜진 Agent·대화 기억 위치
                       └ /chat, /conversations, /files
                              │ backend/services/chat_service.py
                              ▼
                     agent_system/orchestrator/graph.py run_turn()
                     Orchestrator → General Analysis (H&M·Amazon DuckDB)
                     대화 기억: runtime/conversation_memory.sqlite (thread_id별)
운영 DB: PostgreSQL (docker compose) ← database/operations/connection.py (SQLAlchemy)
```

## 처음 실행

```bash
pip install -r requirements.txt
cp .env.example .env               # DB_USER / DB_PASSWORD / DB_NAME / DB_PORT(5433) 입력
docker compose up -d               # PostgreSQL 컨테이너 (cartsignal_postgres)
uvicorn backend.main:app --reload  # http://127.0.0.1:8000/docs
```

OpenAI·Slack 키와 모델 설정은 기존처럼 `env/.env`에 둡니다. DB 정보는 루트 `.env`(docker compose가 읽음)에 두며,
`env/.env`에 넣어도 `connection.py`가 읽습니다.

## 엔드포인트

| 메서드 | 경로 | 설명 |
|---|---|---|
| GET | `/health` | API 응답 확인 (팀 기존) |
| GET | `/health/db` | PostgreSQL 연결 확인 (팀 기존) |
| GET | `/health/agent` | DuckDB 출처 파일, 켜진 특화 Agent, 대화 기억 파일 |
| POST | `/chat` | 대화 한 턴 `{"message": "...", "thread_id": null}` |
| GET | `/conversations/{thread_id}` | 저장된 대화 기억 |
| DELETE | `/conversations/{thread_id}` | 대화 기억 삭제 (새 대화로 시작) |
| GET | `/files/{png\|csv}/{file_name}` | 결과 그래프·CSV 내려받기 |

### 멀티턴
- `thread_id`를 비우면 인증 사용자별 API 전용 대화를 사용합니다.
- Slack `dm:`/`ch:` 대화는 API에서 직접 접근할 수 없습니다.

```bash
# API_KEY 환경변수에 발급받은 키를 설정하세요.
curl -X POST http://127.0.0.1:8000/chat \
  -H "Content-Type: application/json" \
  -H "X-API-Key: $API_KEY" \
  -d '{"message": "H&M 여성 상품 유형별 구매 건수 Top 10"}'

curl -X POST http://127.0.0.1:8000/chat \
  -H "Content-Type: application/json" \
  -H "X-API-Key: $API_KEY" \
  -d '{"message": "남성은?"}'
```

응답: `answer`, `turn_type`(chitchat/analysis/approval_request/approval), `route`, `standalone_question`, `is_followup`, `sql`,
`table`(최대 100행), `files`(png·csv 내려받기 URL), `error`, `awaiting_approval`(승인 대기 중), `campaign`(승인 처리 후 확정값)

승인 흐름: "카테고리는 니트로 확정" → `turn_type=approval_request`, `awaiting_approval=true` →
같은 인증 사용자로 "승인" → `turn_type=approval`, `campaign.values.category="니트"`

## 테스트

```bash
pytest -v                     # 백엔드 연결 7개 + PostgreSQL 연결 1개 (.env 없으면 건너뜀)
pytest -m db -v               # PostgreSQL 연결만
python tests/multiturn_stub_test.py   # 에이전트 멀티턴 (기존 스크립트, pytest 대상 아님)
```

## 주의
- 그래프(matplotlib)가 스레드 안전하지 않아 한 번에 1턴만 처리합니다 (`CART_SIGNAL_MAX_CONCURRENT`, 기본 1).
- Slack 봇과 백엔드를 동시에 띄우면 두 프로세스가 같은 대화 기억 파일(SQLite)을 씁니다.
  같은 thread_id에 동시에 요청이 들어오지 않게 운영하세요.
- 운영 DB(PostgreSQL)는 지금 연결 확인만 합니다. 대화 기억을 PostgreSQL로 옮기려면
  `langgraph-checkpoint-postgres`의 `PostgresSaver`로 `agent_system/orchestrator/tools/memory.py`의 Checkpointer만 바꾸면 됩니다.
- 팀 zip의 옛 에이전트 코드(Synerise·예측 모델·supervisor), `db_setup.py`, `database/sql/`(Synerise SQL)은 v15에서 쓰지 않아 넣지 않았습니다.

## API 보안 설정 (인증 적용 후)

서버 시작 전 **서버 환경변수**를 설정합니다. 아래 값은 설명용이며 실제 운영에서는 무작위로 생성한 32자 이상의 서로 다른 비밀값을 사용하세요. 비밀값을 Git에 커밋하지 마세요.

```bash
# 예시 형식 (실제 키는 별도로 생성)
export CART_SIGNAL_API_KEYS='{"alice":"REPLACE_WITH_RANDOM_KEY_AT_LEAST_32_CHARS"}'
export CART_SIGNAL_FILE_SIGNING_KEY='REPLACE_WITH_SEPARATE_RANDOM_SECRET_AT_LEAST_32_CHARS'
```

`POST /chat`, `GET/DELETE /conversations/{thread_id}`, `GET /files/...` 요청에
`X-API-Key: <발급된 키>` 헤더가 필요합니다. 키 누락/오류는 401, 인증 설정 누락은 503으로 거절합니다.
`POST /chat` 본문에서는 `user_id`를 보내지 마세요. 서버가 키를 검증한 후 사용자를 결정합니다.
`thread_id` 생략 시 인증 사용자별 API 전용 스레드를 사용하며, 응답의 `thread_id`로 후속 요청할 수 있습니다.
이전 버전의 `api:<user_id>` 스레드 및 Slack `dm:`/`ch:` 스레드는 API에서 이어받을 수 없습니다.
파일 URL은 1시간 유효한 서명 URL이며 **같은 인증 헤더**가 필요합니다. 결과 파일은 `runtime/api_downloads/` 아래에 고유한 이름으로 보관합니다.
이 폴더는 웹 서버의 정적 파일 공개 경로로 마운트하지 마세요. 파일 만료 시 별도 정리 정책이 필요합니다.

## 개인 고도화: FastAPI 서비스 계약

기존 `/chat`을 공통 Agent 진입점으로 유지합니다. Slack의 직접 호출 경로는 변경하지 않습니다.
응답의 `request_id`는 모니터링 DB `monitoring.llm_requests.request_id`와 연결할 수 있습니다(사용량이 기록된 경우).
`model`은 요청 시작 시 고정한 모델이며 개별 SDK 호출 모델과 다를 수 있습니다.
`GET /health/monitoring`은 `X-API-Key` 인증이 필요하며 신규 모니터링 DB와 두 테이블의 존재를 검사합니다.
기존 `/health/db`는 기존 운영 DB 연결을 확인합니다. RAG 엔드포인트는 아래 로컬 RAG 설정을 참고합니다.

현재 독립 인프라를 사용하는 경우 `docker compose -f docker-compose.infrastructure.yml up -d`로 실행합니다.
서버는 기본적으로 로컬에만 바인딩합니다: `python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000`.
기존 API 키 및 파일 서명 키 설정이 필요합니다. 운영 DB와 모니터링 DB 설정은 분리되어 있습니다.

```bash
CART_SIGNAL_LLM_USAGE=0 python -m pytest -q tests/unit/test_fastapi_service.py
CART_SIGNAL_LLM_USAGE=0 python -m pytest -q tests/local_checks/test_backend/test_chat_api.py
```

첫 테스트는 HTTP 계약과 인증을 가짜 서비스로 확인합니다. 두 번째 테스트는 기존 Agent 스텁 통합 테스트입니다.
API 프로세스 내 기본 동시 처리 수는 1이며 응답 파일 복사까지 슬롯을 유지합니다.
여러 프로세스 또는 Slack과 API 사이의 파일 경합을 해결하는 분산 잠금은 포함하지 않습니다.

## 개인 고도화: 로컬 RAG (E5-small / OpenAI 선택)

기본값은 `RAG_EMBEDDING_PROVIDER=local`입니다. `requirements.txt`의 ONNX Runtime, Tokenizers,
Hugging Face Hub를 사용하며 최초 공개 모델 다운로드 이후 CPU에서 임베딩을 생성합니다.
모델 파일은 Hugging Face 캐시에 보관하며 Git에 포함하지 않습니다. 로컬 모델은 384차원,
OpenAI(`RAG_EMBEDDING_PROVIDER=openai`)는 기존 1536차원입니다. OpenAI 사용 시 유효한
`OPENAI_API_KEY`와 외부 전송 허용 `CART_SIGNAL_RAG_EXTERNAL=1`이 필요합니다.
모델을 바꾸면 해당 모델의 리뷰 벡터를 별도로 적재해야 합니다. 서로 다른 벡터는 비교하지 않습니다.
긴 리뷰는 토큰 구간별 평균을 합쳐 하나의 문서 벡터로 관리합니다. 검색 품질은 별도 평가 대상입니다.

독립 PostgreSQL 인프라에 기존 001, 002 적용 이후 003을 적용합니다.

```bash
docker exec -i cartsignal_infra_postgres psql -U cart_signal -d cartsignal_db -v ON_ERROR_STOP=1 < infrastructure/postgres/migrations/003_rag_multi_embedding.sql
RAG_EMBEDDING_PROVIDER=local python -m scripts.ingest_reviews --per-category 30 --batch-size 8
RAG_EMBEDDING_PROVIDER=local python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

`/docs`에서 기존 `X-API-Key` 인증 후 `GET /rag/status`, `POST /rag/search`를 확인합니다.
예: `{"query":"바람이 들어와서 추운 옷에 대한 불만","category":"아우터","top_k":5}`.
샘플 적재는 전체 리뷰를 대표하지 않습니다. `--per-category` 없이 `--limit`도 생략하면 전체 적재합니다.
시장 분석 Agent의 `search_musinsa_reviews` Tool은 같은 검색 서비스를 이용합니다.
별도 생성형 LLM이 없어도 Tool 및 검색 API 자체는 실행할 수 있습니다. 생성형 LLM으로 리뷰를 전달하는 경우
데이터 사용 권한 및 외부 전송 정책을 확인해야 합니다. 로컬 임베딩은 외부 임베딩 API 비용만 0이며
장비·전력·생성형 LLM 비용은 제외합니다. 모니터링의 로컬 입력 토큰은 prefix, 특수 토큰, 분할 구간을 포함합니다.
