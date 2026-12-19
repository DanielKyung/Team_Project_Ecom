# CART_SIGNAL

**패션 마케터의 기획전 의사결정을 지원하는 데이터 기반 Multi-Agent 시스템**

`Python` · `LangGraph` · `FastAPI` · `DuckDB` · `PostgreSQL` · `pgvector` · `Slack`

SeSAC 은평 4기 AI Agent 활용 데이터 분석·자동화 전문가 양성 과정의 팀 프로젝트를 기반으로, 리뷰 검색과 API 서비스 및 운영 관측 기능을 개인적으로 고도화한 저장소입니다.

- 개발자: 경동연 (Daniel Kyung) | 팀 프로젝트: 삼남선녀
- 브랜치: `personal-develop` | 개인 기능 개발 기준: `779ae82` (2026-12-20)

## 1. 프로젝트 소개

패션 마케터는 상품 선정, 고객 분석, 시장 조사, 콘텐츠 기획과 사내 보고를 위해 여러 데이터와 도구를 오가야 합니다. CART_SIGNAL은 자연어 요청을 데이터 분석으로 연결하고, 사용자가 승인한 기획 조건을 유지하며 최종 산출물까지 생성하도록 지원합니다.

| 기존 업무 | CART_SIGNAL |
| --- | --- |
| 분석 담당자에게 데이터 조회 요청 | 자연어 기반 SQL 분석 및 시각화 |
| 경쟁 상품 리뷰와 시장 트렌드 별도 조사 | 외부 데이터 분석 및 리뷰 검색 |
| 상품·고객 조건을 반복 전달 | 멀티턴 상태 관리 및 승인 기반 조건 확정 |
| 기획안과 보고서 수작업 작성 | 문구·페이지·Word/PDF 생성 및 승인 후 공유 |

## 2. 개발 범위

### 기존 팀 프로젝트

- Slack 기반 대화형 분석 및 기획전 워크플로
- LangGraph Orchestrator와 8개 전문 Agent의 역할 분리
- DuckDB 기반 H&M 구매 분석 및 네이버·YouTube·무신사 외부 데이터 활용
- 구매 예측 모델과 선호도 기반 타깃 고객 선정
- SQLite Checkpointer 기반 대화 상태 관리, 승인 및 산출물 자동화

### 개인 추가 개발

| 영역 | 구현 내용 |
| --- | --- |
| 운영 인프라 | Docker 기반 PostgreSQL 및 pgvector, SQLAlchemy 연결 |
| 모델 관리 | 요청 ID 기반 모델 호출·토큰·추정 비용 기록 및 관리자 화면 개선 |
| 리뷰 검색 | 로컬 E5 임베딩, 본문 해시 기반 벡터 캐시, 코사인 유사도 검색 |
| Hybrid RAG | 키워드·벡터 후보 결합, RRF, 속성·긍부정 방향 재정렬, 동일 본문 중복 제거 |
| API 서비스 | 기존 Agent 실행 경로를 FastAPI로 제공하고 RAG 검색 API 추가 |
| 보안 | API Key 인증, 사용자별 대화 격리, HMAC 서명 파일 URL, 요청 검증 |
| 평가 | 100문항 검색 비교 및 API 계약·보안 테스트 |

## 3. 시스템 아키텍처

```mermaid
flowchart TD
    U[마케터] --> S[Slack Bot]
    C[HTTP 클라이언트] --> F[FastAPI]
    F --> A[API 인증 및 요청 검증]
    S --> O[LangGraph Orchestrator]
    A -->|chat| O
    O --> G[전문 Agent 및 기획전 워크플로]
    O <--> M[(SQLite Checkpointer)]
    G --> D[(DuckDB 분석 데이터)]
    G --> L[LLM 및 분석 도구]
    G --> R[리뷰 검색 서비스]
    A -->|rag/search| R
    R --> E[로컬 E5 또는 OpenAI Embedding]
    R --> P[(PostgreSQL / pgvector)]
    L --> T[(PostgreSQL 사용량 기록)]
    E --> T
    T --> AD[관리자 대시보드]
    G --> V[검증 및 사용자 승인]
    V --> OUT[표 / 그래프 / 기획안 / 보고서]
```

