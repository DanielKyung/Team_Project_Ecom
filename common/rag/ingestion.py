"""리뷰 임베딩 캐시 및 스냅샷 적재."""
from uuid import uuid4
from common.rag import repository
from common.rag.embedding import embed
from common.rag.preprocessing import load_documents
from common.rag.config import get_config


def ingest(*, limit=None, batch_size=64, dry_run=False, per_category=None):
    if limit is not None and limit < 1 or not 1 <= batch_size <= 128:
        raise ValueError('limit 또는 batch_size 범위 오류')
    if per_category is not None and (per_category < 1 or limit is not None):
        raise ValueError('per_category는 양수이며 limit와 함께 사용할 수 없습니다')
    config = get_config()
    rows = load_documents(config.model)
    if limit is not None:
        rows = rows[:limit]
    if per_category is not None:
        counts = {}
        selected = []
        for row in rows:
            category = row['category']
            if counts.get(category, 0) < per_category:
                selected.append(row)
                counts[category] = counts.get(category, 0) + 1
        rows = selected
    full_snapshot = limit is None and per_category is None
    unique = {row['content_hash']: row['content'] for row in rows}
    if dry_run:
        return {'documents': len(rows), 'unique_texts': len(unique), 'dry_run': True, 'embedding_model': config.model}
    known = repository.existing_hashes(config.model)
    pending = [(key, value) for key, value in unique.items() if key not in known]
    run_id = str(uuid4())
    for start in range(0, len(pending), batch_size):
        batch = pending[start:start+batch_size]
        vectors = embed([value for _, value in batch], run_id=run_id, operation='rag_ingest_embedding', config=config)
        repository.save_embeddings([dict(content_hash=key, model=config.model, embedding=vector)
                                    for (key, _), vector in zip(batch, vectors, strict=True)])
        print(f'임베딩 진행: {min(start+batch_size,len(pending))}/{len(pending)}', flush=True)
    repository.save_documents(rows, replace_snapshot=full_snapshot, model=config.model)
    return {'request_id': run_id, 'documents': len(rows), 'unique_texts': len(unique),
            'new_embeddings': len(pending), 'reused_embeddings': len(unique)-len(pending),
            'full_snapshot': full_snapshot, 'embedding_model': config.model}
