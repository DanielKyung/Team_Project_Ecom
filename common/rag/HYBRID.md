# Hybrid Search v3 (실험 단계)

- 기본 검색 모드는 기존 `vector`를 유지한다. `keyword` / `hybrid`는 API 및 Agent Tool에서 선택 가능하다.
- 동일한 `rag.documents` 모델·카테고리·상품 ID 필터를 사용한다. DDL·리뷰 재적재·임베딩 재생성은 불필요하다.
- 키워드 후보는 질문에서 파악한 패션 리뷰 표현 규칙과 실제 질문 토큰을 사용한다. 벡터 후보와 각각 최대 `max(30, top_k)`개를 검색하며, 동일한 리뷰 복합키를 RRF(k=60, 동일 가중치)로 합친다. 의도 일치·반대 방향·조건 커버리지에 규칙 가감점을 적용한다.
- 규칙 기반 의도 판정은 부정·혼합 문맥·형태소 및 은유 표현에 한계가 있다. 새로운 모드의 성능 우위는 실측 전 가정하지 않는다. 키워드 조회는 필터링된 문서를 메모리로 읽는 소규모 데이터용 구현이며 대규모 서비스에서는 전문 검색 인덱스 등을 검토한다.
- `similarity`는 실제 코사인 유사도가 있는 결과에서만 반환한다(키워드 전용 결과는 null). Hybrid 반환 순위는 코사인 유사도 정렬이 아니다. `min_similarity`는 vector 모드 전용이다.
- 기존 평가(`rag_benchmark.py`, `rag_questions.json`)를 유지한다. 새 평가의 development는 기존 질문에 4가지 방식(질문 기반 keyword/vector/hybrid 및 기존 주제 힌트 기반 legacy_keyword)을 실행한다. legacy_keyword는 메모리 검색 시간으로서 서비스 전체 호출 시간과 직접 속도 비교하지 않는다. holdout은 새 질문 30개로 3가지 질문 기반 방식을 비교한다. 개발용 판정 재사용은 질문·기준·원문·식별자가 동일할 때만 가능하다. Holdout을 이용하여 조정하지 말고 설정을 먼저 확정한다. 평가자의 출처(사람 또는 AI)를 기록한다.

```bash
python -m pytest -p tests.offline_guard -q tests/unit/test_rag_hybrid.py tests/unit/test_rag_api.py tests/unit/test_rag_benchmark_metrics.py
RUN_LOCAL_RAG_TESTS=1 python -m pytest -p tests.offline_guard -q tests/integration/test_rag_hybrid_retrieval.py
python -m tests.evaluation.rag_hybrid_benchmark collect --split development --reuse-labels results/rag_benchmark_v1_v2/judgments.csv --output results/rag_hybrid_dev
# judgments.csv의 빈 relevant 칸을 0 또는 1로 판정한 뒤
python -m tests.evaluation.rag_hybrid_benchmark score --output results/rag_hybrid_dev
# 개발 설정 확정 후
python -m tests.evaluation.rag_hybrid_benchmark collect --split holdout --output results/rag_hybrid_holdout
```