Slack과 FastAPI는 공통 Agent 실행 로직을 사용하되 사용자 대화 식별자는 분리합니다. 기존 분석 DB와 대화 저장소를 PostgreSQL로 일괄 이전하지 않고, 데이터 성격에 따라 저장소를 구분했습니다.

| 저장소 | 역할 |
| --- | --- |
| DuckDB | 구매·상품·외부 데이터의 읽기 중심 분석 |
| SQLite | 대화 상태 및 기획전 승인 상태 저장 |
| PostgreSQL | 운영 연결, 모델 사용량 및 비용 기록 |
| pgvector | 리뷰 임베딩 저장 및 코사인 유사도 검색 |

## 4. 핵심 기술: Hybrid RAG

기존 주제 사전 검색은 등록된 표현에 의존하고, 벡터 검색은 의미가 비슷하지만 질문과 반대되는 평가를 반환할 수 있습니다. 예를 들어 보온성이 좋은 아우터를 찾을 때 춥다는 리뷰도 높은 유사도를 가질 수 있습니다.

```mermaid
flowchart LR
    Q[리뷰 검색 질문] --> K[키워드 후보]
    Q --> E[질문 임베딩]
    E --> V[벡터 후보]
    K --> R[RRF 순위 결합]
    V --> R
    R --> P[속성 및 방향 일치 재정렬]
    P --> D[동일 본문 중복 제거]
    D --> T[Top-K 리뷰 근거]
```

- 리뷰 한 건을 하나의 문서로 관리하고 정제 본문 해시로 임베딩을 재사용합니다.
- 기본 임베딩은 `intfloat/multilingual-e5-small` (384차원)이며 ONNX Runtime으로 CPU에서 실행합니다. OpenAI `text-embedding-3-small` (1536차원)도 선택할 수 있습니다.
- 키워드와 벡터 후보를 각각 `max(30, top_k)`까지 확보하고 RRF(k=60)로 결합한 뒤 속성·방향·조건 일치 규칙으로 재정렬합니다.
- Keyword/Hybrid 모드는 동일 본문을 제거한 후 상위 결과를 반환합니다. Vector 모드는 비교 기준으로 유지했습니다.
- `search_musinsa_reviews` Tool과 `/rag/search`가 동일 검색 서비스를 사용합니다. 현재 기본 검색 모드는 `vector`이며 `hybrid`를 명시적으로 선택할 수 있습니다.

검색된 리뷰는 시장 반응의 참고 근거이며 전체 리뷰의 언급률이나 H&M 상품의 실제 성능을 나타내지 않습니다. 수치 집계는 SQL/Python 분석 경로를 유지합니다.

## 5. 성능 평가

### 리뷰 검색 평가 (개인 추가 개발)

무신사 리뷰 13,686건, 5개 카테고리, 100문항을 대상으로 동일 질문의 상위 5개 검색 결과를 비교했습니다. 일반 표현·의미 표현·복합 조건 질문을 포함하며, 검색 결과 풀에 대해 AI 기반 관련성 판정 및 재검토를 수행했습니다.

| 지표 | Legacy keyword | Keyword | Vector | Hybrid |
| --- | ---: | ---: | ---: | ---: |
| Precision@5 | 16.4% | 38.2% | 25.4% | **38.4%** |
| Hit@5 | 35% | 72% | 60% | **73%** |
| MRR@5 | 0.2600 | 0.5752 | 0.4203 | **0.5798** |
| Pooled nDCG@5 | 0.1983 | 0.4829 | 0.3212 | **0.4886** |
| Top-5 결과 충족률 | 49% | 100% | 100% | 100% |
| 평균 검색 시간 | 5.52 ms | 119.70 ms | 70.08 ms | 168.97 ms |
| 동일 본문 중복 수 (100문항 합계) | 14 | 0 | 41 | 0 |

