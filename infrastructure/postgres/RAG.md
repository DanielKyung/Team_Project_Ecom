# 무신사 리뷰 의미 검색 (1차)

- 기존 DuckDB 읽기 전용 로더 사용. Amazon 제외.
- text-embedding-3-small / 1536차원 / cosine exact search.
- 리뷰 한 건을 한 문서로 유지. 정제 본문 해시로 동일 벡터 재사용.
- `rag.documents`는 현재 적재된 리뷰 스냅샷, `rag.review_embeddings`는 재사용 가능한 벡터 캐시입니다.
- 전체 적재는 모든 신규 임베딩 저장 후 `rag.documents`를 한 트랜잭션에서 교체합니다. `--limit`은 일부 문서만 upsert합니다. 캐시에는 이전 벡터가 남을 수 있습니다. 적재 작업을 동시에 실행하지 마세요.
- 외부 전송은 데이터 이용 조건과 개인정보 검토 후 `CART_SIGNAL_RAG_EXTERNAL=1`로 명시적으로 허용하세요. 정규식 마스킹은 완전한 비식별화를 보장하지 않습니다. 질문도 외부 전송 대상입니다.

## 로컬 실행

```bash
python -m scripts.ingest_reviews --dry-run
CART_SIGNAL_RAG_EXTERNAL=1 python -m scripts.ingest_reviews --limit 30
CART_SIGNAL_RAG_EXTERNAL=1 python -m scripts.ingest_reviews
CART_SIGNAL_RAG_EXTERNAL=1 python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

사전에 `002_rag.sql`을 신규 PostgreSQL에 적용해야 합니다. 기존 API 인증(X-API-Key)을 그대로 사용합니다.

- POST /rag/search: query, source(musinsa), category, product_ids, top_k, min_similarity
- GET /rag/status: 문서 수, 캐시 수, 카테고리별 건수
- GET /health/rag: 검색용 데이터 존재 여부 (외부 API 실제 연결을 확인하는 것은 아님)

`retrieval_ms`는 DB 검색 시간, `total_ms`는 준비 확인 및 임베딩을 포함한 검색 서비스 실행 시간입니다. 기존 모니터링 활성화 시 `rag_ingest_embedding`, `rag_query_embedding` 이름으로 임베딩 API 사용량과 추정 비용을 저장합니다. 전체 검색 시간은 현재 응답에만 포함합니다. 기존 대시보드 합계에는 임베딩 사용량도 포함될 수 있으므로 별도 구분 표시는 추후 작업입니다.

검색 결과는 관련 리뷰 후보이며 불만 비율의 대표 표본이 아닙니다. 외부 API는 검색만 제공하고, 기존 Agent의 RAG Tool 연결 및 답변 생성은 후속 단계입니다.
