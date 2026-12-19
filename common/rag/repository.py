"""기존 운영 인프라의 rag 스키마만 사용합니다."""
from functools import lru_cache
from sqlalchemy import create_engine, text
from common.rag.config import get_config, MODELS


@lru_cache(maxsize=1)
def engine():
    from database.operations.connection import get_monitoring_engine
    # 동일한 신규 DB 주소를 사용하되 검색 작업은 별도 연결 풀로 분리
    return create_engine(get_monitoring_engine().url, pool_pre_ping=True,
                         pool_size=2, max_overflow=2, pool_timeout=5,
                         connect_args={"connect_timeout": 5,
                                       "options": "-c statement_timeout=30000 -c lock_timeout=5000"})


def existing_hashes(model=None):
    model = model or get_config().model
    with engine().connect() as conn:
        return set(conn.execute(text('SELECT content_hash FROM rag.review_embeddings WHERE embedding_model=:model'), {'model': model}).scalars())


def save_embeddings(rows):
    with engine().begin() as conn:
        conn.execute(text('''INSERT INTO rag.review_embeddings(content_hash, embedding_model, embedding)
            VALUES (:content_hash, :model, CAST(:embedding AS vector))
            ON CONFLICT (content_hash) DO NOTHING'''), rows)


def save_documents(rows, *, replace_snapshot=False, model=None):
    model = model or get_config().model
    # 전체 적재가 성공한 경우에만 기존 검색 문서를 교체; 벡터 캐시는 보존
    with engine().begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(15261536)"))
        if replace_snapshot:
            conn.execute(text("DELETE FROM rag.documents WHERE source = 'musinsa' AND embedding_model=:model"), {'model': model})
        statement = text('''INSERT INTO rag.documents
            (source, category, item_id, review_id, content, content_hash, product_name, brand, collected_date, embedding_model)
            VALUES (:source, :category, :item_id, :review_id, :content, :content_hash, :product_name, :brand, :collected_date, :embedding_model)
            ON CONFLICT (source, category, item_id, review_id, embedding_model) DO UPDATE SET
            content=EXCLUDED.content, content_hash=EXCLUDED.content_hash,
            product_name=EXCLUDED.product_name, brand=EXCLUDED.brand,
            collected_date=EXCLUDED.collected_date, updated_at=now()''')
        for start in range(0, len(rows), 200):
            conn.execute(statement, rows[start:start+200])


def status(model=None):
    model = model or get_config().model
    dimension = next(config.dimension for config in MODELS.values() if config.model == model)
    with engine().connect() as conn:
        ready = conn.execute(text("""SELECT EXISTS(SELECT 1 FROM pg_extension WHERE extname='vector')
            AND to_regclass('rag.documents') IS NOT NULL
            AND to_regclass('rag.review_embeddings') IS NOT NULL
            AND EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='rag' AND table_name='documents' AND column_name='embedding_model')""")).scalar_one()
        if not ready:
            return {'status': 'not_initialized'}
        rows = conn.execute(text('''SELECT category, count(*) AS document_count
            FROM rag.documents WHERE embedding_model=:model GROUP BY category ORDER BY category'''), {'model': model}).mappings().all()
        count = sum(row['document_count'] for row in rows)
        vectors = conn.execute(text('SELECT count(*) FROM rag.review_embeddings WHERE embedding_model=:model'), {'model': model}).scalar_one()
        return {'status': 'ready' if count else 'empty', 'document_count': count,
                'cached_embedding_count': vectors, 'embedding_model': model,
                'embedding_dimension': dimension, 'categories': [dict(row) for row in rows]}


def search(vector, *, category=None, product_ids=None, top_k=10, min_similarity=None, model=None):
    # MATERIALIZED로 다른 차원의 벡터가 거리 연산에 들어가지 않도록 격리
    model = model or get_config().model
    filters = ["d.source = 'musinsa'", 'd.embedding_model = :model', 'e.embedding_model = :model']
    params = dict(vector=vector, model=model, top_k=top_k)
    if category is not None:
        filters.append('d.category = :category')
        params['category'] = category
    if product_ids:
        filters.append('d.item_id = ANY(CAST(:product_ids AS text[]))')
        params['product_ids'] = list(product_ids)
    sql = """WITH candidates AS MATERIALIZED (
        SELECT d.source, d.category, d.item_id AS product_id, d.review_id,
               d.product_name, d.brand, d.collected_date, d.content, e.embedding
        FROM rag.documents d JOIN rag.review_embeddings e USING(content_hash, embedding_model)
        WHERE """ + ' AND '.join(filters) + """
    ), scored AS (
        SELECT source, category, product_id, review_id, product_name, brand, collected_date, content,
               1 - (embedding <=> CAST(:vector AS vector)) AS similarity FROM candidates
    ) SELECT * FROM scored"""
    if min_similarity is not None:
        sql += ' WHERE similarity >= :min_similarity'
        params['min_similarity'] = min_similarity
    sql += ' ORDER BY similarity DESC, category, product_id, review_id LIMIT :top_k'
    with engine().connect() as conn:
        return [dict(row) for row in conn.execute(text(sql), params).mappings()]


def lexical_documents(*, category=None, product_ids=None, model=None):
    """동일한 검색 스냅샷과 필터에서 키워드 후보를 읽는다."""
    filters = ["source='musinsa'", 'embedding_model=:model']
    params = {'model': model or get_config().model}
    if category is not None:
        filters.append('category=:category'); params['category']=category
    if product_ids:
        filters.append('item_id=ANY(CAST(:product_ids AS text[]))'); params['product_ids']=list(product_ids)
    sql = 'SELECT source, category, item_id AS product_id, review_id, product_name, brand, collected_date, content FROM rag.documents WHERE ' + ' AND '.join(filters)
    with engine().connect() as conn:
        return [dict(r) for r in conn.execute(text(sql), params).mappings()]