- Legacy 대비 Hybrid Precision@5 **+22.0%p**, Hit@5 **+38%p**.
- Vector 대비 Hybrid Precision@5 +13.0%p.
- Keyword와 Hybrid의 차이는 작으며 통계적 우위가 검증된 것은 아닙니다.
- Legacy는 기존 주제 사전 기반 메모리 검색의 비교 기준으로, 서비스 전체 처리 시간과 직접 비교할 수 없습니다.
- Precision@5는 관련 결과 수/5, Hit@5는 관련 결과가 하나 이상 있는 질문 비율입니다. Pooled nDCG는 평가 풀 기준이며 전체 문서 Recall은 측정하지 않았습니다.
- 이 결과는 검색 품질 평가입니다. 최종 LLM 답변 정확도나 실제 구매 전환율을 의미하지 않습니다.

평가 집계: [summary.json](results/rag_final_100_v3_dedup/summary.json). 신규 평가 코드와 원본 리뷰·판정 자료는 로컬 보관 중이므로 공개 저장소만으로 전체 평가를 재현할 수 없습니다.

### API 검증 (개인 추가 개발)

| 검증 범위 | 결과 |
| --- | --- |
| FastAPI 계약·RAG·보안·Agent 스텁 통합 자동화 테스트 | 24/24 통과 |
| 로컬 HTTP 헬스 체크 | 5/5 통과 |
| 로컬 HTTP RAG 요청 검증 | 7/7 통과 |
| 로컬 HTTP Chat 비정상 요청 검증 | 7/7 통과 |

자동화 테스트와 HTTP 검증은 범위가 일부 겹치므로 합산하지 않습니다. 기존 회귀 테스트는 592개 통과, 7개 실패, 3개 제외였으며 실패 7개는 만료된 OpenAI 키의 인증 오류였습니다. 최신 실제 LLM 기반 정상 대화 검증은 보류했습니다.

### 기존 워크플로 통합 진단 및 승인 정책

- 상품군 선택과 실제 상품 확정을 구분합니다. 시연용 승인 패치는 검증된 상품 ID 후보를 제시하고 명시적 Slack 승인을 요구하도록 설계했습니다. 카테고리명만 확정 상품 ID로 저장하지 않는 것이 원칙입니다.
- 시장 리뷰의 키워드 검색과 카테고리 전체 집계는 서로 다른 작업입니다. 검색 결과 일부를 전체 리뷰의 통계로 해석하지 않습니다.
- V4.24 읽기 전용 통합 진단은 시장 CSV 및 H&M 원본 조회, 기간 검증, 상품·색상 집계, 소구점 교차 근거와 카피 검증을 대상으로 설계했습니다. 임시 선택은 실제 사용자 승인이 아니며 고객 선정·발송·게시·문서 생성은 해당 진단 범위에서 제외했습니다. 과거 H&M 거래는 현재 판매량이나 재고를 의미하지 않습니다.
- V4.26 승인·LLM·Word 진단은 합성 fixture와 기본 Mock LLM 응답을 이용한 통합 검증으로 설계했습니다. 선택적 실제 LLM 호출 역시 합성 입력을 사용하며 실제 마케터 승인, 고객 선정, Slack 전송 및 메일 발송을 검증하는 것은 아닙니다.

위 내용은 기존 패치 및 진단 문서의 설계·검증 범위를 요약한 것입니다. 최신 브랜치에서 과거 진단을 재실행한 결과는 아니며, 이전 ZIP 설치 및 패치 명령은 현재 실행 가이드에서 제외합니다.

### 기존 팀 성과 (최종보고서 기준)

- 무작위 선정 대비 구매자 적중 5.20배 (과거 데이터 기반 평가, 실제 전환율 아님)
- 답변 근거 일치율 93.6% (팀 보고서의 평가 기준)
- 시연 대상 307,215명 중 타깃 후보 33,098명 선정

위 팀 성과는 개인 추가 개발의 RAG 평가와 별개입니다.

## 6. FastAPI 및 보안

