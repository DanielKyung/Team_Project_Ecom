"""HTTP 및 Agent Tool에서 공유할 검색 진입점."""
from time import perf_counter
from uuid import uuid4
from common.rag import repository
from common.rag.embedding import embed
from common.rag.preprocessing import clean_text
from common.rag.config import get_config


def search(query, *, source='musinsa', category=None, product_ids=None, top_k=10,
           min_similarity=None, request_id=None, search_mode="vector"):
    if not isinstance(query, str) or not query.strip() or len(query) > 2000:
        raise ValueError('검색어는 1~2000자여야 합니다')
    if source != 'musinsa' or not 1 <= top_k <= 50:
        raise ValueError('검색 출처 또는 top_k 범위 오류')
    if product_ids and (len(product_ids) > 100 or any(not isinstance(v, str) or not v.strip() or len(v)>100 for v in product_ids)):
        raise ValueError('상품 ID 범위 오류')
    if min_similarity is not None and not -1 <= min_similarity <= 1:
        raise ValueError('유사도 범위 오류')
    if category is not None and (not category.strip() or len(category)>100):
        raise ValueError('카테고리 범위 오류')
    if search_mode not in ('vector', 'keyword', 'hybrid'):
        raise ValueError('검색 방식 오류')
    if search_mode != 'vector' and min_similarity is not None:
        raise ValueError('min_similarity는 vector 검색에서만 지원합니다')
    request_id = request_id or str(uuid4())
    start = perf_counter()
    config = get_config()
    if repository.status(config.model)['status'] != 'ready':
        raise RuntimeError('RAG 검색 데이터가 준비되지 않았습니다')
    if search_mode == 'vector':
        vector = embed([clean_text(query)], run_id=request_id, operation='rag_query_embedding', config=config)[0]
        search_start = perf_counter()
        rows = repository.search(vector, category=category, product_ids=product_ids,
                                 top_k=top_k, min_similarity=min_similarity, model=config.model)
    else:
        from common.rag.hybrid import analyze, keyword_candidates, fuse
        intent = analyze(clean_text(query))
        candidate_k = max(30, top_k)
        vector_rows = []
        if search_mode == 'hybrid':
            vector = embed([clean_text(query)], run_id=request_id, operation='rag_query_embedding', config=config)[0]
        search_start = perf_counter()
        documents = repository.lexical_documents(category=category, product_ids=product_ids, model=config.model)
        keyword = keyword_candidates(documents, intent, candidate_k)
        if search_mode == 'hybrid':
            vector_rows = repository.search(vector, category=category, product_ids=product_ids,
                                            top_k=candidate_k, model=config.model)
        rows = fuse(keyword, vector_rows, intent, top_k)
    return dict(search_mode=search_mode, request_id=request_id, embedding_model=config.model, retrieved_count=len(rows),
                retrieval_ms=round((perf_counter()-search_start)*1000, 2),
                total_ms=round((perf_counter()-start)*1000, 2), results=rows)