| Method | Endpoint | 기능 |
| --- | --- | --- |
| GET | `/health` | API 상태 |
| GET | `/health/db` | 운영 DB 연결 |
| GET | `/health/agent` | 분석 데이터 및 Agent 구성 상태 |
| GET | `/health/monitoring` | 모니터링 DB 및 테이블 상태 |
| POST | `/chat` | Agent 대화 한 턴 실행 |
| GET | `/conversations/{thread_id}` | 사용자 대화 조회 |
| DELETE | `/conversations/{thread_id}` | 사용자 대화 삭제 |
| GET | `/files/{kind}/{file_name}` | 서명된 CSV/PNG 다운로드 |
| POST | `/rag/search` | 리뷰 검색 |
| GET | `/rag/status` | 리뷰 및 임베딩 적재 상태 |
| GET | `/health/rag` | 검색 준비 상태 |

`/chat`은 질문별 SQL API를 따로 만드는 대신 공통 Orchestrator를 호출합니다. 응답에는 답변, SQL, 표, 파일 URL, 승인 상태, 요청 ID와 모델 정보 등이 포함됩니다.

인증이 필요한 요청은 `X-API-Key`를 사용하며 서버가 사용자를 결정합니다. 다른 사용자의 대화 접근은 차단하고, 파일 URL은 사용자·파일·만료시간에 대한 HMAC 서명과 인증 헤더를 검증합니다. 기본 동시 실행 수는 프로세스당 1이며 동일 스레드의 실행을 직렬화합니다. 분산 잠금 및 운영 부하 검증은 포함하지 않습니다.

## 7. 저장소 구조

```text
agent_system/            # Orchestrator, 전문 Agent, 프롬프트, 도구
backend/                 # FastAPI, 스키마, ChatService
common/rag/              # 임베딩, 검색, 재정렬, 적재
common/llm_usage/        # 모델 사용량 및 비용 추정
database/operations/    # PostgreSQL 연결 및 사용량 저장
infrastructure/postgres/ # SQL 마이그레이션
admin_dashboard/         # 운영 관리 화면
modeling/                # 구매 예측 모델
external_data/           # 외부 데이터 처리
scripts/                 # 리뷰 적재 및 향후 실시간 API 검증
results/                 # 공개용 최종 평가 집계
tests/                   # 기존 테스트 (신규 평가·테스트 일부는 로컬 보관)
slack_bot.py             # Slack 인터페이스
```

## 8. 로컬 실행 가이드

개발 환경: Python 3.12, macOS, Docker Compose. 원본 분석 DB, 리뷰 데이터, 모델 가중치 및 API 키는 별도 준비가 필요합니다. 아래는 개인 고도화 인프라 기준이며 새 환경에서 전체 설치를 재검증하지는 않았습니다.

### 환경 준비

```bash
git clone -b personal-develop https://github.com/DanielKyung/Team_Project_Ecom.git
cd Team_Project_Ecom
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
```

루트 `.env`에 다음 설정을 준비합니다. 비밀번호와 인증 키는 실제로 생성한 별도 비밀값을 사용합니다.

```dotenv
DB_HOST=127.0.0.1
DB_PORT=5434
DB_USER=cart_signal
DB_NAME=cartsignal_db
DB_PASSWORD=REPLACE_WITH_YOUR_PASSWORD
MONITORING_DB_HOST=127.0.0.1
MONITORING_DB_PORT=5434
CART_SIGNAL_LLM_USAGE=1
RAG_EMBEDDING_PROVIDER=local
CART_SIGNAL_API_KEYS='{"developer":"REPLACE_WITH_RANDOM_KEY_AT_LEAST_32_CHARS"}'
CART_SIGNAL_FILE_SIGNING_KEY=REPLACE_WITH_SEPARATE_RANDOM_SECRET_AT_LEAST_32_CHARS
```

생성형 LLM과 Slack 기능에는 별도 유효한 서비스 키가 필요합니다. 기존 셸 환경변수가 `.env`보다 우선할 수 있으므로 포트와 설정 충돌을 확인합니다. `.env` 및 원본 데이터는 커밋하지 않습니다.

### PostgreSQL 및 pgvector 준비

```bash
docker compose -f docker-compose.infrastructure.yml up -d
docker compose -f docker-compose.infrastructure.yml ps
# healthy 상태 확인 후 순서대로 적용
for migration in infrastructure/postgres/migrations/00{1,2,3}_*.sql; do
  docker exec -i cartsignal_infra_postgres psql -U cart_signal -d cartsignal_db -v ON_ERROR_STOP=1 < "$migration" || break
done
```

### 리뷰 적재

무신사 원본 리뷰 데이터와 기존 DuckDB 읽기 경로를 준비한 뒤 실행합니다. 최초 로컬 모델 다운로드에는 인터넷 연결이 필요합니다.

```bash
python -m scripts.ingest_reviews --dry-run
python -m scripts.ingest_reviews --per-category 30 --batch-size 8
# 샘플 검증 후 전체 스냅샷 적재
python -m scripts.ingest_reviews --batch-size 8
```

전체 적재는 해당 모델의 문서 스냅샷을 교체하므로 동시 적재를 피합니다. 모델 변경 시 별도 벡터 적재가 필요합니다. 외부 임베딩 API 사용은 데이터 이용 권한 검토 후 명시적으로 허용해야 합니다.

### API 서버 실행 및 검색

```bash
python -m uvicorn backend.main:app --env-file .env --host 127.0.0.1 --port 8000
```

Swagger UI: http://127.0.0.1:8000/docs

별도 터미널에서 발급한 키를 입력합니다 (macOS zsh).

```bash
read -rs 'API_KEY?API key: '; echo
curl http://127.0.0.1:8000/health/db
curl -H "X-API-Key: $API_KEY" http://127.0.0.1:8000/rag/status
curl -X POST http://127.0.0.1:8000/rag/search \
  -H "X-API-Key: $API_KEY" \
  -H 'Content-Type: application/json' \
  -d '{"query":"보온성이 좋은 아우터","category":"아우터","top_k":5,"search_mode":"hybrid"}'
```

로컬 임베딩 검색은 생성형 LLM API 없이 실행할 수 있습니다. 실제 Agent 대화 검증은 유효한 LLM 키와 분석 데이터가 준비된 뒤 수행합니다.

```bash
python scripts/validate_live_api.py --help
# 유효한 키 및 전용 테스트 사용자 설정 후에만 실행
# python scripts/validate_live_api.py --user developer --run-live
```

실시간 검증 스크립트는 기본 대화 응답과 HTTP 상태를 점검하는 smoke test이며 수치 정확도나 답변 근거 전체를 검증하지 않습니다.

## 9. 한계 및 향후 개선

- 독립적인 사람 평가와 별도 홀드아웃을 통한 검색 품질 검증 강화
- 부정·혼합 문맥 처리, 유사 문장 중복 제거 및 대규모 검색 인덱스 검토
- RAG 검색 결과를 이용한 최종 LLM 답변의 근거 일치 및 생성 품질 평가
- 실제 LLM 정상 대화 재검증 및 외부 API 의존 회귀 테스트 분리
- 다중 프로세스 동시성, 파일 만료 후 정리, 운영 배포 보안 및 부하 테스트
- 모델 비용은 설정 단가 기반 추정이며 로컬 임베딩의 외부 API 비용 0은 장비·전력·생성형 LLM 비용을 포함하지 않습니다.

## 10. 세부 문서

- [FastAPI 백엔드](backend/README.md)
- [Hybrid 검색 설계](common/rag/HYBRID.md)
- [PostgreSQL RAG 초기 설계](infrastructure/postgres/RAG.md)
- [모델 사용량 관리 초기 설계](infrastructure/postgres/LLM_USAGE.md)
- [구매 예측 모델](modeling/purchase_model/README.md)

일부 세부 문서는 초기 구현 단계의 설명을 포함합니다. 현재 개인 고도화 범위는 이 README와 실제 소스 및 최종 평가 집계를 기준으로 확인합니다.

---

교육용 팀 프로젝트를 기반으로 한 개인 고도화 기록입니다. 데이터 및 모델의 이용 조건을 확인한 후 활용해야 하며, 실제 상용 운영이나 외부 데이터 재배포 권한을 보장하지 않습니다.
